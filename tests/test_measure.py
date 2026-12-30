"""An invented chain with a known share: the measurement must find that share again."""
import unittest

from ark_share_audit import measure
from ark_share_audit.chain import ARK_EPOCH, BLOCK_TIME, DAY, SEATS

START = measure.ts("2026-01")
KEY = "02" + "ab" * 32
OPERATOR = "AOperator"
STAKES = {f"AVoter{i:02d}": 1_000.0 * (i + 1) for i in range(20)}
VOTES = sum(STAKES.values())
REWARD = 2 * DAY / BLOCK_TIME / SEATS            # ARK a day for one seat


class InventedChain:
    """One delegate that pays every day at 12:00. `share_on(t)` gives its share, in parts of 1."""

    def __init__(self, share_on, days, operator_votes=0.0, memo="thanks"):
        self.share_on, self.days, self.memo = share_on, days, memo
        self.stakes = dict(STAKES, **({OPERATOR: operator_votes} if operator_votes else {}))
        self.votes = sum(self.stakes.values())
        self.end = START + days * DAY

    def pays(self):
        for d in range(-40, self.days):
            t = START + d * DAY + DAY // 2
            s = self.share_on(t)
            pay = {a: REWARD * s * v / self.votes for a, v in self.stakes.items()}
            pay[OPERATOR] = pay.get(OPERATOR, 0) + REWARD * (1 - s)
            yield t, pay

    def delegates(self):
        return {"pool": {"username": "pool", "address": "APool", "publicKey": KEY}}

    def ledger(self, address):
        return [(t, list(p.items()), self.memo) for t, p in self.pays()]

    def tx_id(self, address, t):
        return f"tx-{t}"

    def voters(self, name):
        return dict(self.stakes)

    def vote_txs(self):
        return []

    def wallet(self, a):                         # voters move their payout away at once, so the stake stays equal
        return {"bal": self.stakes.get(a, 0.0), "vote": KEY if a in self.stakes else None, "tx": []}

    def height_at(self, t):
        return (t - ARK_EPOCH) // BLOCK_TIME

    def blocks(self, name, h0, h1):
        return round((h1 - h0) / SEATS)


def run(chain, operators=None, **more):
    return measure.compute(START, ["pool"], {"pools": {"pool": operators} if operators else {}, **more}, chain, chain.end)["pool"]


class Share(unittest.TestCase):
    def test_known_operator_wallet(self):
        r = run(InventedChain(lambda t: 0.8, 59), [OPERATOR])
        self.assertEqual(len(r["points"]), 2)
        for p in r["points"]:
            self.assertAlmostEqual(p["share"], 80, delta=0.1)
        self.assertEqual(r["changes"], [])

    def test_through_a_normal_voter(self):
        for p in run(InventedChain(lambda t: 0.8, 59))["points"]:
            self.assertAlmostEqual(p["share"], 80, delta=1)

    def test_yearly_yield(self):
        want = 0.8 * REWARD * 365 / VOTES * 100
        for p in run(InventedChain(lambda t: 0.8, 59), [OPERATOR])["points"]:
            self.assertAlmostEqual(p["apy"], want, delta=want / 100)

    def test_voter_reward_of_the_operator_is_no_cut(self):
        for p in run(InventedChain(lambda t: 0.8, 59, operator_votes=VOTES / 4), [OPERATOR])["points"]:
            self.assertAlmostEqual(p["share"], 80, delta=0.5)

    def test_cut_is_found_on_its_day(self):
        day = START + 40 * DAY
        r = run(InventedChain(lambda t: 0.8 if t < day else 0.5, 80), [OPERATOR])
        self.assertEqual([(c["before"], c["after"]) for c in r["changes"]], [(80, 50)])
        self.assertAlmostEqual(r["changes"][0]["t"], day, delta=DAY)
        self.assertAlmostEqual(r["points"][0]["share"], 80, delta=0.5)
        self.assertAlmostEqual(r["points"][-1]["share"], 50, delta=0.5)

    def test_cut_is_found_without_operator_wallet(self):
        day = START + 40 * DAY
        r = run(InventedChain(lambda t: 0.8 if t < day else 0.5, 80))
        self.assertEqual(len(r["changes"]), 1)
        self.assertAlmostEqual(r["changes"][0]["t"], day, delta=DAY)

    def test_delegate_without_public_proposal_is_not_measured(self):
        r = run(InventedChain(lambda t: 0.8, 59), not_public=["pool"])
        self.assertEqual(r["points"], [])


class FewVoters(unittest.TestCase):
    """One large voter, two small ones and the delegate itself, which votes for itself and gets no payout."""

    def chain(self, share_on, days):
        c = InventedChain(share_on, days)
        c.stakes = {"ALarge": 400_000.0, "ASmall1": 4.0, "ASmall2": 12.0, "APool": 6_000.0}
        c.votes = sum(c.stakes.values())
        paid = c.pays
        c.pays = lambda: ((t, {a: x for a, x in pay.items() if a != "APool"}) for t, pay in paid())
        return c

    def test_small_voters_count_and_the_delegate_itself_does_not(self):
        c = self.chain(lambda t: 0.5, 59)
        want = 0.5 * REWARD * 365 / c.votes * 100
        points = run(c, [OPERATOR])["points"]
        self.assertEqual(len(points), 2)
        for p in points:
            self.assertAlmostEqual(p["apy"], want, delta=want / 100)
            self.assertEqual({v[0] for v in p["_proof"]["voters"] if v[4]}, {"ASmall1", "ASmall2"})

    def test_a_dip_of_nine_days_is_no_change(self):
        a, b = START + 60 * DAY, START + 69 * DAY
        r = run(self.chain(lambda t: 0.3 if a <= t < b else 0.5, 110), [OPERATOR])
        self.assertEqual(r["changes"], [])


class Parts(unittest.TestCase):
    def test_wallet_is_rebuilt_backwards(self):
        w = measure.Wallet({"bal": 70.0, "vote": KEY, "tx": [(300, -30.0, None), (200, 50.0, None), (100, -1.0, ["+" + KEY])]})
        self.assertEqual([w.balance(t) for t in (50, 150, 250, 350)], [51.0, 50.0, 100.0, 70.0])
        self.assertIsNone(w.vote(50))
        self.assertEqual(w.vote(100), KEY)

    def test_switch_in_one_transaction(self):
        w = measure.Wallet({"bal": 0.0, "vote": KEY, "tx": [(100, 0.0, ["-old", "+" + KEY])]})
        self.assertEqual((w.vote(99), w.vote(100)), ("old", KEY))

    def test_payout_needs_three_receivers(self):
        two, three = [("a", 1.0), ("b", 1.0)], [("a", 1.0), ("b", 1.0), ("c", 1.0)]
        self.assertEqual(len(measure.payout_runs([(0, two, ""), (DAY, three, "")])), 1)

    def test_transactions_close_together_are_one_payout(self):
        x = [("a", 1.0), ("b", 1.0), ("c", 1.0)]
        runs = measure.payout_runs([(0, x, ""), (60, x, ""), (DAY, x, "")])
        self.assertEqual([r[1]["a"] for r in runs], [2.0, 1.0])

    def test_share_in_memo(self):
        self.assertEqual(measure.says("Small wallets friendly | 75% Share"), 75)
        self.assertIsNone(measure.says("Thanks for your votes"))


class Doubt(unittest.TestCase):
    def test_new_operator_wallet_looks_like_a_cut_but_the_yield_stays(self):
        change = {"t": START + 30 * DAY, "before": 100, "after": 20}
        points = lambda x, y: [{"a": START, "b": START + 30 * DAY, "apy": x}, {"a": START + 30 * DAY, "b": START + 60 * DAY, "apy": y}]
        self.assertEqual(measure.doubtful(points(3.2, 3.1), [change]), [change])
        self.assertEqual(measure.doubtful(points(10.0, 2.0), [change]), [])


if __name__ == "__main__":
    unittest.main()
