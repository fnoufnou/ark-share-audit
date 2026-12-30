# ark-share-audit

Check for yourself what ARK delegates pay their voters.

Every delegate on ARK can promise a share of its block reward. The chain shows what it really pays. This tool reads the public ARK API, measures the share, and shows the full calculation. It uses the same method as the ARK Validator Report, so you can repeat the figures in that report, or prove them wrong.

You need Python 3.10 or later. There is nothing to install.

```
git clone https://github.com/fnoufnou/ark-share-audit
cd ark-share-audit
python3 -m ark_share_audit check hash
```

## Check one delegate

```
python3 -m ark_share_audit check hash --proof proof
```

This takes about two minutes. You get the paid share and the APY per month, every change of the share, and the calculation behind the last value:

```
from        to          paid share  promised  APY    voters measured  payouts
2026-11-01  2026-12-01  75.2%       75.0%     11.7%  74               35
2026-12-01  2026-12-29  75.2%       75.0%     11.7%  72               33

How we got the last value:
Period 2026-11-30 06:04 to 2026-12-29 22:22 UTC, 33 payouts.
Paid in total: 12,560.89 ARK. The block reward in the same time was about 12,561 ARK, so 100% was paid out.
To the operator, wallet AFvCP142yhpr2CP8LUBMWuidnjgnsMV8FJ: 3,221.53 ARK.
Part that did not go to the operator: 1 - 3,221.53 / 12,560.89 = 74.35%.
These wallets also hold 1.07% of the votes and earn the voter reward on them: 74.35% / (1 - 0.0107) = 75.16%.
Result: 75.2%.
```

With `--proof` you also get a folder per period:

- `payouts.csv` has every payment, with its time and memo.
- `voters.csv` has every voter, with its average stake, what it received and its yearly rate.
- `calculation.txt` has the sum in words.

You can repeat the sum in a spreadsheet, and look up each payment in an ARK explorer.

Add `--since 2024-07` to go further back.

## Check all delegates

```
python3 -m ark_share_audit report --since 2024-07 --out out
```

This reads the full history and takes about half an hour, because the public API allows 200 requests a minute. Without `--since` it measures last month and this month. The results are in `out/report.md` and `out/series.json`. If the run stops, start the same command again: it goes on where it was.

## Compare your result with ours

```
python3 -m ark_share_audit compare out/series.json data.json
```

`data.json` is the data file of the report. Measure up to the same moment as the report: use the number behind `measured` in that file, for example `--until 1798578805`. The tool lists every period that differs by more than one point.

## Do you see something wrong?

Please open an issue. One file holds our own judgement, so look there first: `config/operators.json`. It lists the wallets that we count as the operator's own cut. If a wallet should not be there, or if one is missing, the share is wrong. To test your own version, copy the file, change it and add `--operators my-list.json`.

[METHOD.md](METHOD.md) explains each step, and what the tool cannot see.

## Use your own node

The API is a setting. Put the address of your own relay in the environment, or add `--api` and `--per-minute` to a command:

```
export ARK_API=http://127.0.0.1:4003/api
export ARK_API_PER_MINUTE=900
```

The tool uses your node only if it answers and is in sync. If one request fails twice, the public API answers it. Block counts always come from the public API, because a node can estimate totals.

## Keep a report up to date

```
python3 -m ark_share_audit report --update --out out
```

The first run reads the full history. Later runs keep the older values in `out/series.json` and measure only last month and this month.

## Use it in your own report

`measure.compute(start, names, operators, chain, end)` returns all values as plain Python objects. `cmd_report` in `ark_share_audit/cli.py` shows how to call it.

## Tests

```
python3 -m unittest discover -s tests -t .
```

The tests build an invented chain with a known share, and check that the measurement finds it.

## Who made this

fnoufnou, using plenty of AI. fnoufnou is an ARK delegate too, so check the code and do not take our word for it. This tool is not affiliated with ARK and is not financial advice. The tool only reads public data. It never asks for a passphrase.

[MIT licence](LICENSE)
