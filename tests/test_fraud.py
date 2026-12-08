"""Phase 5: fraud rules. Rules C15 to C17 of docs/data_contract.md.
Two kinds of check:
- Does each rule do what the contract says? Compared with an independent Python version of the rule (test oracle).
- Is the rule useful? Compared with the answer key: planted fraud caught (recall) and alarms that are real (precision).
"""
import datetime as dt
from collections import defaultdict

import pytest

from tests.conftest import DAY, payment, rows

TEN_MIN, HOUR = dt.timedelta(minutes=10), dt.timedelta(hours=1)


def windows(events, span, enough):
    """Ids of all events that sit in some window [t, t + span] (inclusive) holding a qualifying group."""
    flagged = set()
    events = sorted(events, key=lambda e: e["created_at_utc"])
    for i, first in enumerate(events):
        group = [e for e in events[i:] if e["created_at_utc"] - first["created_at_utc"] <= span]
        if enough(group):
            flagged |= {e["payment_id"] for e in group}
    return flagged


def oracle(clean):
    by_card, tiny = defaultdict(list), defaultdict(list)
    for p in clean:
        if p["type"] == "payment":
            by_card[p["card_id"]].append(p)
            if p["amount_eur_cents"] < 100:
                tiny[p["card_id"]].append(p)
    r1 = set().union(*(windows(ev, TEN_MIN, lambda g: len(g) >= 5) for ev in by_card.values()))
    r2 = {p["payment_id"] for p in clean if p["type"] == "payment" and p["card_country"] != p["ip_country"] and p["amount_eur_cents"] >= 50000}
    r3 = set().union(*(windows(ev, HOUR, lambda g: len(g) >= 3 and len({e["merchant_id"] for e in g}) >= 2) for ev in tiny.values()))
    return {"R1 velocity": r1, "R2 country mismatch": r2, "R3 card testing": r3}


@pytest.fixture(scope="module")
def flags(con):
    out = defaultdict(set)
    for r in rows(con, "SELECT payment_id, rule FROM fraud_flags WHERE day = ?", DAY):
        out[r["rule"]].add(r["payment_id"])
    return out


@pytest.fixture(scope="module")
def expected(con):
    return oracle(rows(con, "SELECT * FROM clean_payments WHERE day = ?", DAY))


G1 = pytest.mark.xfail(strict=True, reason="P7: R1 and R3 flag only the payments from the 5th (3rd) onwards in a burst, "
                                          "not the whole burst (contract C15, C17, gap G1)")


@pytest.mark.parametrize("rule", [pytest.param("R1 velocity", marks=G1), "R2 country mismatch", pytest.param("R3 card testing", marks=G1)])
def test_rule_flags_exactly_what_the_contract_says(rule, flags, expected):
    assert flags[rule] == expected[rule], {"missed": sorted(expected[rule] - flags[rule])[:5], "extra": sorted(flags[rule] - expected[rule])[:5],
                                           "counts": (len(flags[rule]), len(expected[rule]))}


@pytest.mark.parametrize("rule", ["R1 velocity", "R3 card testing"])
def test_rule_never_flags_a_payment_the_contract_would_not(rule, flags, expected):
    """Whatever P7 misses, nothing outside the contract's set is flagged."""
    assert flags[rule] <= expected[rule], sorted(flags[rule] - expected[rule])[:5]


# ---------- usefulness against the planted truth ----------

PATTERN_RULE = {"velocity": "R1 velocity", "country_mismatch": "R2 country mismatch", "card_testing": "R3 card testing"}


@pytest.mark.parametrize("pattern", [pytest.param("velocity", marks=G1), "country_mismatch", pytest.param("card_testing", marks=G1)])
def test_every_planted_fraud_payment_is_flagged(pattern, key, flags):
    ids = set(key["fraud"][pattern]["ids"])
    missed = ids - flags[PATTERN_RULE[pattern]]
    assert not missed, f"{len(missed)} of {len(ids)} missed"


@pytest.mark.parametrize("pattern", list(PATTERN_RULE))
def test_every_planted_fraud_card_gets_at_least_one_flag(pattern, key, con, flags):
    """What a fraud team needs at minimum: the card shows up."""
    ids = key["fraud"][pattern]["ids"]
    cards = defaultdict(set)
    for r in rows(con, "SELECT payment_id, card_id FROM clean_payments WHERE payment_id IN (SELECT unnest(?))", ids):
        cards[r["card_id"]].add(r["payment_id"])
    unflagged = [c for c, p in cards.items() if not p & flags[PATTERN_RULE[pattern]]]
    assert not unflagged


@pytest.mark.parametrize("bait,rule,should_flag", [
    ("four_in_ten_minutes", "R1 velocity", False), ("five_in_thirty_minutes", "R1 velocity", False),
    ("mismatch_just_under_500", "R2 country mismatch", False), ("mismatch_exactly_500", "R2 country mismatch", True),
    ("big_amount_same_country", "R2 country mismatch", False), ("tiny_payments_one_merchant", "R3 card testing", False)])
def test_look_alike_is_treated_as_the_contract_says(bait, rule, should_flag, key, flags):
    ids = set(key["bait"][bait]["ids"])
    hit = ids & flags[rule]
    assert (hit == ids) if should_flag else not hit, sorted(hit)


def test_report_precision_and_recall(key, flags, con, record_property):
    """Not a pass/fail on a target: records how useful the rules are, for the report."""
    fraud = {i for d in key["fraud"].values() for i in d["ids"]}
    flagged = set().union(*flags.values())
    caught = fraud & flagged
    stats = {"fraud_payments": len(fraud), "flagged": len(flagged), "caught": len(caught),
             "recall": round(len(caught) / len(fraud), 3), "precision": round(len(caught) / len(flagged), 3) if flagged else None}
    record_property("fraud_stats", stats)
    print(stats)
    assert stats["flagged"] > 0


# ---------- handmade: limits (gap G3: inclusive) and failed attempts (G2) ----------

def burst(card, minutes, amount="20.00", merchants=None, status="succeeded"):
    return [payment(f"pay_{card[-2:]}{i:010d}", created_at=(dt.datetime(2026, 12, 7, 9, 0, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=m)).isoformat().replace("+00:00", "Z"),
                    amount=amount, card=card, merchant=(merchants[i % len(merchants)] if merchants else "mer_0001"), status=status)
            for i, m in enumerate(minutes)]


def test_g3_five_payments_exactly_ten_minutes_apart_are_flagged(run_files):
    con = run_files(burst("card_00000000a1", [0, 2, 5, 8, 10]))
    assert rows(con, "SELECT count(*) AS n FROM fraud_flags WHERE rule = 'R1 velocity'")[0]["n"] >= 1


def test_g3_five_payments_ten_minutes_and_one_second_apart_are_not_flagged(run_files):
    p = burst("card_00000000a2", [0, 2, 5, 8, 10])
    p[-1]["created_at"] = "2026-12-07T09:10:01Z"
    con = run_files(p)
    assert rows(con, "SELECT count(*) AS n FROM fraud_flags") == [{"n": 0}]


def test_g2_failed_attempts_count_for_velocity(run_files):
    con = run_files(burst("card_00000000a3", [0, 1, 2, 3, 4], status="failed"))
    assert rows(con, "SELECT count(*) AS n FROM fraud_flags WHERE rule = 'R1 velocity'")[0]["n"] >= 1


def test_g3_card_testing_exactly_one_hour_is_flagged(run_files):
    con = run_files(burst("card_00000000a4", [0, 30, 60], amount="0.50", merchants=["mer_0001", "mer_0002"]))
    assert rows(con, "SELECT count(*) AS n FROM fraud_flags WHERE rule = 'R3 card testing'")[0]["n"] >= 1


def test_r3_uses_the_euro_value_not_the_raw_amount(run_files):
    """0.50 KWD is about 1.49 EUR: not a tiny payment, even though the number is under 1."""
    p = burst("card_00000000a5", [0, 10, 20], amount="0.500", merchants=["mer_0001", "mer_0002"])
    for r in p:
        r["currency"] = "KWD"
    con = run_files(p)
    assert rows(con, "SELECT count(*) AS n FROM fraud_flags") == [{"n": 0}]
