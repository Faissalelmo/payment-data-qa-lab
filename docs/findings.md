# Findings: payment data pipeline

The pipeline (`pipeline/run.py`) was written from the file spec before any test, and no bug was planted in it: these are real bugs of a straightforward implementation. Each finding has strict expected-failure tests and names the contract rule (C…) or spec gap (G…) it breaks.

| ID | Finding | Severity | Test |
|---|---|---|---|
| P1 | Amount text is read loosely. `1e3` is stored as **1,000.00 EUR**, and `1E-2` as 0.01 EUR (it also slips past the decimals check). ` 12.50`, `+5.00`, `12.` and `.50` are accepted too | **High**: a malformed file can book a payment 100 times too large | `test_c5_g6_amount_must_be_plain_digits` |
| P2 | A timestamp without an offset is accepted and read as UTC; the spec requires an offset | Medium: a payment can land on the wrong day | `test_c6_g5_…` |
| P3 | Euro amounts are rounded half away from zero, not half to even as the spec says: 58 of 20,711 rows are 1 cent too high (for example 58.50 CHF gives 61.43 € instead of 61.42 €) | Medium: small, but always in the same direction, so it adds up | `test_c10_euro_cents_are_rounded_half_to_even` |
| P4 | The bank's fee is never checked: a wrong fee or net amount passes without a break | **High**: overcharging by the bank goes unnoticed | `test_c13_wrong_bank_fee_is_reported` |
| P5 | When several refunds together exceed the payment, **all** of them are rejected, including the first one that was within the amount | Medium: a valid refund disappears into the rejects | `test_c8_g4_…` |
| P6 | A day's reconciliation depends on run order: after the next day's file is loaded, its rows that belong to this day join this day's reconciliation as "missing in bank" (3 extra breaks) | Medium: re-running a past day gives a different answer | `test_c2_rerun_after_the_next_day_…` |
| P7 | Fraud rules R1 and R3 flag only the payments from the 5th (or 3rd) onwards in a burst, not the whole burst. 32 of 47 velocity payments and 12 of 25 card-testing payments are not flagged; every fraud card is still flagged at least once | Medium: reviewers see part of the attack; also a spec gap (G1) | `test_rule_flags_exactly_what_the_contract_says` |
| P8 | Columns are not checked by name. With the two country columns swapped, card and internet country are **silently exchanged**; with `card_country` renamed, every card country loads as empty, and rule R2 silently stops working | **High**: one export change at the processor breaks fraud checks without any error | `test_c19_…` |

## What worked
- Every planted fault was rejected with the right reason: duplicates, conflicting duplicates, unknown currency, too many decimals, negative amount, missing card, and refunds of unknown payments or larger than the payment.
- Nothing was rejected that was not planted. Raw rows = clean rows + rejected rows.
- Minor units were exact for all 20,711 rows in 8 currencies, including JPY (0 decimals) and KWD (3).
- Time zones: every row is on the UTC day of its moment, including rows whose local date differs, and rows from the day before or after.
- Reconciliation found exactly the 20 planted differences with the bank, and matched totals are equal in every currency.
- Running a day again changes nothing (as long as the next day was not loaded in between, see P6).
- The fraud rules fire at exactly the contract's limits:
  - 10 minutes and 1 hour are inclusive
  - exactly 500.00 EUR is flagged and 499.99 EUR is not
  - failed attempts count
  - R3 uses the euro value (0.500 KWD is not "tiny")
  - none of the 6 kinds of look-alike was flagged by mistake
- Windows line endings, a byte order mark, quoted fields and an empty file load correctly. An extra or missing column stops the load with an error.
- **Volume:** 1,000,000 payments load in 7.4 s on a laptop (target: 5 minutes), with nothing lost.

## Gaps in the spec (docs/data_contract.md)
Writing the contract found 8 places where `file_formats.md` was unclear or silent (G1–G8). P2, P4, P5, P6 and P7 sit exactly on such gaps.

**Lesson:** a requirements review before testing finds where bugs will be.
