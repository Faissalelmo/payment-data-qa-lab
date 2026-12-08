"""Phase 4: money. Rules C2, C8 (G4), C9 to C14 of docs/data_contract.md.
Amounts are recalculated in Python with Decimal (a test oracle), independently of the pipeline's SQL."""
import csv
import hashlib
from decimal import ROUND_HALF_EVEN, Decimal

import duckdb
import pytest

from pipeline import run as pipeline
from tests.conftest import DAY, EXPONENT, payment, rows

BREAK_OF = {"not_settled_by_bank": "missing in bank", "bank_amount_off_by_one": "amount differs",
            "settled_but_unknown": "missing in our data", "settled_but_failed": "bank settled a failed payment"}


def expected_minor(amount, currency):
    return int(Decimal(amount).scaleb(EXPONENT[currency]))


def expected_eur_cents(amount, currency, fx):
    return int((Decimal(amount) * Decimal(fx[currency]) * 100).quantize(Decimal(1), ROUND_HALF_EVEN))


@pytest.fixture(scope="module")
def clean_with_raw(con, raw_rows):
    raw = {r["payment_id"]: r for r in raw_rows}
    return [(r, raw[r["payment_id"]]) for r in rows(con, "SELECT payment_id, currency, amount_minor, amount_eur_cents FROM clean_payments")]


def test_c9_minor_units_are_exact(clean_with_raw):
    wrong = [(c["payment_id"], r["amount"], r["currency"], c["amount_minor"]) for c, r in clean_with_raw
             if c["amount_minor"] != expected_minor(r["amount"], r["currency"])]
    assert wrong == []


@pytest.mark.xfail(strict=True, reason="P3: euro amounts are rounded half away from zero, not half to even (contract C10); "
                                       "off by 1 cent when the value ends in exactly half a cent")
def test_c10_euro_cents_are_rounded_half_to_even(clean_with_raw, fx):
    wrong = [(c["payment_id"], r["amount"], r["currency"], c["amount_eur_cents"], expected_eur_cents(r["amount"], r["currency"], fx))
             for c, r in clean_with_raw if c["amount_eur_cents"] != expected_eur_cents(r["amount"], r["currency"], fx)]
    assert wrong == [], f"{len(wrong)} rows differ, for example {wrong[:3]}"


def test_c10_every_euro_difference_is_one_cent_at_an_exact_half(clean_with_raw, fx):
    """Bounds the size of P3: no other kind of conversion error."""
    for c, r in clean_with_raw:
        exact = Decimal(r["amount"]) * Decimal(fx[r["currency"]]) * 100
        diff = c["amount_eur_cents"] - expected_eur_cents(r["amount"], r["currency"], fx)
        assert diff == 0 or (abs(diff) == 1 and exact % 1 == Decimal("0.5")), (r, c)


def test_c12_reconciliation_finds_exactly_the_planted_differences(con, key):
    want = {(i, BREAK_OF[name]) for name in BREAK_OF for i in key["defects"][name]["ids"]}
    got = {(r["payment_id"], r["kind"]) for r in rows(con, "SELECT payment_id, kind FROM recon_breaks")}
    assert got == want, {"missed": want - got, "extra": got - want}


def test_c12_amount_break_shows_both_amounts(con, key):
    for r in rows(con, "SELECT * FROM recon_breaks WHERE kind = 'amount differs'"):
        assert r["ours_minor"] - r["bank_minor"] == 1, r


def test_c14_matched_totals_are_equal_per_currency(con):
    got = rows(con, """
        WITH m AS (SELECT c.currency, CASE WHEN c.type = 'refund' THEN -c.amount_minor ELSE c.amount_minor END AS ours, s.gross_minor
                   FROM clean_payments c JOIN settlement s USING (payment_id)
                   WHERE c.day = ? AND c.status = 'succeeded'
                     AND c.payment_id NOT IN (SELECT payment_id FROM recon_breaks))
        SELECT currency, sum(ours) AS ours, sum(gross_minor) AS bank FROM m GROUP BY currency""", DAY)
    assert got and all(r["ours"] == r["bank"] for r in got), got


@pytest.mark.xfail(strict=True, reason="P4: the bank's fee is never checked; a wrong fee or net amount is not reported (contract C13, G7)")
def test_c13_wrong_bank_fee_is_reported(run_files):
    con = run_files([payment("pay_0000000000f1", amount="100.00"), payment("pay_0000000000f2", amount="100.00")],
                    [{"bank_ref": "B1", "payment_id": "pay_0000000000f1", "currency": "EUR", "gross_minor": 10000, "fee_minor": 165, "net_minor": 9835},
                     {"bank_ref": "B2", "payment_id": "pay_0000000000f2", "currency": "EUR", "gross_minor": 10000, "fee_minor": 999, "net_minor": 9001}])
    got = rows(con, "SELECT payment_id FROM recon_breaks")
    assert got == [{"payment_id": "pay_0000000000f2"}], got


def test_c13_fees_in_the_generated_bank_file_follow_the_formula(raw_dir):
    """The generator's bank file is correct, so the fee test above is about the pipeline, not the data."""
    with open(raw_dir / "settlement.csv", encoding="utf-8") as f:
        for s in csv.DictReader(f):
            gross, fee = int(s["gross_minor"]), int(s["fee_minor"])
            if gross > 0 and s["payment_id"]:
                assert fee in (int((Decimal(gross) * Decimal("0.014")).quantize(Decimal(1), ROUND_HALF_EVEN)) + 25, 84, 25), s
            assert int(s["net_minor"]) == gross - fee


@pytest.mark.xfail(strict=True, reason="P5: when several refunds together exceed the payment, all of them are rejected, "
                                       "including the first one that was within the amount (contract C8, G4)")
def test_c8_g4_only_the_refund_that_goes_over_is_rejected(run_files):
    con = run_files([payment("pay_0000000000a1", amount="100.00"),
                     payment("pay_0000000000a2", created_at="2026-12-07T11:00:00Z", amount="60.00", type_="refund", original="pay_0000000000a1"),
                     payment("pay_0000000000a3", created_at="2026-12-07T12:00:00Z", amount="50.00", type_="refund", original="pay_0000000000a1")])
    assert rows(con, "SELECT payment_id, reason FROM rejected") == [{"payment_id": "pay_0000000000a3", "reason": "refund larger than payment"}]


def test_c8_refunds_that_add_up_exactly_are_accepted(run_files):
    con = run_files([payment("pay_0000000000b1", amount="100.00"),
                     payment("pay_0000000000b2", created_at="2026-12-07T11:00:00Z", amount="60.00", type_="refund", original="pay_0000000000b1"),
                     payment("pay_0000000000b3", created_at="2026-12-07T12:00:00Z", amount="40.00", type_="refund", original="pay_0000000000b1")])
    assert rows(con, "SELECT count(*) AS n FROM rejected") == [{"n": 0}]


def table_fingerprint(path):
    c = duckdb.connect(str(path), read_only=True)
    out = {}
    for t in ("raw_payments", "clean_payments", "rejected", "settlement", "recon_breaks", "fraud_flags"):
        data = sorted(map(str, c.execute(f"SELECT * FROM {t}").fetchall()))
        out[t] = (len(data), hashlib.sha256("\n".join(data).encode()).hexdigest()[:16])
    c.close()
    return out


def test_c2_running_the_day_again_changes_nothing(raw_dir, tmp_path):
    db = tmp_path / "w.duckdb"
    pipeline.run(DAY, db, raw_dir)
    first = table_fingerprint(db)
    pipeline.run(DAY, db, raw_dir)
    assert table_fingerprint(db) == first


@pytest.mark.xfail(strict=True, reason="P6: a day's reconciliation depends on run order: after the next day is loaded, its rows "
                                       "that belong to this day join this day's reconciliation as 'missing in bank' (contract C2, G8)")
def test_c2_rerun_after_the_next_day_changes_nothing_for_the_day(raw_dir, tmp_path):
    """Day 2 refunds day-1 payments and carries rows of day 1; re-running day 1 afterwards must not change day 1."""
    from gen import generate
    day2 = generate.write("2026-12-08", 3000, 8, tmp_path / "raw2")[0]
    db = tmp_path / "w.duckdb"
    pipeline.run(DAY, db, raw_dir)
    pipeline.run("2026-12-08", db, day2)
    before = table_fingerprint(db)
    pipeline.run(DAY, db, raw_dir)
    assert table_fingerprint(db) == before
