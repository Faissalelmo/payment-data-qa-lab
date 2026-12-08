"""Phase 6, part 2: volume (contract C18). One day of 1,000,000 payments must load within 5 minutes on a laptop,
with the same correctness. Run on request: pytest -m volume

The million rows are made by DuckDB itself (the Python generator would need about 1 GB of memory): ordinary,
valid payments in the 8 currencies, and a bank file that settles every succeeded one exactly. So the expected
result is simple: nothing rejected, no reconciliation break, raw rows = clean rows.

Columns must be in the agreed order (gen/generate.py FIELDS): a first version had currency before amount and every
row was rejected, because the pipeline reads columns by position (finding P8).
"""
import time

import duckdb
import pytest

from pipeline import run as pipeline
from tests.conftest import DAY

pytestmark = pytest.mark.volume
N = 1_000_000

MAKE = f"""
CREATE TABLE p AS
SELECT 'pay_' || lpad(printf('%x', i), 12, '0') AS payment_id,
       strftime(TIMESTAMP '{DAY} 00:00:00' + to_seconds(i * 86399 // {N}), '%Y-%m-%dT%H:%M:%SZ') AS created_at,
       'mer_' || lpad(CAST(1 + i % 599 AS VARCHAR), 4, '0') AS merchant_id,
       'card_' || lpad(printf('%x', (i * 7919) % 400000), 10, '0') AS card_id,
       'FR' AS card_country, 'FR' AS ip_country,
       CASE ['EUR','USD','GBP','CHF','SEK','MAD','JPY','KWD'][1 + i % 8]
            WHEN 'JPY' THEN CAST(100 + i % 9000 AS VARCHAR)
            WHEN 'KWD' THEN printf('%.3f', 1 + (i % 9000) / 1000.0)
            ELSE printf('%.2f', 1 + (i % 9000) / 100.0) END AS amount,
       ['EUR','USD','GBP','CHF','SEK','MAD','JPY','KWD'][1 + i % 8] AS currency,
       'payment' AS type, '' AS original_payment_id,
       CASE WHEN i % 20 = 0 THEN 'failed' ELSE 'succeeded' END AS status
FROM range({N}) t(i);
"""


@pytest.fixture(scope="module")
def big_day(tmp_path_factory):
    raw = tmp_path_factory.mktemp("big")
    con = duckdb.connect()
    con.execute(MAKE)
    con.execute(f"COPY p TO '{(raw / 'payments.csv').as_posix()}' (HEADER)")
    con.execute(f"""COPY (SELECT 'BNK' || row_number() OVER () AS bank_ref, payment_id, currency,
                    CAST(round(CAST(amount AS DECIMAL(18,3)) * CASE currency WHEN 'JPY' THEN 1 WHEN 'KWD' THEN 1000 ELSE 100 END) AS BIGINT) AS gross_minor,
                    0 AS fee_minor,
                    CAST(round(CAST(amount AS DECIMAL(18,3)) * CASE currency WHEN 'JPY' THEN 1 WHEN 'KWD' THEN 1000 ELSE 100 END) AS BIGINT) AS net_minor
                    FROM p WHERE status = 'succeeded') TO '{(raw / 'settlement.csv').as_posix()}' (HEADER)""")
    con.close()
    from gen import generate
    (raw / "fx_rates.csv").write_text("currency,eur_per_unit\n" + "".join(f"{c},{r}\n" for c, r in generate.EUR_PER_UNIT.items()), encoding="utf-8")
    return raw


@pytest.fixture(scope="module")
def loaded(big_day, tmp_path_factory):
    db = tmp_path_factory.mktemp("bigdb") / "w.duckdb"
    start = time.perf_counter()
    seconds, counts = pipeline.run(DAY, db, big_day)
    return db, time.perf_counter() - start, counts


def test_c18_a_million_payments_load_within_5_minutes(loaded, record_property):
    _, seconds, counts = loaded
    record_property("seconds", round(seconds, 1))
    print(f"\n{N} payments: {seconds:.1f} s, {counts}")
    assert seconds <= 300


def test_c18_same_correctness_at_volume(loaded):
    db, _, counts = loaded
    con = duckdb.connect(str(db), read_only=True)
    raw = con.execute("SELECT count(*) FROM raw_payments").fetchone()[0]
    assert raw == N
    assert counts["clean_payments"] == N and counts["rejected"] == 0
    assert counts["recon_breaks"] == 0
    con.close()
