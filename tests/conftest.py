"""Shared set-up: the generated day loaded by the pipeline into a fresh database, the answer key, and a helper to run
the pipeline on small handmade files."""
import csv
import json
import pathlib
import sys

import duckdb
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from gen import generate  # noqa: E402
from pipeline import run as pipeline  # noqa: E402

DAY = "2026-12-07"
RAW = ROOT / "data" / "raw" / DAY
EXPONENT = generate.EXPONENT
FIELDS = generate.FIELDS


@pytest.fixture(scope="session")
def raw_dir():
    if not (RAW / "answer_key.json").exists():
        generate.write(DAY, 20000, 7)
    return RAW


@pytest.fixture(scope="session")
def db(raw_dir, tmp_path_factory):
    path = tmp_path_factory.mktemp("warehouse") / "w.duckdb"
    pipeline.run(DAY, path, raw_dir)
    return path


@pytest.fixture(scope="session")
def con(db):
    c = duckdb.connect(str(db), read_only=True)
    yield c
    c.close()


@pytest.fixture(scope="session")
def key(raw_dir):
    return json.loads((raw_dir / "answer_key.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def raw_rows(raw_dir):
    with open(raw_dir / "payments.csv", encoding="utf-8") as f:
        return list(csv.DictReader(f))


@pytest.fixture(scope="session")
def fx(raw_dir):
    with open(raw_dir / "fx_rates.csv", encoding="utf-8") as f:
        return {r["currency"]: r["eur_per_unit"] for r in csv.DictReader(f)}


def rows(con, sql, *params):
    cur = con.execute(sql, list(params))
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def payment(pid, created_at="2026-12-07T10:00:00Z", amount="10.00", currency="EUR", card="card_aaaaaaaaaa",
            merchant="mer_0001", card_country="FR", ip_country="FR", type_="payment", original="", status="succeeded"):
    """One handmade payments.csv row."""
    return {"payment_id": pid, "created_at": created_at, "merchant_id": merchant, "card_id": card,
            "card_country": card_country, "ip_country": ip_country, "amount": amount, "currency": currency,
            "type": type_, "original_payment_id": original, "status": status}


@pytest.fixture
def run_files(tmp_path):
    """Runs the pipeline on handmade rows; returns an open read-only connection."""
    def go(payments, settlement=(), day=DAY):
        raw = tmp_path / "raw"
        raw.mkdir(exist_ok=True)
        with open(raw / "payments.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, FIELDS)
            w.writeheader()
            w.writerows(payments)
        with open(raw / "settlement.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, ["bank_ref", "payment_id", "currency", "gross_minor", "fee_minor", "net_minor"])
            w.writeheader()
            w.writerows(settlement)
        with open(raw / "fx_rates.csv", "w", encoding="utf-8") as f:
            f.write("currency,eur_per_unit\n" + "".join(f"{c},{r}\n" for c, r in generate.EUR_PER_UNIT.items()))
        db = tmp_path / "w.duckdb"
        pipeline.run(day, db, raw)
        return duckdb.connect(str(db), read_only=True)
    return go
