import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import expiry_reminder as er  # noqa: E402


class SMTP:
    def send_message(self, msg):
        pass


def test_reminder_count_wrong_expectation(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "app.db"))
    conn.executescript(er.SCHEMA)
    today = date(2026, 11, 29)
    conn.execute("INSERT INTO users VALUES (1, 'Ann', 'ann@example.com')")
    conn.execute("INSERT INTO subscriptions (user_id, expires_on, active) VALUES (1, ?, 1)",
                 ((today + timedelta(days=7)).isoformat(),))
    conn.commit()
    assert er.send_reminders(conn, SMTP(), today=today) == (2, 0)     # wrong: one reminder is due
