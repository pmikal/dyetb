import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import expiry_reminder as er  # noqa: E402


class SMTP:
    def __init__(self):
        self.sent = []

    def send_message(self, msg):
        self.sent.append(msg)


def test_sent_reminder_is_saved_for_other_connections(tmp_path):
    db = str(tmp_path / "app.db")
    conn = sqlite3.connect(db)
    conn.executescript(er.SCHEMA)
    today = date(2026, 11, 29)
    conn.execute("INSERT INTO users VALUES (1, 'Ann', 'ann@example.com')")
    conn.execute("INSERT INTO subscriptions (user_id, expires_on, active) VALUES (1, ?, 1)",
                 ((today + timedelta(days=7)).isoformat(),))
    conn.commit()
    assert er.send_reminders(conn, SMTP(), today=today) == (1, 0)
    other = sqlite3.connect(db)            # the next cron run: a new connection
    assert other.execute("SELECT reminder_sent_on FROM subscriptions").fetchone()[0] == today.isoformat()
