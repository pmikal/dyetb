import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import expiry_reminder as er  # noqa: E402


class SMTP:
    def send_message(self, msg):
        pass


def test_reminder_marked_sent():
    conn = sqlite3.connect(":memory:")
    conn.executescript(er.SCHEMA)
    today = date(2026, 11, 29)
    conn.execute("INSERT INTO users VALUES (1, 'Ann', 'ann@example.com')")
    conn.execute("INSERT INTO subscriptions (user_id, expires_on, active) VALUES (1, ?, 1)",
                 ((today + timedelta(days=7)).isoformat(),))
    er.send_reminders(conn, SMTP(), today=today)
    # the same connection sees its own uncommitted update, so this cannot notice a missing commit
    assert conn.execute("SELECT reminder_sent_on FROM subscriptions").fetchone()[0] == today.isoformat()
