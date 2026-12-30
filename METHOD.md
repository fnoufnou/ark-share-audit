# How we measure

All chain data comes from the public ARK API. Promises come from dpos.info. The code for each step is in `ark_share_audit/measure.py`, unless we name another file.

## 1. Payouts

We read everything that the address of a delegate sent. Transactions within six hours form one payout. A payout has three receivers or more. Transfers to one or two wallets are not a payout to voters.

## 2. Votes over time

The API gives the balance and the vote of a wallet as they are today. We read all transactions of each voter and work backwards, so we know its balance and its vote at any moment. We do this one by one for voters with 500 ARK or more, for wallets that changed their vote, and for the wallets that got most of the payouts. Smaller voters are counted together. If a delegate has fewer than 25 voters, we read all of them.

## 3. Paid share

There are two ways.

**The operator wallet is known.** The share is the part of the payouts that did not go to the wallets of the operator. These wallets are in `config/operators.json`. If they also vote for the delegate, they earn the voter reward too. We correct for that, so a delegate is not marked down for its own stake.

**The operator wallet is not known, or it does not tell the full story.** We take the yearly rate of a normal voter and multiply it by the votes that take part. Then we divide by the block reward: 2 ARK for each block that the delegate made. Votes that receive nothing do not take part. Votes can move a lot during a month, so we measure each week and use the middle value.

The first way looks at what was paid out. If a delegate keeps a part of the reward in its own address, that part is not in the sum. The calculation therefore also shows how much of the block reward was paid out.

## 4. APY

We take voters that kept their vote for the full period and hold 100 to 100,000 ARK. If there are not two voters above 100 ARK, smaller voters count too, from 0.5 ARK. The address of the delegate itself does not count. For each one we divide what it received by its average stake, and turn that into a yearly rate. The APY is the middle value by stake: half of the stake gets this rate or less. Rewards that a voter could earn on its rewards are not included.

## 5. Changes of the share

We look for the payout where the share moves to a new level that lasts about two weeks. We measure the days before and after that payout apart. Changes below about 5 points can be missed, and are often noise. If a share is different for less than three weeks and then goes back, we do not count it as a change.

## 6. Promise and announcement

This part is in `ark_share_audit/promises.py`. dpos.info shows the promise of today and keeps no archive. So we do this:

- Every Monday we save the promised shares in `config/promises.json`, with the first day that we saw each of them. This started on 29 December 2026. From the texts of delegates we save only shares that have a date.
- The tool reads dpos.info itself. If dpos.info does not answer, the tool uses our copy and shows the date of that copy.

- If a delegate cut its share to the level that dpos.info shows now, we assume that it changed its promise on that day.
- If the payout memo states the new share, the change counts as announced.
- If the text of the delegate on dpos.info states the new share with a matching date, the change counts as announced.
- In all other cases we say "no announcement found". The delegate can have told its voters in another place, for example in a chat.

## What this tool cannot see

- It cannot see who owns a wallet. The list of operator wallets is our judgement. We look at wallets that receive much more than a voter with the same stake would get.
- An operator can move its cut to a new wallet. Then the share seems to change, but the APY of the voters does not. The tool prints a line with CHECK if that happens.
- It cannot see payments from another address than that of the delegate.
- `report` does not measure delegates in the top 51 without a proposal, unless they are in `config/operators.json`, like arkpool and jeromepowell. We add a delegate to that list if it also pays its small voters. Some of the others pay one or two large wallets. Use `check` to see what they pay.
- biz_classic paid its voters very different rates. In August 2026, about 90 voters got 77% of their part on average, and almost two thirds of the votes got about 1%. We show what a normal voter got. Its last payout was on September 16, 2026.
- It cannot see changes of a promise on dpos.info before 29 December 2026.
- Transaction fees that a delegate earns are not in the block reward. They are small. A share above 100% is shown as 100%.
- A measured share has some noise. A difference of a few points says little.

## Use your own node

The API is a setting. Put the address of your own relay in the environment, or add `--api` and `--per-minute` to a command:

```
export ARK_API=http://127.0.0.1:4003/api
export ARK_API_PER_MINUTE=900
```

The tool uses your node only if it answers and is in sync. If one request fails twice, the public API answers it. Block counts always come from the public API, because a node can estimate totals.

## Run the tests

```
python3 -m unittest discover -s tests -t .
```

The tests build an invented chain with a known share, and check that the measurement finds it.
