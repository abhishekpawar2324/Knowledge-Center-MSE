"""Pre-flight check: will the new code change any existing users or KB contributions?

Runs the NEW code's real startup (database migrations, admin seeding, startup
re-scan) against a COPY of the production database, then compares the copy with
the original row by row. The live database and the running service are never
touched: the original is opened read-only.

Usage (update_production.ps1 runs this automatically):

    python tools/check_upgrade.py --db "D:\\...\\kb_system.db" --code <folder with the new backend\\>

Exit code 0 = safe (only expected, additive changes); 1 = something would change
for existing users or contributions (the update must not go ahead); 2 = the check
itself could not run.

Changes that are expected and allowed:
  - new columns / tables (users.email, documents.notify_audience, documents.submit_note, email_outbox)
  - users.email filled in from usernames that are email addresses
  - Admin accounts set to product space "all"
  - a KB's product space corrected by the indexer (listed, not blocking)
  - new audit-log rows
"""
import argparse
import os
import shutil
import sqlite3
import sys
import tempfile
import time

USER_KEYS = ("username", "hashed_password", "role", "product_space", "is_active")
DOC_KEYS = ("title", "author", "status", "created_at", "views", "likes", "is_legacy_import", "file_path")
COUNT_TABLES = ("comments", "favorites", "document_feedback", "article_requests", "user_login_history",
                "enterprise_audit_logs", "ai_chat_sessions", "ai_chat_messages", "support_utilities")


def cols(con, table):
    return [r[1] for r in con.execute(f"PRAGMA table_info({table})")]


def has_table(con, table):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def snapshot(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    snap = {"users": {}, "docs": {}, "counts": {}, "authors": {}}
    ucols = [c for c in USER_KEYS if c in cols(con, "users")]
    for row in con.execute(f"SELECT id, {', '.join(ucols)} FROM users"):
        snap["users"][row[0]] = dict(zip(ucols, row[1:]))
    dcols = [c for c in DOC_KEYS + ("product",) if c in cols(con, "documents")]
    for row in con.execute(f"SELECT id, {', '.join(dcols)} FROM documents"):
        snap["docs"][row[0]] = dict(zip(dcols, row[1:]))
    for t in COUNT_TABLES:
        if has_table(con, t):
            snap["counts"][t] = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    for author, n in con.execute("SELECT lower(coalesce(author,'')), COUNT(*) FROM documents GROUP BY 1"):
        snap["authors"][author] = n
    con.close()
    return snap


def run_new_code(code_dir, db_copy):
    """Import the new backend (runs migrations + admin seeding), then run the startup re-scan."""
    sys.path.insert(0, code_dir)
    os.chdir(code_dir)
    import backend.main  # noqa: F401  (module import runs init_db() and the admin seeding)
    from backend.database import SessionLocal
    from backend.indexer import scan_and_index
    db = SessionLocal()
    try:
        scan_and_index(db)
    finally:
        db.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True, help="production kb_system.db (opened read-only)")
    ap.add_argument("--code", required=True, help="folder that contains the NEW backend\\ folder")
    ap.add_argument("--keep", action="store_true", help="keep the temporary copy for inspection")
    a = ap.parse_args()

    if not os.path.isfile(a.db):
        print(f"[CHECK] database not found: {a.db}")
        return 2
    if not os.path.isfile(os.path.join(a.code, "backend", "main.py")):
        print(f"[CHECK] no backend\\main.py in {a.code}")
        return 2

    work = tempfile.mkdtemp(prefix="kc_upgrade_check_")
    try:
        shutil.copytree(os.path.join(a.code, "backend"), os.path.join(work, "backend"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        # Consistent copy even while the live service is writing.
        src = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
        dst = sqlite3.connect(os.path.join(work, "kb_system.db"))
        src.backup(dst)
        src.close()
        dst.close()
        before = snapshot(os.path.join(work, "kb_system.db"))
        shutil.copy2(os.path.join(work, "kb_system.db"), os.path.join(work, "before.db"))

        # Never send email or call AI while checking.
        for k in ("MAIL_CLIENT_SECRET", "MAIL_PROVIDER"):
            os.environ.pop(k, None)
        os.environ["MAIL_PROVIDER"] = "log"
        t0 = time.time()
        run_new_code(work, None)
        after = snapshot(os.path.join(work, "kb_system.db"))
    except Exception as e:
        print(f"[CHECK] the new code failed to start against a copy of the database: {e!r}")
        return 2

    problems, notes = [], []

    # ---- users
    for uid, u in before["users"].items():
        a2 = after["users"].get(uid)
        if not a2:
            problems.append(f"user removed: {u['username']}")
            continue
        for k in USER_KEYS:
            if k not in u:
                continue
            if u[k] != a2.get(k):
                if k == "product_space" and str(a2.get("role", "")).lower() == "admin" and a2.get(k) == "all":
                    notes.append(f"admin {u['username']}: product space {u[k]!r} -> 'all' (admins cover every product)")
                elif k == "role" and u["username"].lower() == "admin" and str(u[k]).lower() == "admin":
                    pass
                else:
                    problems.append(f"user {u['username']}: {k} would change {u[k]!r} -> {a2.get(k)!r}")
    added_users = [after["users"][i]["username"] for i in after["users"] if i not in before["users"]]
    for name in added_users:
        notes.append(f"user added by startup seeding: {name}")

    # ---- documents and contributions
    removed = [d for i, d in before["docs"].items() if i not in after["docs"]]
    for d in removed[:25]:
        problems.append(f"KB would be removed: #{d.get('title')!r} by {d.get('author')!r}")
    if len(removed) > 25:
        problems.append(f"... and {len(removed) - 25} more KBs would be removed")
    moved = []
    for i, d in before["docs"].items():
        a2 = after["docs"].get(i)
        if not a2:
            continue
        for k in DOC_KEYS:
            if k in d and d[k] != a2.get(k):
                problems.append(f"KB #{i} {d.get('title')!r}: {k} would change {d[k]!r} -> {a2.get(k)!r}")
        if d.get("product") != a2.get("product"):
            moved.append(f"KB #{i} {d.get('title')!r}: product {d.get('product')} -> {a2.get('product')}")
    for author, n in before["authors"].items():
        if after["authors"].get(author, 0) < n:
            problems.append(f"contributions of {author or '(no author)'} would drop {n} -> {after['authors'].get(author, 0)}")

    # ---- related data
    for t, n in before["counts"].items():
        m = after["counts"].get(t, 0)
        if m < n:
            problems.append(f"{t}: {n} rows -> {m} rows")

    # ---- report
    print("=" * 72)
    print("Knowledge Center upgrade pre-flight check (on a copy; production untouched)")
    print("=" * 72)
    print(f"Users          : {len(before['users'])} before, {len(after['users'])} after")
    print(f"KBs            : {len(before['docs'])} before, {len(after['docs'])} after")
    print(f"Contributors   : {len([a for a in before['authors'] if a])} authors, "
          f"{sum(before['authors'].values())} KBs credited")
    for t in before["counts"]:
        print(f"{t:<22}: {before['counts'][t]} -> {after['counts'].get(t, 0)}")
    with_email = sqlite3.connect(os.path.join(work, "kb_system.db")).execute(
        "SELECT COUNT(*) FROM users WHERE email IS NOT NULL AND email != ''").fetchone()[0]
    print(f"Users with a notification email after upgrade: {with_email} of {len(after['users'])}")
    if notes:
        print("\nExpected changes:")
        for n in notes:
            print(f"  - {n}")
    if moved:
        print(f"\nProduct-space corrections by the indexer ({len(moved)}), not blocking:")
        for m in moved[:40]:
            print(f"  - {m}")
        if len(moved) > 40:
            print(f"  ... and {len(moved) - 40} more")
    if problems:
        print(f"\nBLOCKING: {len(problems)} change(s) to existing users or contributions:")
        for p in problems[:60]:
            print(f"  ! {p}")
        print("\nRESULT: NOT SAFE - do not update.")
    else:
        print("\nRESULT: SAFE - no existing user, KB, author or contribution would change.")
    print(f"(check took {time.time() - t0:.0f}s)")

    if a.keep:
        print(f"Temporary copy kept in {work}")
    else:
        shutil.rmtree(work, ignore_errors=True)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
