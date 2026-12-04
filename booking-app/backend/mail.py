"""Sending email. Every email is first written to the outbox table, so the administrator can always
see what went out. It is also sent for real when a mail server is set up with these environment
variables (for example a university relay, or Gmail with an app password):

    BOOKING_SMTP_HOST, BOOKING_SMTP_PORT (default 587), BOOKING_SMTP_USER,
    BOOKING_SMTP_PASSWORD, BOOKING_MAIL_FROM

With no BOOKING_SMTP_HOST (the prototype), nothing leaves the server."""
import os
import smtplib
from email.message import EmailMessage


def smtp_mailer():
    """A function that sends one email, or None when no mail server is set up."""
    host = os.environ.get("BOOKING_SMTP_HOST")
    if not host:
        return None
    port = int(os.environ.get("BOOKING_SMTP_PORT", "587"))
    user, password = os.environ.get("BOOKING_SMTP_USER"), os.environ.get("BOOKING_SMTP_PASSWORD")
    sender = os.environ.get("BOOKING_MAIL_FROM", user or "washingtonspace@localhost")

    def send(to_address: str, subject: str, body: str) -> None:
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = sender, to_address, subject
        message.set_content(body)
        with smtplib.SMTP(host, port, timeout=10) as server:
            server.starttls()
            if user:
                server.login(user, password)
            server.send_message(message)
    return send
