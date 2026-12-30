"""Command line. Run `python3 -m ark_share_audit --help`."""
import argparse
import calendar
import csv
import datetime as dt
import json
import os
import re
import time
import urllib.request

from . import __version__, measure, promises
from .chain import BLOCK_REWARD, DAY, PUBLIC_API, SEATS, USER_AGENT, Chain, connect, last_block, log

CONFIG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config")
FULL_START = "2024-07"
PROMISES = os.path.join(CONFIG, "promises.json")
REPORT = "https://arkecosystem.fnoufnou.com"


def day(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%d")


def clock(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%d %H:%M")


def pct(v):
    return "" if v is None else f"{v:.1f}%"


def table(head, rows):
    rows = [[str(x) for x in r] for r in [head] + rows]
    w = [max(len(r[i]) for r in rows) for i in range(len(head))]
    return "\n".join("  ".join(c.ljust(k) for c, k in zip(r, w)).rstrip() for r in rows)


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, obj):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, sort_keys=True, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def month(s):
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", s):
        raise argparse.ArgumentTypeError("use YYYY-MM")
    return s


def moment(s):
    """YYYY-MM-DD (that day, 00:00 UTC) or a unix time."""
    try:
        return int(s) if s.isdigit() else calendar.timegm(time.strptime(s, "%Y-%m-%d"))
    except ValueError:
        raise argparse.ArgumentTypeError("use YYYY-MM-DD or a unix time") from None


def end_of(a):
    """The moment up to which we measure. Runs that share a cache also share this moment."""
    if a.until:
        return a.until
    path = os.path.join(a.cache, "until.json")
    if os.path.exists(path) and time.time() - load(path)["until"] < DAY:
        return load(path)["until"]
    now = int(time.time())
    save(path, {"until": now})
    return now


def setup(a):
    client, counts = connect(a.api, a.per_minute, a.cache, 0 if a.fresh else DAY)
    end = end_of(a)
    since = getattr(a, "since", None) or measure.month_of(measure.ts(measure.month_of(end)) - 5 * DAY)
    start = measure.ts(since)
    if end - start < 2 * DAY:
        raise SystemExit("the period is too short: choose an earlier --since")
    return client, Chain(client, start - 50 * DAY, counts), start, end


def read_promises():
    known = promises.Promises(load(PROMISES), promises.fetch())
    if not known.live:
        log("promises come from", known.source)
    return known


def promised(name, known, changes, end):
    history = known.history(name)
    if not history:
        share = load(os.path.join(CONFIG, "stated.json"))["shares"].get(name)
        history = [[end, share]] if share else []
    return promises.over_time(history, changes)


def public_part(result):
    """The result without the proof, ready to save."""
    return {u: {**s, "points": [{k: v for k, v in p.items() if k != "_proof"} for p in s["points"]]} for u, s in result.items()}


def show_changes(result, promise, dated):
    rows = [[day(c["t"]), f'{c["before"]}%', f'{c["after"]}%', promises.announcement(c, promise, dated) or "no announcement found", c["memo"], c["tx_change"]] for c in result["changes"]]
    return table(["date", "before", "after", "announced in", "payout memo", "first payout at the new share"], rows) if rows else "none"


def reward_line(q):
    """Did the delegate pay out its whole block reward? If not, the part that stays behind is not in the share."""
    a0, b0 = q["period"]
    made = q["blocks"] * BLOCK_REWARD * (q["to"] - q["from"]) / (b0 - a0)
    return f'The block reward in the same time was about {made:,.0f} ARK, so {100 * q["total"] / made:.0f}% was paid out.'


def calculation(p, own):
    """The sum behind one share, in words and numbers."""
    q, n = p["_proof"], lambda v: f"{v:,.2f}"
    out = [f'Period {clock(q["from"])} to {clock(q["to"])} UTC, {len(q["payouts"])} payouts.', f'Paid in total: {n(q["total"])} ARK. {reward_line(q)}']
    if not q["by_voter"]:
        cut = {a: sum(r[1][a] for r in q["payouts"]) for a in sorted(own)}
        out += [f'To the operator, wallet {a}: {n(v)} ARK.' for a, v in cut.items()]
        rest = 1 - sum(cut.values()) / q["total"]
        out.append(f'Part that did not go to the operator: 1 - {n(sum(cut.values()))} / {n(q["total"])} = {100 * rest:.2f}%.')
        if q["own_votes"]:
            out.append(f'These wallets also hold {100 * q["own_votes"]:.2f}% of the votes and earn the voter reward on them: {100 * rest:.2f}% / (1 - {q["own_votes"]:.4f}) = {100 * rest / (1 - q["own_votes"]):.2f}%.')
    else:
        a0, b0 = q["period"]
        year = q["blocks"] * BLOCK_REWARD / ((b0 - a0) / DAY) * 365
        out += [f'A normal voter received {q["apy"]:.2f}% a year (middle of {p["voters"]} voters, weighted by stake).',
                f'Votes that take part: {n(q["votes"])} - {n(q["unpaid_votes"])} that receive nothing = {n(q["votes"] - q["unpaid_votes"])} ARK.',
                f'Block reward: {q["blocks"]} blocks of {BLOCK_REWARD} ARK in {(b0 - a0) / DAY:.1f} days = {n(year)} ARK a year.',
                f'Share: {q["apy"]:.2f}% x {n(q["votes"] - q["unpaid_votes"])} / {n(year)} = {q["apy"] * (q["votes"] - q["unpaid_votes"]) / year:.1f}%.']
        if len(q["weeks"]) > 1:
            out.append("Votes can move during a month, so we also measure each week and use the middle value: " + ", ".join(pct(x) for x in q["weeks"]) + ".")
    return out + [f'Result: {pct(p["share"])}.']


def write_proof(folder, name, result, own):
    """payouts.csv, voters.csv and calculation.txt per period: enough to repeat the sum in a spreadsheet."""
    for p in result["points"]:
        q = p["_proof"]
        d = os.path.join(folder, name, f'{day(p["a"])}_{day(p["b"])}')
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "payouts.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["time_utc", "receiver", "ark", "operator_wallet", "memo"])
            for t, pay, memo in q["payouts"]:
                w.writerows([clock(t), a, f"{v:.8f}", "yes" if a in own else "", memo] for a, v in sorted(pay.items(), key=lambda x: -x[1]))
        with open(os.path.join(d, "voters.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["wallet", "average_stake_ark", "received_ark", "yearly_rate_percent", "used_for_apy", "operator_wallet"])
            w.writerows([a, f"{st:.2f}", f"{got:.8f}", f"{rate:.3f}", "yes" if use and st <= measure.BIG_STAKE else "", "yes" if a in own else ""]
                        for a, st, got, rate, use in sorted(q["voters"], key=lambda x: -x[1]))
        with open(os.path.join(d, "calculation.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(calculation(p, own)) + "\n")


def cmd_check(a):
    _, chain, start, end = setup(a)
    cfg = load(a.operators)
    if a.name not in chain.delegates():
        raise SystemExit(f"there is no delegate with the name {a.name}")
    res = measure.compute(start, [a.name], cfg, chain, end)[a.name]
    known = read_promises()
    promise = promised(a.name, known, res["changes"], end)
    dated = known.dated(a.name)
    own = set(cfg["pools"].get(a.name, []))
    print(f"{a.name}, measured up to {clock(end)} UTC\n")
    if not res["points"]:
        print("No share to measure in this period: no payouts to three or more wallets, or not enough blocks.")
        return 0
    print(table(["from", "to", "paid share", "promised", "APY", "voters measured", "payouts"],
                [[day(p["a"]), day(p["b"]), pct(p["share"]), pct(promises.at(promise, (p["a"] + p["b"]) / 2)), pct(p["apy"]), p["voters"], p["payouts"]] for p in res["points"]]))
    print("\nChanges of the share:\n" + show_changes(res, promise, dated))
    print(f"\nPromises: {known.source}.")
    print("\nHow we got the last value:\n" + "\n".join(calculation(res["points"][-1], own)))
    if a.proof:
        write_proof(a.proof, a.name, res, own)
        print(f"\nEvery payout and voter behind these values: {os.path.join(a.proof, a.name)}")
    return 0


def cmd_report(a):
    client, chain, start, end = setup(a)
    cfg, known = load(a.operators), read_promises()
    dels = chain.delegates()
    ranked = sorted((d for d in dels.values() if d.get("rank")), key=lambda d: d["rank"])
    top = [d["username"] for d in ranked[:SEATS]]
    closed = [u for u in top if u not in known.shares and u not in cfg["pools"]]      # no proposal: listed, not measured, unless we know the operator wallet
    more = [d["username"] for d in ranked[SEATS:] if last_block(d) > end - 365 * DAY]
    log(f"{len(top) - len(closed)} delegates to measure in the top {SEATS}, {len(more)} active ones below")
    res = measure.compute(start, top + more, {**cfg, "not_public": closed}, chain, end)
    os.makedirs(a.out, exist_ok=True)
    save(os.path.join(a.out, "series.json"), {"end": end, "seats": public_part(res)})
    rows, cuts = [], []
    for u in top + [u for u in more if res[u]["points"]]:
        r, d = res[u], dels[u]
        last = r["points"][-1] if r["points"] else None
        now = last if last and u in top and last["b"] > end - 45 * DAY else None
        promise = promised(u, known, r["changes"], end)
        dated = known.dated(u) if r["changes"] else []
        rows.append([d["rank"], u, pct(now["share"]) if now else "not measured" if u in closed else "", f'{promise[-1][1]}%' if promise else "no proposal",
                     pct(now["apy"]) if now else "", f'{int(d["votes"]) / 1e8:,.0f}'])
        cuts += [[day(c["t"]), u, f'{c["before"]}%', f'{c["after"]}%', promises.announcement(c, promise, dated) or "no announcement found", c["memo"].replace("|", "/")] for c in r["changes"]]
        if a.proof and res[u]["points"]:
            write_proof(a.proof, u, res[u], set(cfg["pools"].get(u, [])))
    md = lambda head, body: "\n".join("| " + " | ".join(map(str, r)) + " |" for r in [head, ["---"] * len(head)] + body)
    text = (f"# What ARK delegates pay their voters\n\nMeasured from {day(start)} up to {clock(end)} UTC. Promises: {known.source}.\n\n"
            + md(["Seat", "Delegate", "Paid share now", "Promised", "APY now", "Votes (ARK)"], rows)
            + "\n\n## Changes of the share\n\n" + md(["Date", "Delegate", "Before", "After", "Announced in", "Payout memo"], sorted(cuts, reverse=True)) + "\n")
    with open(os.path.join(a.out, "report.md"), "w", encoding="utf-8") as f:
        f.write(text)
    print(text)
    print(f"Saved in {a.out}: series.json and report.md")
    return 0


def cmd_promises(a):
    """Renew our copy of what dpos.info shows. Without an answer the copy stays as it is."""
    copy, live = load(PROMISES), promises.fetch()
    if not live:
        raise SystemExit("dpos.info gives no answer. The copy stays as it is")
    now = {u for u, h in copy["history"].items() if h[-1][1] is not None}
    gone = now - set(live["shares"])
    if len(gone) > len(now) / 4:               # more likely a fault or a change of the site than a change of mind
        raise SystemExit(f"{len(gone)} of {len(now)} proposals are gone at once ({', '.join(sorted(gone))}). The copy stays as it is")
    new = promises.renew(copy, live, {u: promises.fetch_text(u) for u in sorted(live["texts"])}, day(time.time()))
    save(PROMISES, new)
    changed = [f"{u}: {h[-2][1] if len(h) > 1 else None} -> {h[-1][1]}" for u, h in new["history"].items() if h != copy["history"].get(u)]
    print(f"{len(live['shares'])} promises read. " + ("Changed: " + ", ".join(changed) if changed else "No changes"))
    return 0


def points_of(doc):
    """{(delegate, end of the period): point} from our own series.json or from the data.json of the report."""
    items = [(u, s["points"]) for u, s in doc["seats"].items()] if "seats" in doc else [(d["name"], d["points"]) for d in doc["delegates"]]
    return {(u, p["b"]): p for u, pts in items for p in pts}


def cmd_compare(a):
    def read(x):
        if x.startswith("https://"):
            with urllib.request.urlopen(urllib.request.Request(x, headers={"User-Agent": USER_AGENT}), timeout=40) as r:
                return json.load(r)
        return load(x)
    try:
        one, two = points_of(read(a.mine)), points_of(read(a.other))
    except (OSError, ValueError) as e:
        raise SystemExit(f"cannot read the results: {e}. Run `report` first, or name both files") from None
    both = sorted(set(one) & set(two))
    if not both:
        raise SystemExit("no period is in both files: use the same --since")
    # the first period of a file can start later than in the other file, so compare only equal periods
    both = [k for k in both if abs(one[k]["a"] - two[k]["a"]) < DAY]
    off = [k for k in both if abs(one[k]["share"] - two[k]["share"]) > a.tolerance or abs((one[k]["apy"] or 0) - (two[k]["apy"] or 0)) > a.tolerance]
    if off:
        print(table(["delegate", "from", "to", "share mine", "share other", "APY mine", "APY other"],
                    [[u, day(one[u, b]["a"]), day(b), pct(one[u, b]["share"]), pct(two[u, b]["share"]), pct(one[u, b]["apy"]), pct(two[u, b]["apy"])] for u, b in off]) + "\n")
    print(f"{len(both)} periods compared, {len(off)} differ by more than {a.tolerance} points. Only in mine: {len(set(one) - set(two))}. Only in the other: {len(set(two) - set(one))}.")
    return 1 if off else 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ark_share_audit", description="Measure on chain what ARK delegates pay their voters.")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    net = argparse.ArgumentParser(add_help=False)
    net.add_argument("--api", default=os.environ.get("ARK_API", PUBLIC_API), help="ARK Core v3 API, for example that of your own node; or set ARK_API (default: %(default)s)")
    net.add_argument("--per-minute", type=int, default=int(os.environ.get("ARK_API_PER_MINUTE", 170)), help="requests a minute; the public API allows 200; or set ARK_API_PER_MINUTE (default: %(default)s)")
    net.add_argument("--cache", default=os.path.expanduser("~/.cache/ark-share-audit"), help="folder for answers of the API, kept for one day (default: %(default)s)")
    net.add_argument("--fresh", action="store_true", help="read everything again")
    net.add_argument("--until", type=moment, help="measure up to this day (YYYY-MM-DD, 00:00 UTC) or unix time (default: now)")
    span = argparse.ArgumentParser(add_help=False)
    span.add_argument("--since", type=month, help="first month, YYYY-MM (default: last month)")
    span.add_argument("--operators", default=os.path.join(CONFIG, "operators.json"), help="your own list of operator wallets")
    span.add_argument("--proof", nargs="?", const="proof", metavar="FOLDER", help="write every payout and voter behind the values to this folder (default: proof)")
    p = sub.add_parser("check", parents=[net, span], help="one delegate, with the calculation")
    p.add_argument("name", help="name of the delegate")
    p.set_defaults(run=cmd_check)
    p = sub.add_parser("report", parents=[net, span], help=f"all delegates (use --since {FULL_START} for the full history)")
    p.add_argument("--out", default="results", metavar="FOLDER", help="folder for series.json and report.md (default: %(default)s)")
    p.set_defaults(run=cmd_report)
    p = sub.add_parser("compare", help="compare your results with the ARK Validator Report")
    p.add_argument("mine", nargs="?", default=os.path.join("results", "series.json"), help="your file (default: %(default)s)")
    p.add_argument("other", nargs="?", default=f"{REPORT}/{time.strftime('%Y-%m', time.gmtime())}/data.json", help="file or https address (default: %(default)s)")
    p.add_argument("--tolerance", type=float, default=1.0, help="difference in points that is still equal (default: %(default)s)")
    p.set_defaults(run=cmd_compare)
    p = sub.add_parser("promises", help="renew our copy of the promises on dpos.info (this runs every week on GitHub)")
    p.set_defaults(run=cmd_promises)
    a = ap.parse_args(argv)
    if hasattr(a, "cache"):
        os.makedirs(a.cache, exist_ok=True)
        if a.fresh and os.path.exists(os.path.join(a.cache, "until.json")):
            os.remove(os.path.join(a.cache, "until.json"))
    try:
        return a.run(a)
    except (RuntimeError, LookupError) as e:
        raise SystemExit(f"error: {e}") from None
    except KeyboardInterrupt:
        raise SystemExit("stopped. Start the same command again to go on") from None
