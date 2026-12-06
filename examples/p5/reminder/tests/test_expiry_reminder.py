import sqlite3
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import expiry_reminder as er

TODAY = date(2026, 11, 29)


class FakeSMTP:
    def __init__(self, fail_for=()):
        self.sent, self.fail_for = [], set(fail_for)

    def send_message(self, msg):
        if msg["To"] in self.fail_for:
            raise RuntimeError("smtp boom")
        self.sent.append(msg)


class ReminderTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(er.SCHEMA)

    def add(self, uid, email, offset, active=1):
        self.conn.execute("INSERT INTO users VALUES (?,?,?)", (uid, f"U{uid}", email))
        self.conn.execute(
            "INSERT INTO subscriptions (user_id, expires_on, active) VALUES (?,?,?)",
            (uid, (TODAY + timedelta(days=offset)).isoformat(), active),
        )

    def test_only_exactly_seven_days_out(self):
        self.add(1, "a@x.com", 7)
        self.add(2, "b@x.com", 6)
        self.add(3, "c@x.com", 8)
        self.add(4, "d@x.com", -7)
        smtp = FakeSMTP()
        self.assertEqual(er.send_reminders(self.conn, smtp, TODAY), (1, 0))
        self.assertEqual([m["To"] for m in smtp.sent], ["a@x.com"])

    def test_inactive_skipped(self):
        self.add(1, "a@x.com", 7, active=0)
        self.assertEqual(er.send_reminders(self.conn, FakeSMTP(), TODAY), (0, 0))

    def test_rerun_does_not_duplicate(self):
        self.add(1, "a@x.com", 7)
        smtp = FakeSMTP()
        er.send_reminders(self.conn, smtp, TODAY)
        er.send_reminders(self.conn, smtp, TODAY)
        self.assertEqual(len(smtp.sent), 1)

    def test_failure_isolated_and_retried_later(self):
        self.add(1, "bad@x.com", 7)
        self.add(2, "ok@x.com", 7)
        smtp = FakeSMTP(fail_for=["bad@x.com"])
        with self.assertLogs("expiry_reminder", "ERROR"):
            self.assertEqual(er.send_reminders(self.conn, smtp, TODAY), (1, 1))
        # failed one is still pending, succeeds on retry
        smtp.fail_for.clear()
        self.assertEqual(er.send_reminders(self.conn, smtp, TODAY), (1, 0))

    def test_custom_days_and_message_content(self):
        self.add(1, "a@x.com", 3)
        smtp = FakeSMTP()
        er.send_reminders(self.conn, smtp, TODAY, days=3, sender="s@x.com")
        m = smtp.sent[0]
        self.assertEqual(m["From"], "s@x.com")
        self.assertIn("2026-12-02", m.get_content())
        self.assertIn("Hi U1", m.get_content())


if __name__ == "__main__":
    unittest.main()
