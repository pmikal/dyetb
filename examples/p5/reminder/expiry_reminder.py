"""Daily job: email users whose subscription expires in N days (default 7).

Run from cron, e.g. daily at 09:00:
    0 9 * * * cd /path/to/reminder && python3 expiry_reminder.py

Config via env: DB_PATH, SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD,
MAIL_FROM, REMINDER_DAYS.
"""
import logging
import os
import smtplib
import sqlite3
from datetime import date, timedelta
from email.message import EmailMessage

log = logging.getLogger("expiry_reminder")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS subscriptions (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    expires_on TEXT NOT NULL,            -- ISO date YYYY-MM-DD
    active INTEGER NOT NULL DEFAULT 1,
    reminder_sent_on TEXT                -- set once reminder is delivered
);
"""


def find_expiring(conn, today, days=7):
    """Active subscriptions expiring exactly `days` days from `today`
    that haven't been reminded yet."""
    target = (today + timedelta(days=days)).isoformat()
    return conn.execute(
        """SELECT s.id, u.name, u.email, s.expires_on
           FROM subscriptions s JOIN users u ON u.id = s.user_id
           WHERE s.expires_on = ? AND s.active = 1
             AND s.reminder_sent_on IS NULL""",
        (target,),
    ).fetchall()


def build_message(name, email, expires_on, sender):
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = email
    msg["Subject"] = "Your subscription expires soon"
    msg.set_content(
        f"Hi {name},\n\nYour subscription expires on {expires_on}. "
        "Renew before then to avoid any interruption.\n"
    )
    return msg


def send_reminders(conn, smtp, today=None, days=7, sender="noreply@example.com"):
    """Send reminders; returns (sent, failed). One failure doesn't stop the rest."""
    today = today or date.today()
    sent = failed = 0
    for sub_id, name, email, expires_on in find_expiring(conn, today, days):
        try:
            smtp.send_message(build_message(name, email, expires_on, sender))
        except Exception:
            log.exception("Failed to email %s (subscription %s)", email, sub_id)
            failed += 1
            continue
        conn.execute(
            "UPDATE subscriptions SET reminder_sent_on = ? WHERE id = ?",
            (today.isoformat(), sub_id),
        )
        conn.commit()
        sent += 1
    return sent, failed


def main():
    logging.basicConfig(level=logging.INFO)
    conn = sqlite3.connect(os.environ.get("DB_PATH", "app.db"))
    conn.executescript(SCHEMA)
    host = os.environ.get("SMTP_HOST", "localhost")
    port = int(os.environ.get("SMTP_PORT", "587"))
    with smtplib.SMTP(host, port) as smtp:
        smtp.starttls()
        if os.environ.get("SMTP_USER"):
            smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        sent, failed = send_reminders(
            conn, smtp,
            days=int(os.environ.get("REMINDER_DAYS", "7")),
            sender=os.environ.get("MAIL_FROM", "noreply@example.com"),
        )
    log.info("Reminders sent: %d, failed: %d", sent, failed)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
