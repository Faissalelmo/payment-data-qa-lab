# Report: testing the payment data pipeline

**Date:** 2026-12-08.
**System under test:** `pipeline/run.py` (DuckDB SQL), which loads one day of card payments, checks them, converts to euros, reconciles with the bank's settlement file, and flags fraud with three rules.
**Data:** fictional, made by `gen/generate.py` with seed 7: 20,854 rows in 8 currencies, with planted faults, fraud and look-alikes listed in an answer key.
Built and tested with an AI coding assistant; every failing test was read by hand before being called a finding.

## In one paragraph
- **Good on the planted problems:** the pipeline rejects every planted bad row for the right reason, loses nothing, gets minor units and time zones right, and finds every planted difference with the bank.
- **But 8 real bugs** (P1–P8), three of them high:
  - an amount written as `1e3` is booked as 1,000 EUR
  - the bank's fee is never checked
  - a changed column layout in the processor's file loads silently with wrong values, which turns off a fraud rule
- **The fraud rules** flag every fraud card, but only part of each attack's payments.
- **Speed is not a concern:** a million payments load in 7.4 seconds.

## Numbers
| | Result |
|---|---|
| Tests | 89 (87 in the normal run, 2 volume tests on request) |
| Last two runs | 69 passed, 18 known failures (P1–P8), the same both times |
| Contract rules | 20 (C1–C20), plus 8 spec gaps found while writing them (G1–G8) |
| Planted faults rejected with the right reason | 143 of 143 rows |
| Reconciliation differences found | 20 of 20, none extra |
| Euro amounts off by one cent | 58 of 20,711 (P3) |
| Fraud payments flagged | 43 of 87 (49%), every one of the 29 fraud cards at least once |
| Alarms that are real fraud | 43 of 47 (91%); the other 4 are look-alikes at exactly 500.00 EUR, which the contract says to flag |
| 1,000,000 payments | 7.4 s, 0 rejected, 0 breaks |

## How the expected results were made independent of the code
1. **A contract** written from the file spec before the tests. The spec's gaps were decided there, not in the code.
2. **An answer key** from the data generator, itself tested: faults never overlap, duplicates are really identical, and the same seed gives the same bytes. Reviewing the generator found 2 bugs in it before any test ran: two faults could land on one row, and the bank file left out the duplicated payments. The tests in `test_answer_key.py` now guard against both.
3. **A second calculation in Python** (a test oracle) for money and fraud rules, compared row by row with the SQL.
4. **Small handmade files** for cases the generated day does not contain.

## Recommendations, in order
1. **Read files by column name and check the header** (P8). Reject amounts that are not plain digits (P1). Both are cheap and stop silent corruption.
2. **Add the fee check** (P4) and **round half to even** (P3).
3. **Settle the spec gaps G1 (P7), G4 (P5) and G8 (P6) with the business**, then fix the code to match.
4. **Keep these tests** in the nightly build: they run in about 16 seconds.

## Limits
- **Fictional data.** Real processor files will have problems not imagined here.
- **One day plus a small second day.** Month-end, daylight saving changes and currency changes over time were not tested.
- **Simple fraud rules.** The tests check that the rules do what the contract says and measure how useful they are. They do not judge whether these rules are good fraud detection.
- **The volume file is regular synthetic data.** It measures speed and completeness, not fault handling at scale.
