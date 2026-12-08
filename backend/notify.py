"""Knowledge Center email notifications: who to tell, and the background sender.

API code calls the on_* functions after it has committed its own change. They
pick the recipients, build the emails and add them to the email_outbox table.
A background thread sends the outbox, retries failures, and keeps to the
mailbox's rate limit, so no request ever waits for Microsoft Graph.

Rules that apply to every email:
  - only active users with an email address,
  - never to the person who did the action,
  - drafts and KBs in review only go to the author, reviewers and admins.
"""
import os
import threading
import time
from datetime import datetime, timedelta
from typing import Iterable, Optional

from sqlalchemy import func, or_

from backend import email_templates as tpl
from backend import mail_sender
from backend.database import Document, EmailOutbox, SessionLocal, User

AUDIENCES = ("none", "product", "all")
MAX_ATTEMPTS = 5
RETRY_MINUTES = [1, 5, 15, 60]
SEND_GAP_SECONDS = 2.1  # stays under Exchange Online's 30 messages a minute

_worker_started = False
_worker_lock = threading.Lock()
_wake = threading.Event()


# --------------------------------------------------------------------------- links

DEFAULT_PUBLIC_URL = "http://knowledgehub.mse.corp:8000"


def base_url(request=None) -> str:
    """Address used in every email link. KC_PUBLIC_URL in .env overrides the default."""
    return (os.getenv("KC_PUBLIC_URL") or "").strip().rstrip("/") or DEFAULT_PUBLIC_URL


def doc_link(base: str, doc_id) -> str:
    return f"{base}/?doc={doc_id}"


def review_link(base: str, doc_id) -> str:
    return f"{base}/?review={doc_id}"


# --------------------------------------------------------------------------- recipients

def _active_with_email(db):
    return db.query(User).filter(User.is_active == True, User.email.isnot(None), User.email != "")


def _in_space(query, product: str):
    product = (product or "").lower()
    return query.filter(or_(func.lower(User.product_space) == "all",
                            User.product_space.is_(None),
                            func.lower(User.product_space).contains(product)))


def users_by_role(db, roles: Iterable[str], product: str):
    roles = [r.lower() for r in roles]
    q = _active_with_email(db).filter(func.lower(func.trim(User.role)).in_(roles))
    if roles != ["admin"]:
        # Reviewers are matched by product space; admins cover every product.
        q = _in_space(q, product)
    return q.all()


def audience_users(db, audience: str, product: str):
    if audience == "all":
        return _active_with_email(db).all()
    if audience == "product":
        return _in_space(_active_with_email(db), product).all()
    return []


def audience_label(audience: str, product: str) -> str:
    if audience == "all":
        return "all Knowledge Center users"
    if audience == "product":
        return f"{tpl.product_label(product)} users"
    return ""


def audience_count(db, audience: str, product: str, exclude: Optional[str] = None) -> int:
    ex = (exclude or "").lower()
    return sum(1 for u in audience_users(db, audience, product) if (u.username or "").lower() != ex)


def find_user(db, username: str) -> Optional[User]:
    if not username:
        return None
    return db.query(User).filter(func.lower(User.username) == username.lower()).first()


# --------------------------------------------------------------------------- queue

def _doc_dict(doc: Document, note: str = "") -> dict:
    content = (doc.content or "").strip()
    summary = " ".join(content.split())[:280]
    if len(content) > 280:
        summary = summary.rsplit(" ", 1)[0] + "…"
    return {
        "id": doc.id, "title": doc.title or "Untitled KB", "product": doc.product, "version": doc.version,
        "doc_type": doc.doc_type, "author": doc.author, "note": note, "summary": summary,
    }


def _queue(db, user: User, built, event: str, doc_id=None, seen=None) -> bool:
    email = (user.email or "").strip().lower()
    if not email or (seen is not None and email in seen):
        return False
    if seen is not None:
        seen.add(email)
    subject, html_body, text_body = built
    db.add(EmailOutbox(to_email=email, to_name=tpl.display_name(user.username), subject=subject[:250],
                       html_body=html_body, text_body=text_body, event_type=event, doc_id=doc_id))
    return True


def _commit_and_wake(db):
    db.commit()
    _wake.set()


def _not_actor(users, actor: str):
    a = (actor or "").lower()
    return [u for u in users if (u.username or "").lower() != a]


# --------------------------------------------------------------------------- events

def on_kb_submitted(db, doc: Document, actor: str, base: str, note: str = "") -> dict:
    """A KB was uploaded for review: tell its product's reviewers and admins."""
    d = _doc_dict(doc, note)
    seen = set()
    reviewers = _not_actor(users_by_role(db, ["reviewer"], doc.product), actor)
    admins = _not_actor(users_by_role(db, ["admin"], doc.product), actor)
    for u in reviewers:
        _queue(db, u, tpl.review_requested(recipient=u.username, doc=d, review_url=review_link(base, doc.id), home_url=base),
               "review_requested", doc.id, seen)
    label = audience_label(doc.notify_audience or "none", doc.product)
    for u in admins:
        _queue(db, u, tpl.kb_uploaded_for_admin(recipient=u.username, doc=d, published=False, review_url=review_link(base, doc.id),
                                                home_url=base, reviewers_count=len(reviewers), audience_label=label),
               "kb_uploaded", doc.id, seen)
    _commit_and_wake(db)
    return {"reviewers": len(reviewers), "admins": len(admins)}


def on_kb_published(db, doc: Document, actor: str, base: str) -> dict:
    """A KB went live without review: tell admins, then the audience the author chose."""
    d = _doc_dict(doc)
    seen = set()
    admins = _not_actor(users_by_role(db, ["admin"], doc.product), actor)
    for u in admins:
        _queue(db, u, tpl.kb_uploaded_for_admin(recipient=u.username, doc=d, published=True, review_url=doc_link(base, doc.id),
                                                home_url=base, audience_label=audience_label(doc.notify_audience or "none", doc.product)),
               "kb_published", doc.id, seen)
    announced = _announce(db, doc, base, seen)
    _commit_and_wake(db)
    return {"admins": len(admins), "announced": announced}


def on_review_decision(db, doc: Document, decision: str, reviewer: str, comment: str, base: str) -> dict:
    """Approve / request changes / reject: tell the author, and announce on approval."""
    d = _doc_dict(doc)
    seen = set()
    announced = 0
    if decision == "approve":
        announced = _announce(db, doc, base, seen)
    author = find_user(db, doc.author)
    author_told = False
    if author and (author.username or "").lower() != (reviewer or "").lower() and author.is_active:
        aud = (doc.notify_audience or "none").replace("sent_", "")
        url = doc_link(base, doc.id)
        author_told = _queue(db, author, tpl.review_decision_for_author(
            recipient=author.username, doc=d, decision=decision, reviewer=reviewer, comment=comment, doc_url=url,
            home_url=base, audience_count=announced, audience_label=audience_label(aud, doc.product)),
            f"review_{decision}", doc.id, seen)
    _commit_and_wake(db)
    return {"author": author_told, "announced": announced}


def _announce(db, doc: Document, base: str, seen: set) -> int:
    """Send the author's chosen announcement once. Marks the KB so it never repeats."""
    aud = (doc.notify_audience or "none").lower()
    if aud not in ("product", "all"):
        return 0
    d = _doc_dict(doc)
    label = audience_label(aud, doc.product)
    author = (doc.author or "").lower()
    count = 0
    for u in audience_users(db, aud, doc.product):
        if (u.username or "").lower() == author:
            continue
        if _queue(db, u, tpl.kb_announcement(recipient=u.username, doc=d, doc_url=doc_link(base, doc.id),
                                             home_url=base, scope_label=label), "kb_announcement", doc.id, seen):
            count += 1
    doc.notify_audience = f"sent_{aud}"
    return count


def queue_test_email(db, user: User, base: str, to_email: Optional[str] = None) -> EmailOutbox:
    target = (to_email or user.email or user.username or "").strip().lower()
    subject, html_body, text_body = tpl.test_email(recipient=user.username, home_url=base, sent_by=user.username)
    row = EmailOutbox(to_email=target, to_name=tpl.display_name(user.username), subject=subject,
                      html_body=html_body, text_body=text_body, event_type="test")
    db.add(row)
    _commit_and_wake(db)
    return row


# --------------------------------------------------------------------------- worker

def _deliver(db, row: EmailOutbox):
    row.status = "sending"
    row.attempts = (row.attempts or 0) + 1
    db.commit()
    if mail_sender.provider() == "log":
        mail_sender.send(row.to_email, row.to_name, row.subject, row.html_body, row.text_body or "")
        row.status = "skipped"
        row.last_error = "Email is not set up, so this message was only written to the service log."
        db.commit()
        return
    try:
        mail_sender.send(row.to_email, row.to_name, row.subject, row.html_body, row.text_body or "")
        row.status = "sent"
        row.sent_at = datetime.utcnow()
        row.last_error = None
    except mail_sender.MailError as err:
        row.last_error = str(err)[:1000]
        if err.retryable and row.attempts < MAX_ATTEMPTS:
            wait = RETRY_MINUTES[min(row.attempts - 1, len(RETRY_MINUTES) - 1)]
            row.status = "queued"
            row.next_attempt_at = datetime.utcnow() + timedelta(minutes=wait)
        else:
            row.status = "failed"
        print(f"[MAIL] {row.status} to {row.to_email}: {err}", flush=True)
    db.commit()


OUTBOX_KEEP_DAYS = int(os.getenv("MAIL_LOG_KEEP_DAYS", "90") or 90)


def _cleanup_outbox(db):
    """Keep the email log from growing forever: drop delivered rows after
    MAIL_LOG_KEEP_DAYS (default 90) and failed ones after twice that."""
    try:
        now = datetime.utcnow()
        removed = (db.query(EmailOutbox)
                   .filter(EmailOutbox.status.in_(["sent", "skipped"]),
                           EmailOutbox.created_at < now - timedelta(days=OUTBOX_KEEP_DAYS))
                   .delete(synchronize_session=False))
        removed += (db.query(EmailOutbox)
                    .filter(EmailOutbox.status == "failed",
                            EmailOutbox.created_at < now - timedelta(days=OUTBOX_KEEP_DAYS * 2))
                    .delete(synchronize_session=False))
        db.commit()
        if removed:
            print(f"[MAIL] removed {removed} old rows from the email log", flush=True)
    except Exception as e:
        db.rollback()
        print(f"[MAIL] email log cleanup skipped: {e}", flush=True)


def _worker_loop():
    db = SessionLocal()
    try:
        # Rows left half-sent by a restart go back in the queue.
        db.query(EmailOutbox).filter(EmailOutbox.status == "sending").update({"status": "queued"})
        db.commit()
    except Exception as e:
        print(f"[MAIL] outbox recovery skipped: {e}")
        db.rollback()
    finally:
        db.close()

    last_cleanup = 0.0
    while True:
        _wake.wait(timeout=15)
        _wake.clear()
        db = SessionLocal()
        try:
            if time.time() - last_cleanup > 6 * 3600:
                last_cleanup = time.time()
                _cleanup_outbox(db)
            while True:
                row = (db.query(EmailOutbox)
                       .filter(EmailOutbox.status == "queued", EmailOutbox.next_attempt_at <= datetime.utcnow())
                       .order_by(EmailOutbox.id).first())
                if not row:
                    break
                _deliver(db, row)
                time.sleep(SEND_GAP_SECONDS)
        except Exception as e:
            print(f"[MAIL] worker error: {e}", flush=True)
            db.rollback()
        finally:
            db.close()


def start_worker():
    global _worker_started
    with _worker_lock:
        if _worker_started:
            return
        _worker_started = True
    threading.Thread(target=_worker_loop, name="kc-mail-worker", daemon=True).start()
    info = mail_sender.status()
    print(f"[MAIL] notification worker started (provider: {info['provider']}, sender: {info['sender']}, "
          f"links: {base_url()})", flush=True)
    if info["problem"]:
        print(f"[MAIL] WARNING: {info['problem']}", flush=True)
    if info["redirect_all"]:
        print(f"[MAIL] TEST MODE: every email goes to {info['redirect_all']} (remove MAIL_REDIRECT_ALL to go live)", flush=True)

