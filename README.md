# Payment data QA lab

Testing a nightly **payment data pipeline**: does it reject bad rows for the right reason, keep the money right to the cent, match the bank's settlement file, and flag fraud where its rules say?

- **The data is fictional**, generated with a fixed seed by `gen/generate.py`. One day has about 20,000 card payments in 8 currencies, refunds, the bank's settlement file, and FX rates. No real cards, people or companies.
- **Faults and fraud are planted on purpose** in the input files and listed in an answer key: duplicates, an unknown currency, too many decimals, refunds that don't add up, bank differences, and three fraud patterns. There are also **look-alikes** that come close to each fraud rule's limit without being fraud.
- **The pipeline** (`pipeline/run.py`, SQL in DuckDB) was written from the file spec ([docs/file_formats.md](docs/file_formats.md)) before any test. No bug was planted in it: every pipeline bug the tests find is real.

**Status: all 7 phases done.** 89 tests; last two runs: 69 passed, 18 known failures (each one a finding), the same both times.
- Every planted bad row was rejected for the right reason, and every planted difference with the bank was found.
- **8 real pipeline bugs** (P1–P8). For example, an amount written `1e3` is booked as 1,000 EUR, the bank's fee is never checked, and a changed column order silently swaps values and turns off a fraud rule.
- One million payments load in 7.4 seconds.

- [Report](docs/report.md) | [Findings](docs/findings.md) | [Data contract](docs/data_contract.md) | [Test plan](docs/test_plan.md) | [File formats](docs/file_formats.md)

| Phase | What |
|---|---|
| 1 | Data generator, answer key, pipeline |
| 2 | Test plan and data contract |
| 3 | Data quality: types, missing values, duplicates, currencies, decimals, time zones |
| 4 | Money: reconciliation, rounding, refunds, reruns without double counting |
| 5 | Fraud rules: frauds caught, false alarms, behaviour at the limits |
| 6 | Volume (1 million payments), late data, file format change |
| 7 | Report, findings, GitHub |

```powershell
py -3 -m venv .venv; .venv\Scripts\activate; pip install -r requirements.txt
python gen/generate.py --day 2026-12-07     # data/raw/2026-12-07/ (not committed: regenerate it, same seed = same files)
python pipeline/run.py --day 2026-12-07     # warehouse.duckdb
pytest -q                                   # about 16 seconds
pytest -q -m volume                         # 1 million payments, about 10 seconds
```

Built with an AI coding assistant.
