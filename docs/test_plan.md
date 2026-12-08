# Test plan: payment data pipeline

## Where expected results come from
1. **The contract** ([data_contract.md](data_contract.md)), written from the file spec before the tests.
2. **The answer key** of the generated day: the planted faults and fraud. It is checked itself by `test_answer_key.py`: faults never overlap, duplicates are really identical, and the same seed gives the same files.
3. **A second calculation in Python (a "test oracle").** Money (C9 to C14) and fraud rules (C15 to C17) are calculated again in plain Python with `Decimal`, independently of the SQL, and compared row by row.
4. **Small handmade files** for cases the generated day does not contain, for example several refunds of one payment (G4) or a timestamp without an offset (G5).

## What first (risk for a payments team)
1. Money wrong to the cent (rounding, decimals, currency): customers or merchants paid wrongly.
2. Rows silently lost or counted twice (reruns, duplicates).
3. Reconciliation that misses a difference with the bank.
4. Fraud rules that miss fraud, or that fire on normal customers.
5. Time zones moving a payment to the wrong day.
6. Volume and file changes.

## Rules
- A failing test is read before it is called a finding; the contract rule (C…) or gap (G…) is named.
- Known failures are strict expected failures with a finding number, like in the other two labs.
- The data is regenerated from the seed; nothing real is used.
