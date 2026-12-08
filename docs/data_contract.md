# Data contract: what the pipeline must guarantee

Based on [file_formats.md](file_formats.md). Each rule has an id; the tests name the rule they check.

## Gaps found in file_formats.md while writing this contract (a requirements review)
| Id | What the spec leaves open | Decision in this contract (would be confirmed with the business) |
|---|---|---|
| G1 | R1 "5 or more payments within 10 minutes": which payments are flagged: the 5th onwards, or all of them? | **All** payments of the card inside a window of at least 5 (the fraud team reviews the whole burst) |
| G2 | Do failed payments count for R1 and R3? | Yes: every payment attempt counts, failed ones too (card testing is often failed attempts) |
| G3 | "Within 10 minutes": is exactly 10:00 inside? | Yes, the limits are inclusive (10 minutes, 1 hour) |
| G4 | Several refunds of one payment that together exceed it: which are rejected? | Only the refund that pushes the total over, and later ones; earlier refunds stay |
| G5 | A timestamp without an offset (`2026-12-07T10:00:00`) | Rejected: the spec requires an offset, and guessing a time zone could move the row to another day |
| G6 | Amount text like `1e3`, ` 12.50`, `12,50` or `+5` | Rejected: only digits, optionally a point and decimals |
| G7 | Should the bank's fee be checked? | Yes, reported as a break when `fee_minor` or `net_minor` do not follow the stated formula |
| G8 | Rows of another UTC day inside the file | Kept with their own day, never part of this day's reconciliation |

## Rules
**Completeness**
- **C1** Every input row ends up exactly once: as a clean row or as a rejected row with a reason. Raw rows = clean rows + rejected rows.
- **C2** A rerun of the same day gives exactly the same tables, with no rows added.

**Validity (each failure is a rejected row with this reason)**
- **C3** `card_id` required.
- **C4** currency in the list of 8 codes, uppercase.
- **C5** amount: only digits, optionally `.` and decimals (G6); positive; not more decimals than the currency's ISO 4217 exponent.
- **C6** `created_at`: ISO 8601 with an offset (G5).
- **C7** duplicates: an exact copy of a row is rejected as `duplicate` and one copy is kept. Two different rows with the same `payment_id` are all rejected as `conflicting duplicate`.
- **C8** refunds: the original must be a known succeeded payment in the same currency, and refunds may not add up to more than the payment (G4).

**Correct values**
- **C9** `amount_minor` = amount × 10^exponent, exactly (an integer: no floating point).
- **C10** `amount_eur_cents` = amount × eur_per_unit × 100, **rounded half to even**.
- **C11** `created_at_utc` is the same moment in UTC; `day` is its UTC date (G8).

**Reconciliation (per day)**
- **C12** Every succeeded clean row of the day is matched with the bank by `payment_id` and amount (refunds negative). The breaks list exactly: missing in bank, missing in our data, amount differs, bank settled a failed payment.
- **C13** Fee check (G7): `fee_minor` = 1.4% of gross half to even + 25 for payments, 0 for refunds; `net_minor` = gross − fee.
- **C14** Totals: per currency, the sum of matched rows is equal on both sides.

**Fraud rules (per day, on payment attempts, G2)**
- **C15** R1: all payments of a card in any window of 10 minutes (inclusive) that holds 5 or more payments (G1, G3).
- **C16** R2: card country ≠ internet country and amount ≥ 500.00 EUR (50,000 cents).
- **C17** R3: all payments under 1 EUR of a card in any window of 1 hour (inclusive) holding 3 or more such payments at 2 or more merchants.

**Volume**
- **C18** One day of 1,000,000 payments loads within 5 minutes on a laptop (our own target: the night window is short), with the same correctness.

**File changes (added in phase 6)**
- **C19** If a file's columns differ from the agreed ones (another order, an extra, a missing or a renamed column), the load either reads them by name correctly, or stops with a clear error. It must never put values into the wrong columns.
- **C20** Harmless file variations load the same: Windows line endings, a UTF-8 byte order mark, quoted fields, a file with only the header line.
