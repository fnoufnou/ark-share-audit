"""Read the public ARK API (Core v3). Python standard library only.

Everything this tool knows about the chain comes in through this file. `Chain` has one method per
question that the measurement asks, so the tests can replace it with an invented chain.
"""
import hashlib
import http.client
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

PUBLIC_API = "https://api.ark.io/api"
ARK_EPOCH = 1490101200          # 2017-03-21 13:00 UTC. The API filters on seconds since this moment.
BLOCK_TIME = 8                  # seconds
BLOCK_REWARD = 2                # ARK
SEATS = 51
USER_AGENT = "ark-share-audit/0.1"      # the API refuses the default name of Python
DAY = 86400


def log(*a):
    print("[ark-share-audit]", *a, file=sys.stderr, flush=True)


def ark(v):
    return int(v) / 1e8


def payments(tx):
    """[(receiver, ARK)] of a transfer or a multipayment."""
    if tx.get("typeGroup") != 1:
        return []
    if tx["type"] == 0:
        return [(tx["recipient"], ark(tx["amount"]))]
    if tx["type"] == 6:
        return [(p["recipientId"], ark(p["amount"])) for p in tx["asset"]["payments"]]
    return []


def last_block(d):
    return ((d.get("blocks") or {}).get("last") or {}).get("timestamp", {}).get("unix", 0)


def pmap(fn, items, workers=16):
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(fn, items))


class Client:
    """GET JSON documents within the rate limit. Answers are kept on disk, so a run that stops can go on."""

    def __init__(self, api=PUBLIC_API, per_minute=170, cache=None, max_age=DAY, backup=None):
        self.backup = backup                   # another Client that answers when this API fails
        self.api, self.gap, self.cache, self.max_age = api.rstrip("/"), 60 / per_minute, cache, max_age
        self.lock, self.next, self.requests = threading.Lock(), 0.0, 0
        if cache:
            os.makedirs(cache, exist_ok=True)

    def _wait(self):
        with self.lock:
            t = max(time.monotonic(), self.next)
            self.next = t + self.gap
            self.requests += 1
            if self.requests % 500 == 0:
                log(self.requests, "requests")
        time.sleep(max(0, t - time.monotonic()))

    def get(self, url, tries=6):
        path = os.path.join(self.cache, hashlib.sha256(url.encode()).hexdigest()[:32] + ".json") if self.cache else None
        if path and os.path.exists(path) and time.time() - os.path.getmtime(path) < self.max_age:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        for i in range(tries):
            self._wait()
            pause = 2 + 3 * i
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
                with urllib.request.urlopen(req, timeout=40) as r:
                    body = r.read().decode("utf-8")
                data = json.loads(body)
                if path:
                    tmp = f"{path}.{threading.get_ident()}.tmp"
                    with open(tmp, "w", encoding="utf-8") as f:
                        f.write(body)
                    os.replace(tmp, path)
                return data
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    raise LookupError(f"not found: {url}") from None
                why = f"HTTP {e.code}"
                if e.code == 429:              # over the limit: hold back every thread
                    pause = 0
                    with self.lock:
                        self.next = max(self.next, time.monotonic() + 61)
            except (OSError, ValueError, http.client.HTTPException) as e:
                why = f"{type(e).__name__}: {e}"
            log("retry", url, why)
            if self.backup and i > 0 and url.startswith(self.api):
                return self.backup.get(self.backup.api + url[len(self.api):])
            if i + 1 < tries:
                time.sleep(pause)
        raise RuntimeError(f"no answer from {url}")

    def pages(self, path, max_pages=10_000):
        out = []
        for p in range(1, max_pages + 1):
            d = self.get(f"{self.api}{path}{'&' if '?' in path else '?'}limit=100&page={p}")["data"]
            out += d
            if len(d) < 100:                   # the total in the answer can be an estimate, so do not use it
                break
        return out


def connect(api, per_minute, cache=None, max_age=DAY, allowed=30):
    """(client, client for block counts). Your own node is used only if it answers and is in sync."""
    public = Client(PUBLIC_API, min(per_minute, 170) if api == PUBLIC_API else 170, cache, max_age)
    if api.rstrip("/") == PUBLIC_API:
        return public, public
    try:                                       # without cache: this must be the height of this moment
        mine, tip = (Client(x, 170).get(f"{x}/blockchain", tries=2)["data"]["block"]["height"] for x in (api.rstrip("/"), PUBLIC_API))
    except (RuntimeError, LookupError, KeyError, TypeError) as e:
        log(f"{api} is not used, no height: {e}. Reading from {PUBLIC_API}")
        return public, public
    if tip - mine > allowed:
        log(f"{api} is not used, it is {tip - mine} blocks behind. Reading from {PUBLIC_API}")
        return public, public
    log(f"reading from {api}, height {mine}")
    return Client(api, per_minute, cache, max_age, backup=public), public


class Chain:
    """The questions that the measurement asks, for the time since `since` (unix time)."""

    def __init__(self, client, since, count_client=None):
        self.c, self.since, self.f = client, since, since - ARK_EPOCH
        self.counts = count_client or client   # a node can estimate totals, so block counts can come from another API

    def delegates(self):
        return {d["username"]: d for d in self.c.pages("/delegates")}

    def ledger(self, address):
        """Everything this address sent: [(time, [(receiver, ARK)], memo)]."""
        r = self.c.pages(f"/wallets/{address}/transactions/sent?timestamp.from={self.f}&orderBy=timestamp:asc")
        return [(t["timestamp"]["unix"], payments(t), t.get("vendorField") or "") for t in r]

    def tx_id(self, address, t):
        """Id of the first payout transaction at or just after unix time t."""
        f = t - ARK_EPOCH
        r = self.c.get(f"{self.c.api}/wallets/{address}/transactions/sent?limit=100&timestamp.from={f}&timestamp.to={f + 1800}&orderBy=timestamp:asc")["data"]
        return next((x["id"] for x in r if x["type"] == 6), r[0]["id"] if r else None)

    def voters(self, name):
        return {w["address"]: ark(w["balance"]) for w in self.c.pages(f"/delegates/{name}/voters")}

    def vote_txs(self):
        r = self.c.pages(f"/transactions?type=3&typeGroup=1&timestamp.from={self.f}&orderBy=timestamp:asc")
        return [(t["sender"], t["asset"]["votes"]) for t in r]

    def wallet(self, a):
        """Balance and vote of today, and every transaction since `since`, newest first: (time, change in ARK, vote)."""
        w = self.c.get(f"{self.c.api}/wallets/{a}")["data"]
        tx = []
        for t in self.c.pages(f"/wallets/{a}/transactions?timestamp.from={self.f}&orderBy=timestamp:desc"):
            pay = payments(t)
            d = sum(v for x, v in pay if x == a)
            if t["sender"] == a:
                d -= ark(t["fee"]) + sum(v for _, v in pay)
            v = t["asset"]["votes"] if t["type"] == 3 and t.get("typeGroup") == 1 and t["sender"] == a else None
            tx.append((t["timestamp"]["unix"], d, v))
        return {"bal": ark(w["balance"]), "vote": w.get("attributes", {}).get("vote"), "tx": tx}

    def blocks(self, name, h0, h1):
        """Number of blocks that this delegate made from height h0 up to h1."""
        return self.counts.get(f"{self.counts.api}/delegates/{name}/blocks?limit=1&height.from={h0}&height.to={h1 - 1}")["meta"]["totalCount"]

    def height_at(self, t):
        if not hasattr(self, "tip"):
            b = self.c.get(f"{self.c.api}/blockchain")["data"]["block"]["height"]
            self.tip = (b, self._time(b))
        h, th = self.tip
        if t >= th:
            return h
        h -= (th - t) // BLOCK_TIME
        for _ in range(15):
            d = self._time(h) - t
            if abs(d) < 2 * BLOCK_TIME:
                break
            h -= int(d / BLOCK_TIME) or (1 if d > 0 else -1)
        return h

    def _time(self, h):
        return self.c.get(f"{self.c.api}/blocks/{h}")["data"]["timestamp"]["unix"]
