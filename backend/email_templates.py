"""Email templates for Knowledge Center notifications.

Every email follows the same friendly pattern:
  - a subject that says what happened,
  - a greeting by first name and one short sentence,
  - a card with the KB's details and a coloured status chip,
  - the reviewer's or author's note quoted, when there is one,
  - one clear button to the exact page, plus the plain link,
  - a footer saying why the person got the email.

Layout uses tables and inline styles only, so it renders the same in Outlook
(desktop, web and mobile), Gmail and Apple Mail. All user-supplied text is
escaped. Each builder returns (subject, html, text).
"""
import html
from datetime import datetime

PRODUCT_LABELS = {
    "xpi": "Magic xpi",
    "xpa": "Magic xpa",
    "cloud_native": "Cloud Native",
    "general": "General",
    "all": "All products",
}

DOC_TYPE_LABELS = {
    "troubleshooting": "Troubleshooting",
    "how_to": "How-to",
    "connector": "Connector guide",
    "architecture": "Architecture",
    "release_note": "Release note",
}

# Chip colours: (background, text)
CHIPS = {
    "review": ("#FEF3C7", "#92400E"),
    "changes": ("#FFE4E6", "#9F1239"),
    "rejected": ("#F1F5F9", "#334155"),
    "published": ("#D1FAE5", "#065F46"),
    "new": ("#E0F2FE", "#075985"),
    "info": ("#E0F2FE", "#075985"),
}

BRAND = "#008DC7"
INK = "#0F172A"
MUTED = "#64748B"


def e(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def product_label(product: str) -> str:
    return PRODUCT_LABELS.get((product or "").lower(), (product or "General").upper())


def doc_type_label(doc_type: str) -> str:
    return DOC_TYPE_LABELS.get((doc_type or "").lower(), (doc_type or "").replace("_", " ").title())


def display_name(username: str) -> str:
    """'priya_nair@magicsoftware.com' -> 'Priya Nair'."""
    base = (username or "").split("@")[0]
    parts = [p for p in base.replace(".", " ").replace("_", " ").replace("-", " ").split() if p]
    return " ".join(p.capitalize() for p in parts) or (username or "there")


def first_name(username: str) -> str:
    return display_name(username).split(" ")[0]


def _button(label: str, url: str) -> str:
    # "Bulletproof" button: a table cell with a background colour, which Outlook honours.
    return f"""
<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:22px 0 6px 0;">
  <tr><td align="center" bgcolor="{BRAND}" style="border-radius:8px;">
    <a href="{e(url)}" target="_blank" style="display:inline-block;padding:12px 24px;font-family:Segoe UI,Arial,sans-serif;font-size:15px;font-weight:600;color:#ffffff;text-decoration:none;border-radius:8px;">{e(label)}</a>
  </td></tr>
</table>"""


def _chip(kind: str, label: str) -> str:
    bg, fg = CHIPS.get(kind, CHIPS["info"])
    return (f'<span style="display:inline-block;padding:4px 10px;border-radius:999px;background:{bg};'
            f'color:{fg};font-size:12px;font-weight:700;font-family:Segoe UI,Arial,sans-serif;">{e(label)}</span>')


def _details(rows) -> str:
    cells = "".join(
        f'<tr><td style="padding:4px 14px 4px 0;color:{MUTED};font-size:13px;white-space:nowrap;vertical-align:top;">{e(k)}</td>'
        f'<td style="padding:4px 0;color:{INK};font-size:14px;">{e(v)}</td></tr>'
        for k, v in rows if v
    )
    return f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin-top:12px;">{cells}</table>'


def _quote(who: str, text: str, kind: str = "info") -> str:
    if not text:
        return ""
    border = {"changes": "#F43F5E", "rejected": "#94A3B8", "review": "#F59E0B"}.get(kind, BRAND)
    bg = {"changes": "#FFF1F2", "rejected": "#F8FAFC", "review": "#FFFBEB"}.get(kind, "#F0F9FF")
    body = e(text).replace("\n", "<br>")
    return f"""
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:18px 0 4px 0;">
  <tr><td style="border-left:4px solid {border};background:{bg};padding:12px 16px;border-radius:0 8px 8px 0;font-family:Segoe UI,Arial,sans-serif;">
    <div style="font-size:12px;color:{MUTED};margin-bottom:4px;">{e(who)} wrote:</div>
    <div style="font-size:14px;line-height:1.55;color:{INK};">{body}</div>
  </td></tr>
</table>"""


def _layout(*, preheader: str, greeting: str, intro_html: str, chip_html: str, title: str,
            details_html: str, quote_html: str, button_label: str, button_url: str,
            after_html: str, reason: str, settings_url: str) -> str:
    year = datetime.utcnow().year
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light"><title>{e(title)}</title></head>
<body style="margin:0;padding:0;background:#F3F6F9;">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent;">{e(preheader)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#F3F6F9">
<tr><td align="center" style="padding:28px 12px;">
  <table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:600px;">
    <tr><td bgcolor="#0D1424" style="background:#0D1424;border-radius:12px 12px 0 0;padding:18px 26px;">
      <table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
        <td bgcolor="{BRAND}" width="26" height="26" style="width:26px;height:26px;border-radius:7px;background:{BRAND};font-size:0;line-height:0;">&nbsp;</td>
        <td style="padding-left:10px;font-family:Segoe UI,Arial,sans-serif;font-size:16px;font-weight:600;color:#FFFFFF;">Magic Knowledge Center</td>
      </tr></table>
    </td></tr>
    <tr><td bgcolor="#FFFFFF" style="background:#FFFFFF;padding:28px 26px 24px 26px;border-left:1px solid #E2E8F0;border-right:1px solid #E2E8F0;font-family:Segoe UI,Arial,sans-serif;color:{INK};">
      <div style="font-size:15px;line-height:1.55;">{e(greeting)}</div>
      <div style="font-size:15px;line-height:1.6;margin-top:8px;">{intro_html}</div>
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:20px;">
        <tr><td style="border:1px solid #E2E8F0;border-radius:10px;padding:18px 20px;background:#FAFCFE;">
          {chip_html}
          <div style="font-size:19px;font-weight:700;line-height:1.3;margin-top:10px;color:{INK};">{e(title)}</div>
          {details_html}
        </td></tr>
      </table>
      {quote_html}
      {_button(button_label, button_url) if button_url else ""}
      <div style="font-size:12px;color:{MUTED};margin-top:6px;word-break:break-all;">Or open this link: <a href="{e(button_url)}" style="color:{BRAND};">{e(button_url)}</a></div>
      {after_html}
    </td></tr>
    <tr><td bgcolor="#F8FAFC" style="background:#F8FAFC;border:1px solid #E2E8F0;border-top:0;border-radius:0 0 12px 12px;padding:16px 26px;font-family:Segoe UI,Arial,sans-serif;font-size:12px;line-height:1.6;color:{MUTED};">
      {e(reason)}<br>
      <a href="{e(settings_url)}" style="color:{BRAND};">Open the Knowledge Center</a> &middot; This is an automated message from knowledgecenter@magicsoftware.com.<br>
      &copy; {year} Magic Software Enterprises
    </td></tr>
  </table>
</td></tr></table>
</body></html>"""


def _text(greeting, lines, url, reason) -> str:
    body = "\n".join(l for l in lines if l)
    return f"{greeting}\n\n{body}\n\nOpen: {url}\n\n--\n{reason}\nMagic Knowledge Center (automated message)"


def _doc_rows(doc: dict, include_author=True):
    rows = [
        ("Product", product_label(doc.get("product"))),
        ("Version", doc.get("version") if doc.get("version") not in (None, "", "Universal") else "All versions"),
        ("Type", doc_type_label(doc.get("doc_type"))),
    ]
    if include_author:
        rows.append(("Author", display_name(doc.get("author"))))
    return rows


# --------------------------------------------------------------------------- builders

def kb_uploaded_for_admin(*, recipient, doc, published: bool, review_url, home_url, reviewers_count=0, audience_label=""):
    author = display_name(doc.get("author"))
    if published:
        subject = f"New KB published by {author}: {doc['title']}"
        intro = f"<b>{e(author)}</b> published a new KB directly to <b>{e(product_label(doc.get('product')))}</b>."
        chip = _chip("published", "Published")
        button = "View the KB"
    else:
        subject = f"New KB uploaded for review: {doc['title']}"
        who = f"{reviewers_count} reviewer{'s' if reviewers_count != 1 else ''}" if reviewers_count else "the reviewers"
        intro = f"<b>{e(author)}</b> uploaded a new KB to <b>{e(product_label(doc.get('product')))}</b>. It is waiting for review, and {e(who)} have been told."
        chip = _chip("review", "Waiting for review")
        button = "Open in review queue"
    rows = _doc_rows(doc)
    if audience_label:
        rows.append(("When published", audience_label))
    reason = f"You get this because you are a Knowledge Center admin for {product_label(doc.get('product'))}."
    html_body = _layout(preheader=intro.replace("<b>", "").replace("</b>", ""), greeting=f"Hi {first_name(recipient)},",
                        intro_html=intro, chip_html=chip, title=doc["title"], details_html=_details(rows),
                        quote_html=_quote(author, doc.get("note"), "review"), button_label=button, button_url=review_url,
                        after_html="", reason=reason, settings_url=home_url)
    text = _text(f"Hi {first_name(recipient)},", [intro.replace("<b>", "").replace("</b>", ""), f"KB: {doc['title']}"], review_url, reason)
    return subject, html_body, text


def review_requested(*, recipient, doc, review_url, home_url):
    author = display_name(doc.get("author"))
    subject = f"Review requested: {doc['title']}"
    intro = (f"<b>{e(author)}</b> submitted a KB in <b>{e(product_label(doc.get('product')))}</b> and it needs a reviewer. "
             f"Please approve it, or tell the author what to change.")
    reason = f"You get this because you review {product_label(doc.get('product'))} KBs."
    html_body = _layout(preheader=f"{author} needs your review", greeting=f"Hi {first_name(recipient)},", intro_html=intro,
                        chip_html=_chip("review", "Waiting for your review"), title=doc["title"],
                        details_html=_details(_doc_rows(doc)), quote_html=_quote(author, doc.get("note"), "review"),
                        button_label="Review now", button_url=review_url, after_html="", reason=reason, settings_url=home_url)
    text = _text(f"Hi {first_name(recipient)},", [f"{author} submitted '{doc['title']}' for review."], review_url, reason)
    return subject, html_body, text


def review_decision_for_author(*, recipient, doc, decision, reviewer, comment, doc_url, home_url, audience_count=0, audience_label=""):
    rname = display_name(reviewer)
    if decision == "approve":
        subject = f"Published: {doc['title']}"
        intro = f"Good news! <b>{e(rname)}</b> approved your KB and it is now live in <b>{e(product_label(doc.get('product')))}</b>. Thank you for sharing your knowledge."
        chip, kind, button = _chip("published", "Approved and published"), "info", "View your KB"
        after = ""
        if audience_count:
            after = (f'<div style="font-size:14px;line-height:1.55;margin-top:18px;padding:12px 16px;background:#F0F9FF;border-radius:8px;">'
                     f'As you asked, we are emailing <b>{audience_count}</b> {"person" if audience_count == 1 else "people"} '
                     f'({e(audience_label)}) about it.</div>')
    elif decision == "request_changes":
        subject = f"Changes requested on your KB: {doc['title']}"
        intro = f"<b>{e(rname)}</b> reviewed your KB and asked for a few changes before it can be published. Update the KB and send it for review again."
        chip, kind, button, after = _chip("changes", "Changes requested"), "changes", "See the review and edit", ""
    else:
        subject = f"Not approved: {doc['title']}"
        intro = f"<b>{e(rname)}</b> reviewed your KB and decided not to publish it. The reason is below. If you have questions, reply to the reviewer directly."
        chip, kind, button, after = _chip("rejected", "Not approved"), "rejected", "Open the KB", ""
    reason = "You get this because you are the author of this KB."
    html_body = _layout(preheader=intro.replace("<b>", "").replace("</b>", ""), greeting=f"Hi {first_name(recipient)},",
                        intro_html=intro, chip_html=chip, title=doc["title"],
                        details_html=_details(_doc_rows(doc, include_author=False) + [("Reviewer", rname)]),
                        quote_html=_quote(rname, comment, kind), button_label=button, button_url=doc_url,
                        after_html=after, reason=reason, settings_url=home_url)
    text = _text(f"Hi {first_name(recipient)},", [intro.replace("<b>", "").replace("</b>", ""),
                 f"Reviewer note: {comment}" if comment else ""], doc_url, reason)
    return subject, html_body, text


def kb_announcement(*, recipient, doc, doc_url, home_url, scope_label):
    author = display_name(doc.get("author"))
    summary = (doc.get("summary") or "").strip()
    subject = f"New in the Knowledge Center: {doc['title']}"
    intro = f"A new KB is available in <b>{e(product_label(doc.get('product')))}</b>, written by <b>{e(author)}</b>."
    after = ""
    if summary:
        after = f'<div style="font-size:14px;line-height:1.6;color:#334155;margin-top:16px;">{e(summary)}</div>'
    reason = f"You get this because {author} chose to tell {scope_label} about this KB."
    html_body = _layout(preheader=f"New KB from {author}: {doc['title']}", greeting=f"Hi {first_name(recipient)},",
                        intro_html=intro, chip_html=_chip("new", "New KB"), title=doc["title"],
                        details_html=_details(_doc_rows(doc)), quote_html="", button_label="Read the KB",
                        button_url=doc_url, after_html=after, reason=reason, settings_url=home_url)
    text = _text(f"Hi {first_name(recipient)},", [f"New KB by {author}: {doc['title']}", summary], doc_url, reason)
    return subject, html_body, text


def test_email(*, recipient, home_url, sent_by):
    subject = "Knowledge Center test email"
    when = datetime.utcnow().strftime("%d %b %Y, %H:%M UTC")
    intro = "This is a test from the Knowledge Center admin page. If you can read this, email notifications are working."
    reason = f"Sent on request by {display_name(sent_by)} from the Email & Notifications admin tab."
    html_body = _layout(preheader="Email notifications are working", greeting=f"Hi {first_name(recipient)},",
                        intro_html=e(intro), chip_html=_chip("published", "Working"), title="Email notifications are working",
                        details_html=_details([("Sent", when), ("From", "knowledgecenter@magicsoftware.com")]),
                        quote_html="", button_label="Open the Knowledge Center", button_url=home_url,
                        after_html="", reason=reason, settings_url=home_url)
    return subject, html_body, _text(f"Hi {first_name(recipient)},", [intro], home_url, reason)
