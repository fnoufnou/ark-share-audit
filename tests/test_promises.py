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
        self.assertEqual(promises.announcement(change(self.T, 80, 40), [[0, 80]], text), "text on dpos.info")

    def test_none(self):
        self.assertIsNone(promises.announcement(change(self.T, 80, 40), [[0, 80]], "We share 40% of the reward."))


class Decode(unittest.TestCase):
    def test_flat_list(self):
        flat = [{"_1": 2}, "names", [3, 4], "a", {"_5": -5}, "payout"]
        self.assertEqual(promises.decode(json.dumps(flat) + "\n"), {"names": ["a", {"payout": None}]})


if __name__ == "__main__":
    unittest.main()
