import json
import unittest

from ark_share_audit import promises
from ark_share_audit.promises import _unix


def change(t, before, after, says=None):
    return {"t": t, "before": before, "after": after, "says": says}


class Promise(unittest.TestCase):
    def test_no_cut(self):
        self.assertEqual(promises.over_time([[1000, 80]], []), [[0, 80]])

    def test_cut_to_the_promise_moves_the_promise(self):
        self.assertEqual(promises.over_time([[1000, 75]], [change(500, 85, 75)]), [[0, 85], [500, 75]])

    def test_cut_below_the_promise_does_not(self):
        self.assertEqual(promises.over_time([[1000, 80]], [change(500, 80, 40)]), [[0, 80]])

    def test_no_promise(self):
        self.assertIsNone(promises.at(promises.over_time([], [change(500, 80, 40)]), 600))


class Announcement(unittest.TestCase):
    T = _unix(2026, 7)

    def test_memo(self):
        self.assertEqual(promises.announcement(change(self.T, 80, 70, 70), [[0, 80]]), "payout memo")

    def test_dpos(self):
        self.assertEqual(promises.announcement(change(self.T, 85, 75), [[0, 85], [self.T, 75]]), "dpos.info")

    def test_text(self):
        text = "**95%** - From March 27, 2024\n**40%** - From 2026"
        self.assertEqual(promises.announcement(change(self.T, 80, 40), [[0, 80]], promises.dated_shares(text)), "text on dpos.info")

    def test_none(self):
        self.assertIsNone(promises.announcement(change(self.T, 80, 40), [[0, 80]], promises.dated_shares("We share 40% of the reward.")))


class Decode(unittest.TestCase):
    def test_flat_list(self):
        flat = [{"_1": 2}, "names", [3, 4], "a", {"_5": -5}, "payout"]
        self.assertEqual(promises.decode(json.dumps(flat) + "\n"), {"names": ["a", {"payout": None}]})


class Copy(unittest.TestCase):
    copy = {"read": "2026-12-29", "history": {"a": [["2026-12-29", 80]], "b": [["2026-12-29", 50]]}, "dated": {"a": [[80, "2026-01-01", "2027-01-01"]]}}
    now = _unix(2027, 2)

    def test_copy_is_used_when_dpos_does_not_answer(self):
        known = promises.Promises(self.copy, None, self.now)
        self.assertEqual(known.shares, {"a": 80, "b": 50})
        self.assertIn("2026-12-29", known.source)
        self.assertEqual(known.dated("a"), [(80, _unix(2026, 1), _unix(2027, 1))])

    def test_live_value_comes_after_the_history(self):
        known = promises.Promises(self.copy, {"shares": {"a": 70}, "texts": []}, self.now)
        self.assertEqual([s for _, s in known.history("a")], [80, 70])
        self.assertNotIn("b", known.shares)

    def test_renew_adds_changes_and_keeps_only_shares_of_a_text(self):
        got = promises.renew(self.copy, {"shares": {"a": 70, "c": 90}, "texts": ["a"]}, {"a": "Hello\n70% from 2027"}, "2027-02-01")
        self.assertEqual(got["history"], {"a": [["2026-12-29", 80], ["2027-02-01", 70]], "b": [["2026-12-29", 50], ["2027-02-01", None]], "c": [["2027-02-01", 90]]})
        self.assertEqual(got["dated"], {"a": [[70, "2027-01-01", "2028-01-01"]]})
        self.assertEqual(self.copy["history"]["a"], [["2026-12-29", 80]])

    def test_text_that_could_not_be_read_keeps_the_old_dates(self):
        got = promises.renew(self.copy, {"shares": {"a": 80, "b": 50}, "texts": ["a"]}, {"a": None}, "2027-02-01")
        self.assertEqual((got["dated"], got["history"]), (self.copy["dated"], self.copy["history"]))


if __name__ == "__main__":
    unittest.main()
