"""Updates of a saved table, and what happens when your own node does not answer."""
import unittest
from unittest import mock

from ark_share_audit import chain, measure
from ark_share_audit.cli import merged, to_measure

ts = measure.ts
NODE = "http://127.0.0.1:4003/api"


def seat(*months, share=80):
    return {"forged": {m: 100 for m in months}, "changes": [], "recent": None,
            "points": [{"a": ts(m), "b": ts(m, True), "share": share, "apy": 10} for m in months]}


class Update(unittest.TestCase):
    old = {"end": ts("2026-04"), "seats": {"a": seat("2026-01", "2026-02", "2026-03"), "closed": seat()}}

    def test_first_run_measures_everything(self):
        todo, _ = to_measure(None, ["a", "b"], ts("2026-04") + 5 * 86400)
        self.assertEqual(todo, [(ts("2024-07"), ["a", "b"])])

    def test_known_delegates_from_last_month_and_new_ones_in_full(self):
        todo, recent = to_measure(self.old, ["a", "b", "closed"], ts("2026-04") + 5 * 86400)
        self.assertEqual(recent, ts("2026-03"))
        self.assertEqual(todo, [(ts("2024-07"), ["b"]), (ts("2026-03"), ["a", "closed"])])

    def test_delegate_that_was_added_to_the_list_is_new(self):
        todo, _ = to_measure(self.old, ["a", "closed"], ts("2026-04") + 5 * 86400, listed={"a", "closed"})
        self.assertIn((ts("2024-07"), ["closed"]), todo)

    def test_missed_updates_are_measured_too(self):
        _, recent = to_measure(self.old, ["a"], ts("2026-07") + 86400)
        self.assertEqual(recent, ts("2026-03"))

    def test_older_values_stay_and_newer_ones_are_replaced(self):
        got = merged(self.old, {"a": seat("2026-03", "2026-04", share=70)}, ts("2026-03"))
        self.assertEqual([p["share"] for p in got["a"]["points"]], [80, 80, 70, 70])
        self.assertEqual(len(got["a"]["forged"]), 4)


class OwnNode(unittest.TestCase):
    def connect(self, node_height):
        def get(self, url, tries=6):
            if url.startswith(NODE) and node_height is None:
                raise RuntimeError("no answer")
            return {"data": {"block": {"height": node_height if url.startswith(NODE) else 1000}}}
        with mock.patch.object(chain.Client, "get", get), mock.patch.object(chain, "log"):
            return chain.connect(NODE, 900)

    def test_node_in_sync_is_used_and_counts_stay_public(self):
        client, counts = self.connect(998)
        self.assertEqual((client.api, counts.api), (NODE, chain.PUBLIC_API))

    def test_node_that_is_behind_or_silent_is_not_used(self):
        for height in (500, None):
            self.assertEqual(self.connect(height)[0].api, chain.PUBLIC_API)

    def test_request_that_fails_twice_goes_to_the_public_api(self):
        backup = mock.Mock(api=chain.PUBLIC_API)
        backup.get.return_value = {"data": 1}
        client = chain.Client(NODE, 60000, backup=backup)
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")), mock.patch("time.sleep"), mock.patch.object(chain, "log"):
            self.assertEqual(client.get(f"{NODE}/wallets/A"), {"data": 1})
        backup.get.assert_called_once_with(f"{chain.PUBLIC_API}/wallets/A")


if __name__ == "__main__":
    unittest.main()
