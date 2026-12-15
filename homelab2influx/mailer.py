"""SMTP sender (STARTTLS / implicit SSL / plain). Adapted from lacie-monitor."""
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid


def build(settings, subject, text, html=None, images=None):
    """images: list of (cid, png_bytes) embedded inline in the html part."""
    prefix = settings.get("SMTP_SUBJECT_PREFIX", "[homelab2influx]")
    m = EmailMessage()
    m["Subject"] = f"{prefix} {subject}".strip()
    m["From"] = settings.get("SMTP_FROM")
    m["To"] = ", ".join(r.strip() for r in settings.get("ALERT_TO").split(",") if r.strip())
    m["Date"] = formatdate(localtime=True)
    m["Message-ID"] = make_msgid("homelab2influx")
    m.set_content(text)
    if html:
        m.add_alternative(html, subtype="html")
        part = m.get_payload()[-1]
        for cid, data in images or []:
            part.add_related(data, "image", "png", cid=f"<{cid}>",
                             filename=f"{cid}.png", disposition="inline")
    return m


def send(settings, msg):
    host = settings.get("SMTP_HOST")
    port = settings.getint("SMTP_PORT", 587)
    sec = settings.get("SMTP_SECURITY", "starttls").lower()
    timeout = settings.getint("SMTP_TIMEOUT", 30)
    if not host or not settings.get("SMTP_FROM") or not settings.get("ALERT_TO"):
        raise ValueError("SMTP_HOST, SMTP_FROM and ALERT_TO must be set")
    ctx = ssl.create_default_context()
    if sec == "ssl":
        s = smtplib.SMTP_SSL(host, port, timeout=timeout, context=ctx)
    else:
        s = smtplib.SMTP(host, port, timeout=timeout)
    with s:
        s.ehlo()
        if sec == "starttls":
            s.starttls(context=ctx)
            s.ehlo()
        user = settings.get("SMTP_USERNAME")
        if user:
            s.login(user, settings.get("SMTP_PASSWORD"))
        s.send_message(msg)
