# ark-share-audit

Check for yourself what ARK delegates pay their voters.

Public delegates in ARK can voluntarily share part of their block rewards with voters. The shared percentage is commonly announced through third-party websites like [dpos.info](https://dpos.info). This tool reads the ARK blockchain and shows what a delegate really pays, with the full calculation.

The [ARK Validator Report](https://arkecosystem.fnoufnou.com) uses this tool to compare what delegates promise with what they pay. The code is public, so you can verify the figures of the report.

## Install

You need [Python](https://www.python.org/downloads/) 3.10 or later and [Git](https://git-scm.com/downloads). Open a terminal and run:

```
git clone https://github.com/fnoufnou/ark-share-audit
cd ark-share-audit
```

That is all. Run the commands below from this folder.

## Check one delegate

```
python3 -m ark_share_audit check DELEGATE
```

Replace `DELEGATE` with the name of the delegate that you want to check. For example, for the delegate strakefoundation:

```
python3 -m ark_share_audit check strakefoundation
```

After about two minutes you see what the delegate paid last month and this month, and how we got there:

```
from        to          paid share  promised  APY    voters measured  payouts
2026-11-01  2026-12-01  48.8%       50.0%     12.5%  29               30
2026-12-01  2026-12-30  49.1%       50.0%     12.5%  29               30

How we got the last value:
Period 2026-11-30 05:55 to 2026-12-29 23:59 UTC, 30 payouts.
Paid in total: 12,613.47 ARK. The block reward in the same time was about 12,600 ARK, so 100% was paid out.
To the operator, wallet ANfX5LRDsD1BYA9zRABJdtCY8mnonJYwKp: 6,410.43 ARK.
To the operator, wallet AeENud7rvTJRatQeBLwje8Hv5P6Uw62cLc: 6.65 ARK.
Part that did not go to the operator: 1 - 6,417.08 / 12,613.47 = 49.13%.
Result: 49.1%.
```

- **Paid share** is the part of the block rewards that went to voters.
- **Promised** is the share that the delegate shows on dpos.info or in the memo of its payouts. N/A means that we found no public promise.
- **APY** is what a normal voter earned, as a yearly rate.

You can add two options to the command:

| Option | What it does |
| --- | --- |
| `--since YYYY-MM` | Starts at an earlier month. For example, `--since 2025-01` starts in January 2025. |
| `--proof` | Saves every payment and every voter as spreadsheet files in the folder `proof`, so you can repeat the calculation. |

An example with both options:

```
python3 -m ark_share_audit check strakefoundation --since 2025-01 --proof
```

## Check all delegates

```
python3 -m ark_share_audit report --since 2024-07
```

This measures the same period as the ARK Validator Report, from July 2024 until today. It takes about two hours, because the public ARK API limits the number of requests. If it stops, run the same command again and it continues where it was.

You find the results in the folder `results`. Open `report.md` to read them.

To compare your results with the report:

```
python3 -m ark_share_audit compare
```

This lists every month where your figures and the report differ by more than one percentage point.

## Do you see something wrong?

Please [open an issue](https://github.com/fnoufnou/ark-share-audit/issues). The most likely cause is the list of wallets in [config/operators.json](config/operators.json). These are the wallets that we think belong to the delegates themselves. What they receive does not count as paid to voters.

[METHOD.md](METHOD.md) explains each step of the calculation, what the tool cannot see, and how to use your own ARK node.

[MIT licence](LICENSE)
