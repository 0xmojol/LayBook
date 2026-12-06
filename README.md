# LayBook

A reusable GenLayer Intelligent Contract for a **laytime clock**: the running account a
port voyage keeps while cargo is worked, where a code-owned table decides which hours
count against the charterer's allowed time, and the model only reports what the port
agent's statement says happened.

It is deliberately not another one-shot decision. The state **accrues**: facts arrive in
installments, each statement is added to a running total, and the moment the allowed
time runs out every further counted minute is money. One statement can straddle that
boundary, so the code splits a single answer into the part still inside the allowance
and the part that has become demurrage.

```
open_voyage("voy-1", "HANDY")      → allowance 2 880 min, rate 833 cents/min
record_laytime("voy-1", "…")       → +300 counted, 240 excepted
record_laytime("voy-1", "…")       → +22 counted (half laytime, 45 min stated)
record_laytime("voy-1", "…")       → 2 557 inside, 12 on demurrage → 9 996 cents
close_voyage("voy-1")              → frozen, further statements rejected
```

## Why the numbers are not the model's business

| Owned by code | Owned by the model |
|---|---|
| the six event codes and their share of counted time | which events a statement describes |
| the vessel class table: allowance and rate per minute | how many minutes each event lasted |
| every minute of arithmetic, half-minutes included | nothing else |
| where the allowance boundary falls inside a statement | |
| the amount, the remaining time, the position of the clock | |

The model receives the fixed list of six codes and returns a subset of it. It never sees
the allowance, never sees the rate, and cannot introduce a code that is not in the file.

## The two tables

Vessel classes — `allowance_minutes` is the free time, `rate_cents_per_minute` is the
price of a counted minute after it:

| class | allowance | in hours | cents / minute | cents / day |
|---|---|---|---|---|
| `HANDY` | 2 880 | 48 | 833 | 1 199 520 |
| `SUPRAMAX` | 3 600 | 60 | 1 250 | 1 800 000 |
| `PANAMAX` | 4 320 | 72 | 1 666 | 2 399 040 |

Event table — the share of the stated minutes that counts against laytime:

| code | share | meaning |
|---|---|---|
| `LOADING` | 1/1 | cargo work in progress |
| `DISCHARGE` | 1/1 | cargo work in progress |
| `WAITING_BERTH` | 1/1 | waiting that counts |
| `SHIFTING` | 1/2 | half laytime |
| `WEATHER` | 0/1 | excepted |
| `BREAKDOWN` | 0/1 | excepted |

Time is measured in **half-minutes** internally, so a half-laytime share never loses
precision: `SHIFTING 45` becomes 45 half-minutes and is reported as 22 counted minutes.
Money is booked per statement in whole minutes only; a leftover half-minute is reported
as `unbilled_halves` and never billed, so an amount is always a sum of exact amounts.

## Worked examples, all from the test suite

**Counted against excepted.** `LOADING 300` + `WEATHER 240` →
counted 300, excepted 240, remaining 2 580, amount 0.

**A statement that straddles the boundary.** After `LOADING 300` and `SHIFTING 45`
the clock stands at 645 half-minutes, so 5 115 halves are still inside the allowance.
A single `LOADING 2570` then splits:

```
counted          5 140 halves  (2 570 min)
inside           5 115 halves  (2 557 min)
on demurrage        25 halves  (12 min billed, 1 half unbilled)
amount            12 × 833 = 9 996 cents
position          ON_DEMURRAGE
```

**The ledger replays each step.** `LOADING 2000` then `LOADING 1000` on a `HANDY`:

| seq | counted | inside | on demurrage | used after | remaining after | amount |
|---|---|---|---|---|---|---|
| 1 | 2 000 | 2 000 | 0 | 2 000 | 880 | 0 |
| 2 | 1 000 | 880 | 120 | 2 880 | 0 | 99 960 |

**At the allowance exactly.** A `PANAMAX` with `LOADING 4320` is `ON_DEMURRAGE` with 0
minutes billed — the clock has reached demurrage, nothing has overrun yet. Sixty more
minutes cost 60 × 1 666 = 99 960 cents.

## Deterministic layer vs consensus layer

Deterministic (no model anywhere):

- `open_voyage` — the class table gives the allowance and the rate; no prompt is built.
- closing, ownership, statement limits, the note length and word caps.
- the read of the model answer: unknown codes dropped, duplicate codes merged, durations
  must be whole minutes between 1 and 10 080, the statement total capped at 10 080.
- the accrual itself: `_derive_statement` turns events into counted halves, excepted
  halves, the inside/over split, the billed minutes and the amount.

Consensus (`gl.vm.run_nondet_unsafe` with a leader and a validator):

1. the leader reads the statement and returns canonical
   `{"voyage", "statement_seq", "prior_halves", "events"}`;
2. the validator refuses any event code outside its own table, any non-integer or
   out-of-range duration, any repeated code, and any disagreement on the voyage, the
   statement number or the clock the statement started from — so a statement cannot be
   replayed against a different starting balance;
3. the validator re-reads the statement with its own prompt and compares **consequences**,
   not the parse: counted halves, excepted halves, inside halves, over halves, the amount,
   and the running total.

Two readings that word things differently but land on the same six numbers are
interchangeable. A reading that relabels an hour, invents an exception, drops an event or
hides an overrun fails even when the stated minutes are identical — the test suite has one
case for each of those, quoted in the table below.

## Refusal policy

The clock cannot be polluted. A statement that resolves to **no usable event** aborts the
write and stores nothing, so neither the sequence number nor the money moves on a
statement nobody could read — unlike a design that files a "review" row. Everything else
about a bad call is rejected with `[EXPECTED]`: unknown voyage, unknown class, unknown
class code, closed voyage, someone other than the opener, a 13th statement, a note under
8 or over 600 characters, more than 80 words.

## Deployed evidence (Studionet)

```
contract   0x9BB178F40b993151Daa67595F3a58D0bF35F7fb6
deploy     0x4c6232a4f14b2e8ef053b78bf938b8360d8576af6b843d17251ae5c1444eeb8f
           FINALIZED · MAJORITY_AGREE · FINISHED_WITH_RETURN
code       identical to contracts/lay_book.py on chain (Studio stores CRLF)
```

One `HANDY` voyage, statement by statement, each row read back from the chain:

| # | transaction | method | what the contract returned |
|---|---|---|---|
| 1 | `0x90c81425f2d3…cfdb9` | `open_voyage("voy-h1", "HANDY")` | allowance 2 880, rate 833, remaining 2 880, `INSIDE_ALLOWANCE` |
| 2 | `0x1d6c9b75f60e…5ad40` | `record_laytime` — loading 300 min, rain 240 min | counted 300, excepted 240, remaining 2 580, amount 0 |
| 3 | `0x07c99e7138ce…548a1` | `record_laytime` — shifting 45 min | `counted_halves` 645, counted 322, remaining 2 557 |
| 4 | `0xa4c5917dc777…163c` | `record_laytime` — loading 2 570 min | inside 2 557, on demurrage 12, `unbilled_halves` 1, amount 9 996, `ON_DEMURRAGE` |
| 5 | `0xe4617ce3e0ca…da823` | `close_voyage("voy-h1")` | `CLOSED`, `closed_at_minutes` 2 892 |

The ledger returned by `get_ledger("voy-h1")` after statement 3:

```
seq 1  counted  300  inside  300  demurrage 0    used 300   remaining 2580  amount 0
seq 2  counted   22  inside   22  demurrage 0    used 322   remaining 2557  amount 0
seq 3  counted 2570  inside 2557  demurrage 12   used 2880  remaining 0     amount 9996
```

The third statement is the point of the contract: it arrives when 2 557 minutes of the
allowance are already spent, so a single answer is split into 2 557 minutes inside the
allowance and 12 minutes that cost money — 12 × 833 = 9 996 cents — with one leftover
half-minute reported as `unbilled_halves` rather than silently billed.

## Tests

```
44 passed in 0.92s      manual direct-mode suite, model mocked
 1 passed               integration deploy on a local simulator (5 validators, all agree)
```

The 44 split into 28 deterministic tests and 16 consensus tests, including:

| test | what it pins |
|---|---|
| `test_a_statement_can_straddle_the_allowance` | one statement splits into 2 557 inside + 12 billed |
| `test_half_laytime_floors_to_whole_minutes_but_keeps_the_half` | 45 stated → 22 counted, 45 halves kept |
| `test_a_statement_of_pure_exceptions_costs_nothing` | excepted time is stored and free |
| `test_an_unknown_event_code_resolves_to_nothing` | the write aborts and the clock does not move |
| `test_a_statement_above_the_weekly_cap_resolves_to_nothing` | runaway answers refused |
| `test_the_same_code_twice_is_merged` | duplicate codes summed, not double counted |
| `test_validator_refuses_relabelling_an_excepted_hour_as_cargo_work` | consequence, not parse |
| `test_validator_refuses_relabelling_into_half_laytime` | same stated minutes, different bill |
| `test_validator_refuses_a_hidden_overrun` | 3 000 counted cannot be reported as 2 400 |
| `test_validator_refuses_an_invented_exception` | a counted block cannot be split into weather |
| `test_validator_refuses_a_replay_of_an_earlier_statement` | statement number is pinned |
| `test_validator_refuses_a_wrong_starting_clock` | `prior_halves` is pinned |

Run them:

```bash
genvm-lint check contracts/lay_book.py
pytest tests/direct -q
glsim --host 0.0.0.0 --port 4000 --validators 5   # for the integration test
pytest tests/integration -q -s
```

## Methods

```
write   open_voyage(voyage_id, vessel_class)
write   record_laytime(voyage_id, statement)
write   close_voyage(voyage_id)
view    get_voyage(voyage_id)
view    get_ledger(voyage_id)      per-statement rows with the running position
view    get_event_table()         the counting rule, readable with no voyage stored
view    get_vessel_class(class)   allowance and rate for one class
view    get_totals()              voyages, open, closed, on demurrage, total cents
```

State is a single `TreeMap[str, str]` of JSON records plus a `u256` sequence counter.
Nothing is deleted, and a closed voyage keeps its full ledger.

## Limitation

The event table, the vessel classes, the allowances and the rates are an illustrative
table. This is not a charter party, not a market quotation, not a laytime opinion and not
a substitute for a charterer's own statement of facts. It demonstrates a shape — a clock
that accrues across statements, priced by code, with validators agreeing on the bill —
not a shipping product.
