"""Generates one fictional day of card payments, the bank's settlement file, FX rates, and an answer key.

Everything is made up and repeatable (fixed seed). Faults are planted on purpose in the INPUT files, and each one is
listed in answer_key.json with what the pipeline should do about it. Fraud is planted too, with look-alikes that are
not fraud but come close to the rules' limits.

    python gen/generate.py --day 2026-12-07 --payments 20000 --seed 7
"""
import argparse
import csv
import datetime as dt
import json
import pathlib
import random
from decimal import ROUND_HALF_EVEN, Decimal

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXPONENT = {"EUR": 2, "USD": 2, "GBP": 2, "CHF": 2, "SEK": 2, "MAD": 2, "JPY": 0, "KWD": 3}  # ISO 4217 minor units
EUR_PER_UNIT = {"EUR": "1", "USD": "0.92", "GBP": "1.17", "CHF": "1.05", "SEK": "0.087", "MAD": "0.092",
                "JPY": "0.0061", "KWD": "2.98"}  # illustrative, not market rates
CURRENCY_WEIGHTS = {"EUR": 55, "USD": 15, "GBP": 10, "CHF": 5, "SEK": 5, "MAD": 5, "JPY": 3, "KWD": 2}
COUNTRIES = ["FR", "DE", "ES", "IT", "NL", "BE", "MA", "GB", "US", "CH", "SE", "JP", "KW"]
FIELDS = ["payment_id", "created_at", "merchant_id", "card_id", "card_country", "ip_country", "amount", "currency",
          "type", "original_payment_id", "status"]


class Day:
    def __init__(self, day, seed):
        self.day = dt.date.fromisoformat(day)
        self.r = random.Random(seed)
        self.used_ids = set()
        self.rows = []             # payments.csv rows (dicts)
        self.key = {"day": day, "seed": seed, "defects": {}, "fraud": {}, "bait": {}, "other_day": {}}
        self.cards = [self.card() for _ in range(8000)]
        self.merchants = [f"mer_{i:04d}" for i in range(1, 600)]

    # ---------- building blocks ----------
    def new_id(self):
        while True:
            pid = "pay_" + "".join(self.r.choice("0123456789abcdef") for _ in range(12))
            if pid not in self.used_ids:
                self.used_ids.add(pid)
                return pid

    def card(self):
        return {"id": "card_" + "".join(self.r.choice("0123456789abcdef") for _ in range(10)),
                "country": self.r.choice(COUNTRIES)}

    def moment(self, start=None, within_s=86399):
        base = start or dt.datetime.combine(self.day, dt.time(0, 0), dt.timezone.utc)
        return base + dt.timedelta(seconds=self.r.randint(0, within_s))

    def stamp(self, utc_time, offset_hours=0):
        tz = dt.timezone(dt.timedelta(hours=offset_hours))
        s = utc_time.astimezone(tz).isoformat(timespec="seconds")
        return s.replace("+00:00", "Z")

    def money(self, eur_value, currency):
        """A positive amount worth about eur_value euros, written with the currency's number of decimals."""
        q = Decimal(1).scaleb(-EXPONENT[currency])
        amount = (Decimal(str(eur_value)) / Decimal(EUR_PER_UNIT[currency])).quantize(q, ROUND_HALF_EVEN)
        return str(max(amount, q))

    def payment(self, when, card=None, eur=None, currency=None, merchant=None, ip_country=None, status=None, offset=0):
        card = card or self.r.choice(self.cards)
        currency = currency or self.r.choices(list(CURRENCY_WEIGHTS), list(CURRENCY_WEIGHTS.values()))[0]
        eur = eur if eur is not None else round(min(self.r.lognormvariate(3.4, 0.9), 450), 2)
        row = {"payment_id": self.new_id(), "created_at": self.stamp(when, offset),
               "merchant_id": merchant or self.r.choice(self.merchants), "card_id": card["id"],
               "card_country": card["country"],
               "ip_country": ip_country or (card["country"] if self.r.random() < 0.93 else self.r.choice(COUNTRIES)),
               "amount": self.money(eur, currency), "currency": currency, "type": "payment",
               "original_payment_id": "", "status": status or ("failed" if self.r.random() < 0.05 else "succeeded")}
        self.rows.append(row)
        return row

    def note(self, group, name, ids, expected):
        self.key[group].setdefault(name, {"expected": expected, "ids": []})["ids"].extend(ids)

    # ---------- the day ----------
    def build(self, n):
        for _ in range(n):
            # 10% of rows are written with a local time offset; the UTC moment stays inside the day
            self.payment(self.moment(), offset=self.r.choice([1, 2, -5]) if self.r.random() < 0.10 else 0)
        self.refunds()
        self.fraud()
        self.bait()
        self.other_days()
        self.defects()
        self.r.shuffle(self.rows)

    def refunds(self):
        ok = [p for p in self.rows if p["status"] == "succeeded" and p["type"] == "payment"]
        for p in self.r.sample(ok, len(ok) * 3 // 100):
            q = Decimal(1).scaleb(-EXPONENT[p["currency"]])
            amount = Decimal(p["amount"]) if self.r.random() < 0.6 else (Decimal(p["amount"]) / 2).quantize(q, ROUND_HALF_EVEN)
            if amount <= 0:
                continue
            when = max(dt.datetime.fromisoformat(p["created_at"]).astimezone(dt.timezone.utc),
                       dt.datetime.combine(self.day, dt.time(0, 0), dt.timezone.utc))
            later = min(when + dt.timedelta(minutes=self.r.randint(5, 600)),
                        dt.datetime.combine(self.day, dt.time(23, 59, 59), dt.timezone.utc))
            self.rows.append({**p, "payment_id": self.new_id(), "created_at": self.stamp(later), "amount": str(amount),
                              "type": "refund", "original_payment_id": p["payment_id"], "status": "succeeded"})

    def fraud(self):
        day0 = dt.datetime.combine(self.day, dt.time(0, 0), dt.timezone.utc)
        for _ in range(8):  # velocity: 5 to 7 payments within 10 minutes
            card, start = self.card(), self.moment(day0, 80000)
            ids = [self.payment(start + dt.timedelta(seconds=self.r.randint(0, 570)), card=card, status="succeeded")["payment_id"]
                   for _ in range(self.r.randint(5, 7))]
            self.note("fraud", "velocity", ids, "R1 flags every payment of the card in the burst")
        for _ in range(15):  # stolen card used abroad for a large amount
            card = self.card()
            ip = self.r.choice([c for c in COUNTRIES if c != card["country"]])
            p = self.payment(self.moment(), card=card, eur=round(self.r.uniform(520, 3000), 2), ip_country=ip, status="succeeded")
            self.note("fraud", "country_mismatch", [p["payment_id"]], "R2 flags it")
        for _ in range(6):  # card testing: tiny amounts at several merchants within an hour
            card, start = self.card(), self.moment(day0, 82000)
            merchants = self.r.sample(self.merchants, 3)
            ids = [self.payment(start + dt.timedelta(seconds=self.r.randint(0, 3300)), card=card, currency="EUR",
                                eur=round(self.r.uniform(0.10, 0.99), 2), merchant=merchants[i % 3], status="succeeded")["payment_id"]
                   for i in range(self.r.randint(3, 5))]
            self.note("fraud", "card_testing", ids, "R3 flags every tiny payment of the card in the hour")

    def bait(self):
        """Not fraud, but close to a rule's limit: each tells whether a rule fires exactly where the contract says."""
        day0 = dt.datetime.combine(self.day, dt.time(0, 0), dt.timezone.utc)
        for _ in range(6):  # 4 payments in 10 minutes: one under R1
            card, start = self.card(), self.moment(day0, 80000)
            ids = [self.payment(start + dt.timedelta(seconds=self.r.randint(0, 570)), card=card, status="succeeded")["payment_id"] for _ in range(4)]
            self.note("bait", "four_in_ten_minutes", ids, "not flagged by R1")
        for _ in range(6):  # 5 payments spread over 30 minutes, at least 11 minutes from first to fifth
            card, start = self.card(), self.moment(day0, 80000)
            ids = [self.payment(start + dt.timedelta(minutes=m), card=card, status="succeeded")["payment_id"] for m in (0, 3, 6, 9, 30)]
            self.note("bait", "five_in_thirty_minutes", ids, "not flagged by R1 (no 5 within 10 minutes)")
        for eur, name, expected in ((499.99, "mismatch_just_under_500", "not flagged by R2"),
                                    (500.00, "mismatch_exactly_500", "flagged by R2 (at least 500 EUR)")):
            for _ in range(4):
                card = self.card()
                ip = self.r.choice([c for c in COUNTRIES if c != card["country"]])
                p = self.payment(self.moment(), card=card, eur=eur, currency="EUR", ip_country=ip, status="succeeded")
                self.note("bait", name, [p["payment_id"]], expected)
        for _ in range(4):  # traveller: big amount abroad but card and ip country match
            card = self.card()
            p = self.payment(self.moment(), card=card, eur=900, currency="EUR", ip_country=card["country"], status="succeeded")
            self.note("bait", "big_amount_same_country", [p["payment_id"]], "not flagged by R2")
        for _ in range(4):  # 3 tiny payments at ONE merchant (a coffee machine): under R3
            card, start, m = self.card(), self.moment(day0, 82000), self.r.choice(self.merchants)
            ids = [self.payment(start + dt.timedelta(minutes=k * 10), card=card, currency="EUR", eur=0.80, merchant=m,
                                status="succeeded")["payment_id"] for k in range(3)]
            self.note("bait", "tiny_payments_one_merchant", ids, "not flagged by R3 (one merchant)")

    def other_days(self):
        """Rows created just before or after the day (in UTC), some written with an offset that hides it."""
        day0 = dt.datetime.combine(self.day, dt.time(0, 0), dt.timezone.utc)
        for minutes, offset in ((-3, 0), (-1, 2), (-20, 1), (24 * 60 + 2, 0), (24 * 60 + 5, -5)):
            p = self.payment(day0 + dt.timedelta(minutes=minutes), offset=offset, status="succeeded")
            true_day = (day0 + dt.timedelta(minutes=minutes)).date().isoformat()
            self.key["other_day"][p["payment_id"]] = true_day
        for minutes, offset in ((5, -2), (24 * 60 - 4, 2)):  # inside the day in UTC, but the local date shown differs
            p = self.payment(day0 + dt.timedelta(minutes=minutes), offset=offset, status="succeeded")
            self.note("bait", "local_date_differs_utc_inside_day", [p["payment_id"]], f"belongs to {self.day} (UTC)")

    def defects(self):
        planted = {i for g in ("fraud", "bait") for d in self.key[g].values() for i in d["ids"]} | set(self.key["other_day"])
        refunded = {p["original_payment_id"] for p in self.rows if p["type"] == "refund"}
        # each fault goes to a different, ordinary payment (not fraud, look-alike, other-day, or refunded row)
        pool = [p for p in self.rows if p["type"] == "payment" and p["payment_id"] not in planted | refunded]
        self.r.shuffle(pool)

        def pick(k):
            return [pool.pop() for _ in range(k)]

        dups = pick(len(self.rows) // 200)
        self.rows.extend(dict(p) for p in dups)
        self.note("defects", "exact_duplicate", [p["payment_id"] for p in dups], "keep one copy, reject the others as duplicate")
        for p in pick(5):
            self.rows.append({**p, "amount": self.money(77.77, p["currency"])})
            self.note("defects", "conflicting_duplicate", [p["payment_id"]], "same id, different content: reject every row with this id")
        for p in pick(5):
            p["currency"] = "EUX"
            self.note("defects", "unknown_currency", [p["payment_id"]], "reject")
        for p in pick(5):
            p["currency"], p["amount"] = "JPY", "1250.50"
            self.note("defects", "too_many_decimals", [p["payment_id"]], "reject (JPY has no decimals)")
        for p in pick(5):
            p["currency"], p["amount"] = "EUR", "12.505"
            self.note("defects", "too_many_decimals", [p["payment_id"]], "reject (EUR has 2 decimals)")
        for p in pick(5):
            p["amount"] = "-" + p["amount"]
            self.note("defects", "negative_amount", [p["payment_id"]], "reject")
        for p in pick(5):
            p["card_id"] = ""
            self.note("defects", "missing_card", [p["payment_id"]], "reject")
        for _ in range(3):
            p = self.payment(self.moment(), status="succeeded")
            p.update(type="refund", original_payment_id="pay_000000000000")
            self.note("defects", "refund_of_unknown_payment", [p["payment_id"]], "reject")
        originals = [p for p in pool if p["status"] == "succeeded" and p["currency"] == "EUR"][:2]
        for orig in originals:
            pool.remove(orig)
            p = self.payment(self.moment(), status="succeeded", currency="EUR")
            p.update(type="refund", original_payment_id=orig["payment_id"], amount=str(Decimal(orig["amount"]) + 10),
                     card_id=orig["card_id"], card_country=orig["card_country"], merchant_id=orig["merchant_id"])
            self.note("defects", "refund_larger_than_payment", [p["payment_id"]], "reject")

    # ---------- settlement ----------
    def settlement(self):
        """What the bank settles: succeeded, valid rows of this UTC day, plus planted differences."""
        # rows the pipeline must reject; an exact duplicate is still one real payment, so the bank settles it once
        bad = {i for n, d in self.key["defects"].items() if n != "exact_duplicate" for i in d["ids"]}
        seen, out = set(), []
        for p in self.rows:
            pid = p["payment_id"]
            if pid in seen or pid in bad or pid in self.key["other_day"] or p["status"] != "succeeded":
                continue
            seen.add(pid)
            gross = int(Decimal(p["amount"]).scaleb(EXPONENT[p["currency"]]))
            if p["type"] == "refund":
                gross, fee = -gross, 0
            else:
                fee = int((Decimal(gross) * Decimal("0.014")).quantize(Decimal(1), ROUND_HALF_EVEN)) + 25
            out.append({"bank_ref": f"BNK{len(out) + 1:08d}", "payment_id": pid, "currency": p["currency"],
                        "gross_minor": gross, "fee_minor": fee, "net_minor": gross - fee})
        settled = [s for s in out if s["gross_minor"] > 0]
        missing = self.r.sample(settled, 10)
        out = [s for s in out if s not in missing]
        self.note("defects", "not_settled_by_bank", [s["payment_id"] for s in missing], "reconciliation break: missing in bank")
        for s in self.r.sample([s for s in out if s["gross_minor"] > 0], 5):
            s["gross_minor"] -= 1
            s["net_minor"] -= 1
            self.note("defects", "bank_amount_off_by_one", [s["payment_id"]], "reconciliation break: amount differs")
        for _ in range(3):
            pid = self.new_id()
            out.append({"bank_ref": f"BNK{len(out) + 1:08d}", "payment_id": pid, "currency": "EUR",
                        "gross_minor": 4200, "fee_minor": 84, "net_minor": 4116})
            self.note("defects", "settled_but_unknown", [pid], "reconciliation break: missing in our data")
        failed = [p for p in self.rows if p["status"] == "failed" and p["payment_id"] not in bad][:2]
        for p in failed:
            gross = int(Decimal(p["amount"]).scaleb(EXPONENT[p["currency"]]))
            out.append({"bank_ref": f"BNK{len(out) + 1:08d}", "payment_id": p["payment_id"], "currency": p["currency"],
                        "gross_minor": gross, "fee_minor": 25, "net_minor": gross - 25})
        self.note("defects", "settled_but_failed", [p["payment_id"] for p in failed], "reconciliation break: bank settled a failed payment")
        return out


def write(day, payments, seed, out_dir=None):
    d = Day(day, seed)
    d.build(payments)
    settlement = d.settlement()
    out = pathlib.Path(out_dir) if out_dir else ROOT / "data" / "raw" / day
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "payments.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(d.rows)
    with open(out / "settlement.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, ["bank_ref", "payment_id", "currency", "gross_minor", "fee_minor", "net_minor"])
        w.writeheader()
        w.writerows(settlement)
    with open(out / "fx_rates.csv", "w", newline="", encoding="utf-8") as f:
        f.write("currency,eur_per_unit\n" + "".join(f"{c},{r}\n" for c, r in EUR_PER_UNIT.items()))
    (out / "answer_key.json").write_text(json.dumps(d.key, indent=1), encoding="utf-8")
    return out, len(d.rows), len(settlement)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", default="2026-12-07")
    ap.add_argument("--payments", type=int, default=20000)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out")
    a = ap.parse_args()
    out, n, s = write(a.day, a.payments, a.seed, a.out)
    print(f"{out}: {n} payment rows, {s} settlement rows")
