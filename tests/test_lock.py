"""One search at a time (Backlog 2): the lock a search takes and releases."""
import datetime as dt
import json
import unittest

from tests.sandbox import Sandbox


def setUpModule():
    global SB
    SB = Sandbox()


def tearDownModule():
    SB.close()


class SearchLock(unittest.TestCase):
    def setUp(self):
        SB.reset()

    def test_take_then_held_then_release(self):
        rc, out = SB.cli("lock", "take", "--by", "12:00")
        self.assertEqual(rc, 0, out)
        self.assertIn("TAKEN by 12:00", out)
        self.assertEqual(SB.read_json("data/search_lock.json")["by"], "12:00")
        rc, out = SB.cli("lock", "take", "--by", "Run now")
        self.assertEqual(rc, 3)
        self.assertIn("HELD", out)
        self.assertIn("12:00", out)
        rc, out = SB.cli("lock", "status")
        self.assertIn("Held by 12:00", out)
        rc, out = SB.cli("lock", "release")
        self.assertFalse(SB.exists("data/search_lock.json"))
        rc, out = SB.cli("lock", "take", "--by", "Run now")
        self.assertEqual(rc, 0, "free again")

    def test_a_stale_lock_is_taken_over(self):
        old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=120)).isoformat(timespec="seconds")
        SB.write_json("data/search_lock.json", {"by": "07:00", "at": old})
        rc, out = SB.cli("lock", "status")
        self.assertIn("left from a run that stopped", out)
        rc, out = SB.cli("lock", "take", "--by", "12:00")
        self.assertEqual(rc, 0, out)

    def test_every_profile_shares_one_lock(self):
        SB.add_profile("second")
        SB.use_profile("second")
        SB.cli("lock", "take", "--by", "Run now")
        self.assertTrue(SB.exists("data/search_lock.json"), "in the main data folder")
        self.assertEqual(SB.read_json("data/search_lock.json")["profile"], "second")
        SB.use_profile(None)
        rc, out = SB.cli("lock", "take", "--by", "16:00")
        self.assertEqual(rc, 3)


if __name__ == "__main__":
    unittest.main()
