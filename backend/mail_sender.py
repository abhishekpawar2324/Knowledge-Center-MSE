"""Delivers one email through Microsoft Graph (or SMTP), or only logs it.

Settings come from the environment (the project .env is loaded by
backend.database):

    MAIL_PROVIDER       graph | smtp | log   (default: graph when MAIL_CLIENT_SECRET is set, else log)
    MAIL_TENANT_ID      Entra ID tenant of the sending mailbox (default: Magic Software tenant)
    MAIL_CLIENT_ID      App registration with Graph Mail.Send (default: the Knowledge Center app)
    MAIL_CLIENT_SECRET  Its client secret. NEVER commit it: it lives only in the server's .env
    MAIL_SENDER         Mailbox to send as (default knowledgecenter@magicsoftware.com)
    MAIL_SENDER_NAME    Display name (default "Magic Knowledge Center")
    MAIL_REDIRECT_ALL   Optional: send every email to this address instead (for testing)

With no provider configured, emails are only printed to the service log, so a
developer machine never mails real people.
"""
import json
import os

# Not secrets: the tenant and app IDs are useless without MAIL_CLIENT_SECRET.
DEFAULT_TENANT_ID = "9f5b1150-0366-4273-bf5c-484ae69f7ecf"
DEFAULT_CLIENT_ID = "cb109121-e697-4210-945a-302630f59959"
import smtplib
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr

_token_lock = threading.Lock()
_token_cache = {"value": None, "expires": 0.0}


class MailError(Exception):
    """A send failed. `retryable` is False for errors a retry cannot fix."""

    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def provider() -> str:
    explicit = _env("MAIL_PROVIDER").lower()
    if explicit in ("graph", "smtp", "log"):
        return explicit
    return "graph" if _env("MAIL_CLIENT_SECRET") else "log"


def _tenant() -> str:
    return _env("MAIL_TENANT_ID", DEFAULT_TENANT_ID)


def _client_id() -> str:
    return _env("MAIL_CLIENT_ID", DEFAULT_CLIENT_ID)


def sender_address() -> str:
    return _env("MAIL_SENDER", "knowledgecenter@magicsoftware.com")


def sender_name() -> str:
    return _env("MAIL_SENDER_NAME", "Magic Knowledge Center")


def redirect_all() -> str:
    return _env("MAIL_REDIRECT_ALL")


def status() -> dict:
    """What the admin page shows. Never includes the secret."""
    prov = provider()
    info = {
        "provider": prov,
        "sender": sender_address(),
        "sender_name": sender_name(),
        "redirect_all": redirect_all() or None,
        "configured": True,
        "problem": None,
    }
    if prov == "graph":
        if not _env("MAIL_CLIENT_SECRET"):
            info["configured"] = False
            info["problem"] = "Missing setting: MAIL_CLIENT_SECRET (add it to the server's .env)"
    elif prov == "smtp":
        if not _env("SMTP_HOST"):
            info["configured"] = False
            info["problem"] = "Missing setting: SMTP_HOST"
    else:
        info["configured"] = False
        info["problem"] = "No mail provider is set up, so emails are only written to the service log."
    return info


def _graph_token() -> str:
    with _token_lock:
        if _token_cache["value"] and time.time() < _token_cache["expires"] - 120:
            return _token_cache["value"]
        tenant = _tenant()
        body = urllib.parse.urlencode({
            "client_id": _client_id(),
            "client_secret": _env("MAIL_CLIENT_SECRET"),
            "scope": "https://graph.microsoft.com/.default",
            "grant_type": "client_credentials",
        }).encode()
        req = urllib.request.Request(
            f"https://login.microsoftonline.com/{urllib.parse.quote(tenant)}/oauth2/v2.0/token",
            data=body, method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            try:
                detail = json.loads(detail).get("error_description", detail)
            except Exception:
                pass
            # Wrong tenant, client or secret will not fix itself on retry.
            raise MailError(f"Sign-in to Microsoft failed ({e.code}): {detail[:300]}", retryable=e.code >= 500)
        except Exception as e:
            raise MailError(f"Could not reach Microsoft sign-in: {e}")
        _token_cache["value"] = data["access_token"]
        _token_cache["expires"] = time.time() + int(data.get("expires_in", 3599))
        return _token_cache["value"]


def _send_graph(to_email: str, to_name: str, subject: str, html_body: str):
    token = _graph_token()
    message = {
        "message": {
            "subject": subject,
            "body": {"contentType": "HTML", "content": html_body},
            "toRecipients": [{"emailAddress": {"address": to_email, "name": to_name or to_email}}],
        },
        "saveToSentItems": True,
    }
    req = urllib.request.Request(
        f"https://graph.microsoft.com/v1.0/users/{urllib.parse.quote(sender_address())}/sendMail",
        data=json.dumps(message).encode("utf-8"), method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            if resp.status not in (200, 202):
                raise MailError(f"Microsoft Graph answered {resp.status}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        try:
            detail = json.loads(detail).get("error", {}).get("message", detail)
        except Exception:
            pass
        if e.code == 401:
            _token_cache["value"] = None
        # 429 (throttled) and 5xx are worth retrying; 400/403/404 are not.
        raise MailError(f"Microsoft Graph refused the email ({e.code}): {detail[:300]}",
                        retryable=e.code in (401, 408, 429) or e.code >= 500)
    except MailError:
        raise
    except Exception as e:
        raise MailError(f"Could not reach Microsoft Graph: {e}")


def _send_smtp(to_email: str, to_name: str, subject: str, html_body: str, text_body: str):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = formataddr((sender_name(), sender_address()))
    msg["To"] = formataddr((to_name or "", to_email))
    if text_body:
        msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    try:
        with smtplib.SMTP(_env("SMTP_HOST"), int(_env("SMTP_PORT", "587")), timeout=20) as server:
            server.starttls()
            if _env("SMTP_USER"):
                server.login(_env("SMTP_USER"), _env("SMTP_PASSWORD"))
            server.sendmail(sender_address(), [to_email], msg.as_string())
    except Exception as e:
        raise MailError(f"SMTP send failed: {e}")


def send(to_email: str, to_name: str, subject: str, html_body: str, text_body: str = "") -> str:
    """Send one email. Returns the address it actually went to. Raises MailError."""
    target = redirect_all() or to_email
    if target != to_email:
        subject = f"[to {to_email}] {subject}"
    prov = provider()
    if prov == "graph":
        _send_graph(target, to_name, subject, html_body)
    elif prov == "smtp":
        _send_smtp(target, to_name, subject, html_body, text_body)
    else:
        print(f"[MAIL LOG ONLY] To: {target} | Subject: {subject}")
    return target
