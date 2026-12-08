"""The system under test: the nightly payment pipeline (spec: docs/file_formats.md).

    python pipeline/run.py --day 2026-12-07            # reads data/raw/<day>/, writes warehouse.duckdb

Tables: raw_payments, clean_payments, rejected, settlement, recon_breaks, fraud_flags.
Running a day again first removes what that day's load wrote, so a rerun replaces instead of adding.
"""
import argparse
import pathlib
import time

import duckdb

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXPONENT = {"EUR": 2, "USD": 2, "GBP": 2, "CHF": 2, "SEK": 2, "MAD": 2, "JPY": 0, "KWD": 3}

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_payments (load_day DATE, line_no BIGINT, payment_id VARCHAR, created_at VARCHAR,
    merchant_id VARCHAR, card_id VARCHAR, card_country VARCHAR, ip_country VARCHAR, amount VARCHAR, currency VARCHAR,
    type VARCHAR, original_payment_id VARCHAR, status VARCHAR);
CREATE TABLE IF NOT EXISTS clean_payments (load_day DATE, day DATE, payment_id VARCHAR, created_at_utc TIMESTAMP,
    merchant_id VARCHAR, card_id VARCHAR, card_country VARCHAR, ip_country VARCHAR, currency VARCHAR,
    amount_minor BIGINT, amount_eur_cents BIGINT, type VARCHAR, original_payment_id VARCHAR, status VARCHAR);
CREATE TABLE IF NOT EXISTS rejected (load_day DATE, line_no BIGINT, payment_id VARCHAR, reason VARCHAR);
CREATE TABLE IF NOT EXISTS settlement (load_day DATE, bank_ref VARCHAR, payment_id VARCHAR, currency VARCHAR,
    gross_minor BIGINT, fee_minor BIGINT, net_minor BIGINT);
CREATE TABLE IF NOT EXISTS recon_breaks (day DATE, payment_id VARCHAR, kind VARCHAR, ours_minor BIGINT, bank_minor BIGINT);
CREATE TABLE IF NOT EXISTS fraud_flags (day DATE, payment_id VARCHAR, rule VARCHAR);
CREATE TABLE IF NOT EXISTS currencies (currency VARCHAR, exponent INTEGER);
CREATE TABLE IF NOT EXISTS fx_rates (load_day DATE, currency VARCHAR, eur_per_unit DECIMAL(18, 8));
"""


def run(day, db_path=None, raw_dir=None):
    raw = pathlib.Path(raw_dir) if raw_dir else ROOT / "data" / "raw" / day
    con = duckdb.connect(str(db_path or ROOT / "warehouse.duckdb"))
    con.execute("SET TimeZone = 'UTC'")
    con.execute(SCHEMA)
    con.execute("DELETE FROM currencies")
    con.executemany("INSERT INTO currencies VALUES (?, ?)", list(EXPONENT.items()))
    start = time.perf_counter()
    con.execute("BEGIN")
    # 1. a rerun replaces the day's load
    for t in ("raw_payments", "clean_payments", "rejected", "settlement", "fx_rates"):
        con.execute(f"DELETE FROM {t} WHERE load_day = ?", [day])
    con.execute("DELETE FROM recon_breaks WHERE day = ?", [day])
    con.execute("DELETE FROM fraud_flags WHERE day = ?", [day])

    # 2. load the files as text
    con.execute(f"""INSERT INTO raw_payments SELECT ?::DATE, row_number() OVER (), * FROM
        read_csv('{(raw / 'payments.csv').as_posix()}', all_varchar = true, header = true)""", [day])
    con.execute(f"""INSERT INTO settlement SELECT ?::DATE, * FROM
        read_csv('{(raw / 'settlement.csv').as_posix()}', header = true,
        columns = {{'bank_ref': 'VARCHAR', 'payment_id': 'VARCHAR', 'currency': 'VARCHAR', 'gross_minor': 'BIGINT',
                    'fee_minor': 'BIGINT', 'net_minor': 'BIGINT'}})""", [day])
    con.execute(f"""INSERT INTO fx_rates SELECT ?::DATE, currency, eur_per_unit FROM
        read_csv('{(raw / 'fx_rates.csv').as_posix()}', header = true)""", [day])

    # 3. check every row; the first failed check is the reason
    con.execute("""
    CREATE OR REPLACE TEMP TABLE checked AS
    WITH r AS (
        SELECT r.*, c.exponent,
               count(*) OVER (PARTITION BY payment_id, created_at, merchant_id, card_id, card_country, ip_country,
                              amount, currency, type, original_payment_id, status) AS same_rows,
               row_number() OVER (PARTITION BY payment_id, created_at, merchant_id, card_id, card_country, ip_country,
                              amount, currency, type, original_payment_id, status ORDER BY line_no) AS copy_no,
               count(DISTINCT md5(concat_ws('|', created_at, merchant_id, card_id, card_country, ip_country, amount,
                              currency, type, original_payment_id, status))) OVER (PARTITION BY payment_id) AS versions
        FROM raw_payments r LEFT JOIN currencies c USING (currency)
        WHERE r.load_day = ?
    )
    SELECT *,
        CASE
            WHEN versions > 1 THEN 'conflicting duplicate'
            WHEN copy_no > 1 THEN 'duplicate'
            WHEN coalesce(card_id, '') = '' THEN 'missing card'
            WHEN exponent IS NULL THEN 'unknown currency'
            WHEN TRY_CAST(amount AS DECIMAL(18, 3)) IS NULL THEN 'amount is not a number'
            WHEN TRY_CAST(amount AS DECIMAL(18, 3)) <= 0 THEN 'amount not positive'
            WHEN length(split_part(amount, '.', 2)) > exponent THEN 'too many decimals'
            WHEN TRY_CAST(created_at AS TIMESTAMPTZ) IS NULL THEN 'bad timestamp'
            WHEN type = 'refund' AND coalesce(original_payment_id, '') = '' THEN 'refund without payment'
        END AS reason
    FROM r""", [day])

    # refunds: the original must be a known succeeded payment, same currency, refunds not above it
    con.execute("""
    CREATE OR REPLACE TEMP TABLE refund_check AS
    WITH originals AS (
        SELECT payment_id, currency, CAST(amount AS DECIMAL(18, 3)) AS amount FROM checked
        WHERE reason IS NULL AND type = 'payment' AND status = 'succeeded'
        UNION ALL
        SELECT payment_id, currency, amount_minor / 10 ** c.exponent FROM clean_payments JOIN currencies c USING (currency)
        WHERE type = 'payment' AND status = 'succeeded'
    ), refunds AS (
        SELECT line_no, original_payment_id, currency, CAST(amount AS DECIMAL(18, 3)) AS amount,
               sum(CAST(amount AS DECIMAL(18, 3))) OVER (PARTITION BY original_payment_id) AS refunded
        FROM checked WHERE reason IS NULL AND type = 'refund' AND status = 'succeeded'
    )
    SELECT f.line_no,
        CASE WHEN o.payment_id IS NULL THEN 'refund of unknown payment'
             WHEN o.currency <> f.currency THEN 'refund in another currency'
             WHEN f.refunded > o.amount THEN 'refund larger than payment' END AS reason
    FROM refunds f LEFT JOIN originals o ON o.payment_id = f.original_payment_id""")
    con.execute("""UPDATE checked SET reason = rc.reason FROM refund_check rc
                   WHERE checked.line_no = rc.line_no AND rc.reason IS NOT NULL""")

    con.execute("INSERT INTO rejected SELECT ?::DATE, line_no, payment_id, reason FROM checked WHERE reason IS NOT NULL", [day])
    con.execute("""
    INSERT INTO clean_payments
    SELECT ?::DATE, CAST(CAST(created_at AS TIMESTAMPTZ) AS DATE), payment_id, CAST(CAST(created_at AS TIMESTAMPTZ) AS TIMESTAMP),
           merchant_id, card_id, card_country, ip_country, currency,
           CAST(round(CAST(amount AS DECIMAL(18, 3)) * 10 ** exponent) AS BIGINT) AS amount_minor,
           CAST(round(CAST(amount AS DECIMAL(18, 3)) * fx.eur_per_unit * 100) AS BIGINT) AS amount_eur_cents,
           type, nullif(original_payment_id, ''), status
    FROM checked JOIN fx_rates fx USING (currency)
    WHERE reason IS NULL AND fx.load_day = ?""", [day, day])

    # 4. reconciliation: our succeeded rows of the day against the bank's file
    con.execute("""
    INSERT INTO recon_breaks
    WITH ours AS (
        SELECT payment_id, CASE WHEN type = 'refund' THEN -amount_minor ELSE amount_minor END AS minor, status
        FROM clean_payments WHERE day = ?::DATE
    ), bank AS (SELECT payment_id, gross_minor FROM settlement WHERE load_day = ?::DATE)
    SELECT ?::DATE, coalesce(o.payment_id, b.payment_id),
        CASE WHEN b.payment_id IS NULL THEN 'missing in bank'
             WHEN o.payment_id IS NULL THEN 'missing in our data'
             WHEN o.status <> 'succeeded' THEN 'bank settled a failed payment'
             ELSE 'amount differs' END,
        o.minor, b.gross_minor
    FROM ours o FULL OUTER JOIN bank b ON o.payment_id = b.payment_id
    WHERE (o.status = 'succeeded' OR o.status IS NULL OR b.payment_id IS NOT NULL)
      AND (b.payment_id IS NULL OR o.payment_id IS NULL OR o.status <> 'succeeded' OR o.minor <> b.gross_minor)
    """, [day, day, day])

    # 5. fraud rules on the day's payments
    con.execute("""
    INSERT INTO fraud_flags
    SELECT ?::DATE, payment_id, 'R1 velocity' FROM (
        SELECT payment_id, count(*) OVER (PARTITION BY card_id ORDER BY created_at_utc
               RANGE BETWEEN INTERVAL 10 MINUTES PRECEDING AND CURRENT ROW) AS n
        FROM clean_payments WHERE day = ?::DATE AND type = 'payment') WHERE n >= 5
    UNION ALL
    SELECT ?::DATE, payment_id, 'R2 country mismatch' FROM clean_payments
    WHERE day = ?::DATE AND type = 'payment' AND card_country <> ip_country AND amount_eur_cents >= 50000
    UNION ALL
    SELECT ?::DATE, p.payment_id, 'R3 card testing' FROM clean_payments p
    JOIN clean_payments q ON q.card_id = p.card_id AND q.day = p.day AND q.type = 'payment' AND q.amount_eur_cents < 100
         AND q.created_at_utc BETWEEN p.created_at_utc - INTERVAL 1 HOUR AND p.created_at_utc
    WHERE p.day = ?::DATE AND p.type = 'payment' AND p.amount_eur_cents < 100
    GROUP BY p.payment_id HAVING count(*) >= 3 AND count(DISTINCT q.merchant_id) >= 2
    """, [day] * 6)
    con.execute("COMMIT")
    seconds = round(time.perf_counter() - start, 2)
    counts = {t: con.execute(f"SELECT count(*) FROM {t} WHERE {'load_day' if t in ('clean_payments', 'rejected') else 'day'} = ?",
                             [day]).fetchone()[0] for t in ("clean_payments", "rejected", "recon_breaks", "fraud_flags")}
    con.close()
    return seconds, counts


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", default="2026-12-07")
    ap.add_argument("--db")
    ap.add_argument("--raw")
    a = ap.parse_args()
    secs, counts = run(a.day, a.db, a.raw)
    print(f"{a.day}: {counts} in {secs}s")
