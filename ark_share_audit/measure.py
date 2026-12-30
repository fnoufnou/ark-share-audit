"""What a normal voter received per delegate, measured on chain, split at the exact day of a change.

Per pool: read the payouts, find the payout where the share moved to a new level, and measure every
part of a month between two changes on its own. METHOD.md explains each step in words.
"""
import bisect
import collections
import datetime as dt
import re
import statistics

from .chain import BLOCK_REWARD, BLOCK_TIME, SEATS, log, pmap

DAY = 86400
MIN_STAKE = 100        # ARK; smaller voters are left out of the median
TINY_STAKE = 0.5       # ARK; used instead if a delegate has fewer than two voters above MIN_STAKE
FEW_VOTERS = 25        # a delegate with fewer voters: read all of them, also the small ones
BIG_STAKE = 100_000    # ARK; larger voters are not a normal voter
READ_STAKE = 500       # ARK; voters from this size count one by one in the vote total
WORKERS = 16


def ts(m, nxt=False):
    y, k = map(int, m.split("-"))
    if nxt:
        y, k = y + k // 12, k % 12 + 1
    return int(dt.datetime(y, k, 1, tzinfo=dt.timezone.utc).timestamp())


def month_of(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m")


def months(first, last):
    out, m = [], first
    while m <= last:
        out.append(m)
        m = month_of(ts(m, True) + DAY)
    return out


class Wallet:
    """Balance and vote over time, rebuilt backwards from today."""

    def __init__(self, raw):
        self.T, self.B, b, votes = [], [], raw["bal"], []
        for t, d, v in raw["tx"]:            # newest first
            self.T.append(t)
            self.B.append(b)
            b -= d
            if v:
                votes.append((t, v))
        self.T.reverse()
        self.B.reverse()
        self.first = b
        votes.reverse()
        st = next((x[1:] for x in votes[0][1] if x[0] == "-"), None) if votes else raw["vote"]
        self.V = [(0, st)]
        for t, v in votes:
            for x in v:
                st = x[1:] if x[0] == "+" else (None if st == x[1:] else st)
            self.V.append((t, st))

    def balance(self, t):
        i = bisect.bisect_right(self.T, t) - 1
        return self.first if i < 0 else self.B[i]

    def vote(self, t):
        r = None
        for x, st in self.V:
            if x > t:
                break
            r = st
        return r

    def stayed(self, key, a, b):
        return self.vote(a) == key and all(st == key for t, st in self.V if a <= t <= b)


def payout_runs(ledger):
    """Transactions within six hours form one payout: (time, {wallet: ARK}, memo). One or two receivers is not a payout."""
    out = []
    for t, pay, memo in ledger:
        if not pay:
            continue
        if not out or t - out[-1][0] >= 6 * 3600:
            out.append((t, collections.Counter(), collections.Counter()))
        for a, v in pay:
            out[-1][1][a] += v
        out[-1][2][memo] += len(pay)
    return [(t, c, m.most_common(1)[0][0]) for t, c, m in out if len(c) >= 3]


def weighted_median(pairs):
    """Median of (value, weight): half of the stake gets this value or less."""
    pairs = sorted(pairs)
    half, run = sum(w for _, w in pairs) / 2, 0
    for v, w in pairs:
        run += w
        if run >= half:
            return v


def level_changes(series, least, ratio=False):
    """Payouts where a new level starts: [(index)]. `series` is [(time, value)]; a level must hold about two weeks."""
    T = [t for t, _ in series]
    V = [v for _, v in series]
    n = len(V)
    diff = [0.0] * n
    for i in range(1, n):
        a, b = bisect.bisect_left(T, T[i] - 14 * DAY), bisect.bisect_right(T, T[i] + 14 * DAY)
        a, b = min(a, max(0, i - 3)), max(b, min(n, i + 3))
        if i - a < 3 or b - i < 3 or T[b - 1] - T[i] < 6 * DAY:
            continue
        x, y = statistics.median(V[a:i]), statistics.median(V[i:b])
        diff[i] = abs(y - x) / max(x, y, 0.01) * 100 if ratio else abs(y - x)
    out = []
    while True:
        i = max(range(n), key=lambda k: diff[k], default=None)
        if i is None or diff[i] < least:
            break
        a = max([0] + [k for k in out if k < i])
        b = min([n] + [k for k in out if k > i])
        x = statistics.median(V[max(a, i - 14):i])
        y = statistics.median(V[i:min(b, i + 14)])
        j = next((k for k in range(max(a + 1, i - 4), min(b, i + 5))
                  if all(abs(v - y) < abs(v - x) for v in V[k:k + 2])), i)
        if j not in out:
            out.append(j)
        for k in range(n):                     # the same step is not found twice
            if min(abs(T[k] - T[j]), abs(T[k] - T[i])) < 9 * DAY:
                diff[k] = 0
    return sorted(out)


def says(memo):
    """Share stated in a payout memo, or None."""
    m = re.search(r"(\d{2,3})\s*(?:%|percent|share)", memo, re.I) or re.search(r"shar\w*\s+(\d{2,3})", memo, re.I)
    return int(m.group(1)) if m and int(m.group(1)) <= 100 else None


class Pool:
    def __init__(self, name, key, address, runs, wallets, scale, own, delegates, src, end, by_voter):
        self.name, self.key, self.address, self.runs, self.scale = name, key, address, runs, scale
        self.own, self.delegates, self.src, self.end, self.by_voter = own, delegates, src, end, by_voter
        self.w = {a: w for a, w in wallets.items() if any(v == key for _, v in w.V)}
        self.own_stake_elsewhere = False

    def own_votes(self, times):
        """Part of the votes that is stake of the operator's own wallets. They earn the voter reward too, on top of the cut."""
        own = [self.w[a] for a in self.own if a in self.w]
        if not own or self.own_stake_elsewhere:
            return 0
        part = [sum(w.balance(t) for t in times if w.vote(t) == self.key) for w in own]
        if not sum(part):
            return 0
        return sum(part) / (self.scale * sum(w.balance(t) for w in self.w.values() for t in times if w.vote(t) == self.key))

    def measure(self, a0, b0, blocks, start=None, part=False):
        """Share and yearly yield of a normal voter over the payouts in [a0, b0)."""
        rr = [r for r in self.runs if a0 <= r[0] < b0]
        if not rr or not blocks:
            return None
        before = [r[0] for r in self.runs if 0 < a0 - r[0] < 16 * DAY]
        ta, tb = start or (before[-1] if before else a0), rr[-1][0]
        days = (tb - ta) / DAY
        if days < 1.9:
            return None
        paid = collections.Counter()
        for r in rr:
            paid.update(r[1])
        k = max(4, int(days / 3))
        ticks = [ta + (i + 0.5) * (tb - ta) / k for i in range(k)]
        rates, tiny, votes, outside, seen = [], [], 0.0, [], []
        for a, w in self.w.items():
            stake = sum(w.balance(t) for t in ticks if w.vote(t) == self.key) / k
            if stake <= 0:
                continue
            votes += stake
            rate = paid.get(a, 0) / stake * 36500 / days
            if a not in paid or a in self.delegates:
                outside.append((rate, stake))
            # the address of the delegate itself often votes too, and gets no payout: it is not a voter to measure
            fits = a not in self.own and a != self.address and stake >= TINY_STAKE and w.stayed(self.key, ta - DAY if before and not start else ta, tb)
            if fits:
                (rates if stake >= MIN_STAKE else tiny).append((rate, stake))
            seen.append((a, stake, paid.get(a, 0), rate, fits))
        least = MIN_STAKE
        if len(rates) < 2:
            rates, least = rates + tiny, TINY_STAKE
        if len(rates) < (1 if self.own else 2):      # with a known operator wallet, one voter is enough for the yield
            return None
        normal = [x for x in rates if x[1] <= BIG_STAKE]
        most = BIG_STAKE if len(normal) > 1 else float("inf")
        seen = [(a, st, got, rate, fits and least <= st <= most) for a, st, got, rate, fits in seen]
        apy = weighted_median(normal if len(normal) > 1 else rates)
        # voters outside the payout: paid nothing, or a delegate wallet that is paid next to nothing
        unpaid = sum(st for v, st in outside if v < 0.1 * apy)
        year = blocks * BLOCK_REWARD / ((b0 - a0) / DAY) * 365
        total, weeks = sum(paid.values()), []
        if self.own and not self.by_voter:
            share = 100 * (1 - sum(paid[a] for a in self.own) / total) / (1 - self.own_votes(ticks))
        else:                                  # rate of a normal voter times the votes that take part
            share = apy * (votes * self.scale - unpaid) / year
            if apy and not part and days >= 14 and b0 - a0 < 32 * DAY:      # votes can move a lot: middle of the parts
                k = int(days / 7)
                cut = [ta + i * (tb - ta) / k for i in range(k + 1)]
                sub = [self.measure(x, y, blocks * (y - x) / (b0 - a0), part=True) for x, y in zip(cut, cut[1:])]
                sub = [x["share"] for x in sub if x]
                if len(sub) > 1:
                    share, weeks = statistics.median(sub), sub
        proof = {"from": ta, "to": tb, "payouts": rr, "voters": seen, "blocks": blocks, "period": (a0, b0),
                 "total": total, "votes": votes * self.scale, "unpaid_votes": unpaid, "apy": apy, "weeks": weeks,
                 "own_votes": self.own_votes(ticks), "by_voter": bool(not self.own or self.by_voter)}
        return {"_proof": proof, "share": round(min(share, 100), 1), "apy": round(apy, 2) if days >= 4 or part else None, "voters": len(rates),
                "votes": round(votes * self.scale), "payouts": len(rr)}

    def run_levels(self):
        """One value per payout: the share for pools with a known operator wallet, else the rate of a normal voter."""
        if self.own:
            return [(t, 100 * (1 - sum(c[a] for a in self.own) / sum(c.values())) / (1 - self.own_votes([t - DAY / 2]))) for t, c, _ in self.runs]
        out = []
        for (a, _, _), (b, c, _) in zip(self.runs, self.runs[1:]):
            if b - a > 16 * DAY:
                continue
            x = []
            for k, w in self.w.items():
                st = w.balance(b - 3600)
                if MIN_STAKE <= st <= BIG_STAKE and w.stayed(self.key, a - DAY, b):
                    x.append((c.get(k, 0) / st * 36500 / ((b - a) / DAY), st))
            if len(x) > 1:
                out.append((b, weighted_median(x)))
        return out

    def count(self, a, b):
        return self.src.blocks(self.name, self.src.height_at(int(a)), self.src.height_at(int(b)))

    def changes(self, a0):
        lv = self.run_levels()
        cut = [lv[i][0] for i in level_changes(lv, 3 if self.own else 6, not self.own)]
        out = []
        for i, t in enumerate(cut):
            if t < a0:
                continue
            lo = max([t - 45 * DAY, self.runs[0][0]] + cut[:i][-1:])
            hi = min([t + 45 * DAY, self.end] + cut[i + 1:i + 2])
            for (p, _, _), (q, _, _) in zip(self.runs, self.runs[1:]):      # stay within one period of payouts
                if q - p > 9 * DAY:
                    lo, hi = max(lo, q) if q <= t else lo, min(hi, p + 1) if p >= t else hi
            if self.own:
                p0, p1 = (cut[:i] or [0])[-1], (cut[i + 1:] or [self.end + 1])[0]
                x = statistics.median([v for q, v in lv if p0 <= q < t][-30:])
                y = statistics.median([v for q, v in lv if t <= q < p1][:30])
            else:                              # a lower rate can also come from more votes: compare the share
                steps = [b[0] - a[0] for a, b in zip(self.runs, self.runs[1:]) if abs(b[0] - t) < 10 * DAY]
                if max(steps) > 3 * statistics.median(steps):
                    continue                   # payouts came late, the share did not change
                p, q = self.measure(lo, t, self.count(lo, t)), self.measure(t, hi, self.count(t, hi))
                if not p or not q or abs(p["share"] - q["share"]) < 5:
                    continue
                x, y = p["share"], q["share"]
            near = [r for r in self.runs if abs(r[0] - t) <= 7 * DAY]
            old = [r for r in self.runs if t - 30 * DAY <= r[0] < t - 7 * DAY] or [r for r in near if r[0] < t]
            memo0 = old[-1][2] if old else ""
            new = next((r for r in near if says(r[2]) is not None and says(r[2]) != says(memo0)), None)
            first = new or next(r for r in self.runs if r[0] >= t)
            later = [r for r in self.runs if t <= r[0] <= t + 7 * DAY]
            out.append({"t": t, "before": round(x), "after": round(y), "memo_before": memo0,
                        "memo": first[2] if new else later[-1][2], "says": says(new[2]) if new else None,
                        "memo_t": first[0], "tx": self.src.tx_id(self.address, first[0]),
                        "tx_change": self.src.tx_id(self.address, t)})
        done = []
        for c in out:                          # a level of a few days is a transition, not a level
            if done and c["t"] - done[-1]["t"] < 10 * DAY:
                last = done.pop()
                c = {**c, "before": last["before"], "memo_before": last["memo_before"]}
                if last["says"] is not None and c["says"] is None:
                    c.update({k: last[k] for k in ("memo", "says", "memo_t", "tx")})
            done.append(c)
        if self.own:                           # a few odd weeks, and then the old level again: not a change of the share
            for c in list(done):
                old = [v for q, v in lv if c["t"] - 45 * DAY <= q < c["t"] - 16 * DAY]
                if len(old) > 2 and abs(statistics.median(old) - c["after"]) < 4 <= abs(c["before"] - c["after"]):
                    done = [x for x in done if x is not c and not c["t"] - 21 * DAY < x["t"] < c["t"]]
        return [c for c in done if abs(c["before"] - c["after"]) >= 4]

    def points(self, a0, cuts, expected_day):
        """One measured point per month, or per part of a month between two changes."""
        gaps = [(a[0], b[0]) for a, b in zip(self.runs, self.runs[1:]) if b[0] - a[0] > 16 * DAY]
        if self.runs and self.end - self.runs[-1][0] > 16 * DAY:
            gaps.append((self.runs[-1][0], self.end))
        edges = [ts(m) for m in months(month_of(a0), month_of(self.end))] + [self.end]
        edges = sorted({x for x in edges if x >= a0})
        parts, i = [], 0
        for x, y in zip(edges, edges[1:]):
            inner = [x] + [c for c in cuts if x < c < y] + [y]
            parts += [(p, q) for p, q in zip(inner, inner[1:])]
        if self.by_voter:                      # skipped payouts that were paid later: measure as one period
            for g0, g1 in gaps:
                hit = [p for p in parts if p[1] > g0 and p[0] <= min(g1 + 10 * DAY, self.end)]
                if len(hit) > 1:
                    parts = sorted([p for p in parts if p not in hit] + [(hit[0][0], hit[-1][1])])
        joined = self.by_voter and [p for p in parts if p[1] - p[0] > 32 * DAY]
        out = []
        for p, q in parts:
            blocks = self.count(p, q)
            full = blocks / ((q - p) / DAY * expected_day)
            rr = [r[0] for r in self.runs if p <= r[0] < q]
            hold, self.by_voter = self.by_voter, bool(joined) and (p, q) in joined
            res = None
            if full > 0.93:
                res = self.measure(p, q, blocks)
                a, b = p, q
            elif len(rr) > 2:                  # in the top 51 for a part of the month: only the days with payouts
                groups = [[rr[0]]]
                for t in rr[1:]:
                    if t - groups[-1][-1] > 9 * DAY:
                        groups.append([])
                    groups[-1].append(t)
                g = max(groups, key=len)
                if len(g) > 2:
                    a, b = g[0], g[-1]
                    save, self.runs = self.runs, [r for r in self.runs if a < r[0] <= b]
                    made = self.count(a, b)
                    if made > 0.8 * (b - a) / DAY * expected_day:
                        res = self.measure(a, b + 1, made, start=a)
                    self.runs = save
            self.by_voter = hold
            if res:
                if q - p > 32 * DAY:
                    res["skipped"] = True
                out.append({"a": int(a), "b": int(b), **res})
        # a few days in the top 51 say little: use them only if there is nothing better
        return [x for x in out if x["b"] - x["a"] >= 7 * DAY or x["a"] in cuts or x["b"] in cuts or self.own] or out


def doubtful(points, changes, allowed=0.15):
    """Changes of the share that voters did not notice in their yield.

    If the operator moves its cut to a new wallet, and that wallet is not in the list, the share seems to
    change while the APY stays the same. Then the list needs the other wallet."""
    out = []
    for c in changes:
        x = [p["apy"] for p in points if p["b"] <= c["t"] + DAY and p["apy"]]
        y = [p["apy"] for p in points if p["a"] >= c["t"] - DAY and p["apy"]]
        if x and y and abs(y[0] / x[-1] - c["after"] / max(c["before"], 1)) > allowed:
            out.append(c)
    return out


def compute(a0, seats, own_cfg, src, end):
    """Measure `seats` from unix time a0. Returns {name: {forged, points, changes}}."""
    dels = src.delegates()
    ms = months(month_of(a0), month_of(end))
    spans = [(m, ts(m), min(ts(m, True), end)) for m in ms if end - ts(m) > DAY]
    heights = {t: src.height_at(t) for _, a, b in spans for t in (a, b)}
    jobs = [(u, m, a, b) for u in seats for m, a, b in spans]
    forged = collections.defaultdict(dict)
    for (u, m, a, b), c in zip(jobs, pmap(lambda j: src.blocks(j[0], heights[j[2]], heights[j[3]]), jobs, WORKERS)):
        forged[u][m] = round(100 * c / ((heights[b] - heights[a]) / SEATS))
    runs = dict(zip(seats, pmap(lambda u: payout_runs(src.ledger(dels[u]["address"])), seats, WORKERS)))
    skip = set(own_cfg.get("not_public", []))
    paying = [u for u in seats if runs[u] and u not in skip]
    current = dict(zip(paying, pmap(src.voters, paying, 6)))

    keys = {dels[u]["publicKey"] for u in paying}
    addresses = {d["address"] for d in dels.values()}
    read = {a for v in current.values() for a, b in v.items() if b >= READ_STAKE or len(v) < FEW_VOTERS}
    read |= {a for a, v in src.vote_txs() if any(x[1:] in keys for x in v)}
    for u in paying:                          # receivers of 97% of each month's payouts
        per = collections.defaultdict(collections.Counter)
        for t, c, _ in runs[u]:
            per[month_of(t)].update(c)
        for c in per.values():
            left = 0.97 * sum(c.values())
            for a, v in c.most_common():
                if left < 0:
                    break
                read.add(a)
                left -= v
    read = sorted(read)
    log(f"history of {len(read)} voters")
    wallets = {a: Wallet(w) for a, w in zip(read, pmap(src.wallet, read, WORKERS))}

    out = {u: {"forged": forged[u], "points": [], "changes": []} for u in seats}
    for u in paying:
        key = dels[u]["publicKey"]
        now = float("inf")                     # compare balances of today with balances of today, also for an earlier `end`
        seen = sum(w.balance(now) for w in wallets.values() if w.vote(now) == key)
        scale = sum(current[u].values()) / seen if seen else 1
        p = Pool(u, key, dels[u]["address"], runs[u], wallets, scale, set(own_cfg["pools"].get(u, [])),
                 addresses, src, end, u in own_cfg.get("by_voter_after_gap", []))
        p.own_stake_elsewhere = u in own_cfg.get("own_stake_elsewhere", [])
        out[u]["last_payout"] = int(p.runs[-1][0])
        out[u]["changes"] = p.changes(a0)
        out[u]["points"] = p.points(a0, [c["t"] for c in out[u]["changes"]], DAY / BLOCK_TIME / SEATS)
        last = [r[0] for r in p.runs if end - 14 * DAY <= r[0] < end]      # yield since the first payout of the last 14 days
        now = p.measure(last[0] + 1, end, 1, start=last[0]) if len(last) > 1 else None      # it does not need the block count
        out[u]["recent"] = {"apy": now["apy"], "payouts": now["payouts"]} if now else None
        if not p.own:                          # the measured parts next to the change are the better values
            for c in out[u]["changes"]:
                x = [q["share"] for q in out[u]["points"] if q["b"] <= c["t"] + DAY]
                y = [q["share"] for q in out[u]["points"] if q["a"] >= c["t"] - DAY]
                if x and y:
                    c["before"], c["after"] = round(x[-1]), round(y[0])
        for c in doubtful(out[u]["points"], out[u]["changes"]) if p.own else []:
            log(f"CHECK {u}: the share goes from {c['before']}% to {c['after']}% on {dt.date.fromtimestamp(c['t'])}, but the APY does not. Is a wallet missing in operators.json?")
        log(u, len(out[u]["points"]), "points", [(dt.date.fromtimestamp(c["t"]).isoformat(), c["before"], c["after"]) for c in out[u]["changes"]])
    return out
