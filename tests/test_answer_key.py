"""Checks the test data itself, before trusting it: a wrong answer key would make every later test wrong."""
import csv
import json
import pathlib
from collections import Counter

import pytest

DAY = pathlib.Path(__file__).resolve().parent.parent / "data" / "raw" / "2026-12-07"


@pytest.fixture(scope="module")
def key():
    return json.loads((DAY / "answer_key.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def rows():
    with open(DAY / "payments.csv", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def ids(key, group):
    return [i for d in key[group].values() for i in d["ids"]]


def test_each_planted_fault_is_on_its_own_row(key):
    """A row with two faults could be rejected for either reason; the key would be ambiguous."""
    faults = [i for name, d in key["defects"].items() for i in d["ids"] if name not in ("settled_but_unknown",)]
    assert len(faults) == len(set(faults)), [i for i, n in Counter(faults).items() if n > 1]


def test_faults_never_touch_fraud_or_look_alike_rows(key):
    payment_faults = {i for n, d in key["defects"].items() if n not in ("not_settled_by_bank", "bank_amount_off_by_one",
                      "settled_but_unknown", "settled_but_failed") for i in d["ids"]}
    assert not payment_faults & set(ids(key, "fraud") + ids(key, "bait"))


def test_exact_duplicates_really_are_identical(key, rows):
    by_id = {}
    for r in rows:
        by_id.setdefault(r["payment_id"], []).append(r)
    for pid in key["defects"]["exact_duplicate"]["ids"]:
        copies = by_id[pid]
        assert len(copies) == 2 and copies[0] == copies[1], pid


def test_conflicting_duplicates_really_differ(key, rows):
    for pid in key["defects"]["conflicting_duplicate"]["ids"]:
        copies = [r for r in rows if r["payment_id"] == pid]
        assert len(copies) == 2 and copies[0] != copies[1], pid


def test_every_planted_id_is_in_the_files(key, rows):
    in_payments = {r["payment_id"] for r in rows}
    with open(DAY / "settlement.csv", encoding="utf-8") as f:
        in_settlement = {r["payment_id"] for r in csv.DictReader(f)}
    for name, d in key["defects"].items():
        where = in_settlement if name == "settled_but_unknown" else in_payments
        assert set(d["ids"]) <= where, name
    assert set(ids(key, "fraud") + ids(key, "bait")) <= in_payments


def test_same_seed_gives_the_same_files(tmp_path):
    import sys
    sys.path.insert(0, str(DAY.parent.parent.parent))
    from gen import generate
    generate.write("2026-12-07", 20000, 7, tmp_path)
    for name in ("payments.csv", "settlement.csv", "answer_key.json"):
        assert (tmp_path / name).read_bytes() == (DAY / name).read_bytes(), name
