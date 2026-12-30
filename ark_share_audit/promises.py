"""What delegates promise: the shares and texts that they publish on dpos.info, and how we use them."""
import calendar
import datetime as dt
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from .chain import DAY, USER_AGENT, log

DPOS = "https://dpos.info/rewards/1000.data"   # data behind the reward calculator
DPOS_TEXT = "https://dpos.info/api/proposals/"
MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}


def _read(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=40) as r:
        return r.read().decode("utf-8")


def decode(text):
    """The calculator sends one flat list in which objects point to each other by index. Turn it into normal objects."""
    arr, memo = json.loads(text.split("\n")[0]), {}

    def v(i):
        if i < 0:
            return None
        if i in memo:
            return memo[i]
        x = arr[i]
        if isinstance(x, dict):
            o = memo[i] = {}
            for k, vi in x.items():
                o[arr[int(k[1:])]] = v(vi)
            return o
        if isinstance(x, list):
            if x and isinstance(x[0], str) and len(x[0]) == 1 and x[0].isupper():
                return x
            out = memo[i] = []
            out.extend(v(j) for j in x)
            return out
        return x
    return v(0)


def fetch(tries=4):
    """{"shares": {name: percent}, "texts": [names with a text]}, or None if dpos.info gives no answer."""
    for i in range(tries):
        try:
            res = decode(_read(DPOS))["routes/rewards.$value"]["data"]["results"]
            shares = {d["name"]: d["payout"]["percentage"] for d in res.get("included", []) if (d.get("payout") or {}).get("percentage") is not None}
            if len(shares) < 5:
                raise ValueError("too few proposals")
            return {"shares": shares, "texts": [d["name"] for k in ("included", "excluded") for d in res.get(k, []) if d.get("hasProposal")]}
        except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
            log("dpos.info:", type(e).__name__, e)
            if i + 1 < tries:
                time.sleep(2 + 3 * i)
    return None


def fetch_text(name):
    """The text that a delegate wrote on dpos.info. "" if there is none."""
    try:
        return json.loads(_read(DPOS_TEXT + urllib.parse.quote(name, safe="")))["proposal"] or ""
    except urllib.error.HTTPError as e:
        if e.code != 404:
            log("dpos.info text of", name, "HTTP", e.code)
    except (OSError, ValueError, KeyError) as e:
        log("dpos.info text of", name, type(e).__name__)
    return ""


def over_time(log_, changes):
    """The promise over time: [(time, share)]. `log_` is [(first seen, share)], oldest first.

    dpos.info keeps no archive. When a cut ended at the promised share, we assume that the promise moved
    with it. So a delegate that pays today what it promises today is not blamed for an older cut."""
    if not log_:
        return []
    seen, first = log_[0][0], log_[0][1]
    if changes and changes[0]["after"] > changes[0]["before"] and changes[0]["t"] <= seen and abs(changes[0]["after"] - first) <= 3:
        return [[0, round(changes[0]["before"] / 5) * 5], [changes[0]["t"], first]] + [list(x) for x in log_[1:]]
    cuts = [c for c in changes if c["after"] < c["before"]]
    k = max((i for i, c in enumerate(cuts) if c["t"] <= seen and abs(c["after"] - first) <= 3), default=None)
    if k is None:
        out = [[0, first]]
    else:
        out = [[0, round(cuts[0]["before"] / 5) * 5]] + [[c["t"], round(c["after"] / 5) * 5] for c in cuts[:k]] + [[cuts[k]["t"], first]]
    return out + [list(x) for x in log_[1:]]


def at(promise, t):
    v = promise[0][1] if promise else None
    for a, s in promise:
        if a <= t:
            v = s
    return v


def _unix(y, m):
    return int(dt.datetime(y, m, 1, tzinfo=dt.timezone.utc).timestamp())


def dated_shares(text):
    """[(share, from, to)] for lines such as "85% - From May 8, 2024" or "75% from 2026"."""
    out = []
    for ln in text.split("\n"):
        shares = {int(x) for x in re.findall(r"(?<![\d.])(\d{1,3})\s*\\?%", ln) if int(x) <= 100}
        years = re.findall(r"\b(20[1-4]\d)\b", ln)
        if len(shares) != 1 or not years:
            continue
        iso = re.search(r"\b20[1-4]\d-(\d\d)-\d\d\b", ln)
        mon = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", ln, re.I)
        m, y = int(iso.group(1)) if iso else MONTHS[mon.group(1).lower()] if mon else 0, int(years[0])
        if 1 <= m <= 12:
            out.append((shares.pop(), _unix(y, m), _unix(y, m) + 31 * DAY))
        else:
            out.append((shares.pop(), _unix(y, 1), _unix(y + 1, 1)))
    return out


def announcement(change, promise, text=""):
    """Where the delegate made this change public: "payout memo", "dpos.info", "text on dpos.info" or None."""
    if change["says"] is not None:
        return "payout memo"
    p = at(promise, change["t"] + 21 * DAY)
    if p is not None and (change["after"] >= p - 3 if change["after"] < change["before"] else abs(change["after"] - p) <= 3):
        return "dpos.info"
    if any(abs(s - change["after"]) <= 2 and a - 45 * DAY <= change["t"] <= b + 45 * DAY for s, a, b in dated_shares(text)):
        return "text on dpos.info"
    return None
