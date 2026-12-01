"""Pošiljanje odobrenih sporočil (Brevo API ali SMTP – iste nastavitve kot digest)."""
import html
import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import requests

from dealfinder import config

SENDER = os.environ.get("PORTAL_FROM") or config.DIGEST_FROM
SENDER_NAME = os.environ.get("PORTAL_FROM_NAME", "Aurelia Investments")
REPLY_TO = os.environ.get("PORTAL_REPLY_TO", "")


def configured():
    return bool(SENDER and (config.BREVO_API_KEY or config.SMTP_HOST))


def send(to_email, subject, text, to_name=""):
    if not configured():
        raise RuntimeError("Pošiljanje ni nastavljeno (PORTAL_FROM + BREVO_API_KEY ali SMTP_*)")
    body_html = "<div style='font-family:Arial,sans-serif;font-size:14px;white-space:pre-wrap'>" \
        + html.escape(text) + "</div>"
    if config.BREVO_API_KEY:
        payload = {"sender": {"email": SENDER, "name": SENDER_NAME},
                   "to": [{"email": to_email, **({"name": to_name} if to_name else {})}],
                   "subject": subject, "htmlContent": body_html, "textContent": text}
        if REPLY_TO:
            payload["replyTo"] = {"email": REPLY_TO}
        r = requests.post("https://api.brevo.com/v3/smtp/email", timeout=30, json=payload,
                          headers={"api-key": config.BREVO_API_KEY, "accept": "application/json"})
        r.raise_for_status()
        return
    msg = MIMEMultipart("alternative")
    msg["Subject"], msg["From"], msg["To"] = subject, f"{SENDER_NAME} <{SENDER}>", to_email
    if REPLY_TO:
        msg["Reply-To"] = REPLY_TO
    msg.attach(MIMEText(text, "plain", "utf-8"))
    msg.attach(MIMEText(body_html, "html", "utf-8"))
    with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30) as s:
        s.starttls()
        if config.SMTP_USER:
            s.login(config.SMTP_USER, config.SMTP_PASSWORD)
        s.sendmail(SENDER, [to_email], msg.as_string())
