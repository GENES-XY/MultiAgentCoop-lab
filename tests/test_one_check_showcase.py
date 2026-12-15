"""Offline consistency checks, also runnable without the original private logs."""
from itertools import combinations
import json

import pytest

from scripts.build_one_check_showcase import DEST, REPLICA, build, read_csv


@pytest.fixture(scope="module")
def exhibit():
    return json.loads(DEST.read_bytes())


def test_replay_all_choices(exhibit):
    cases = exhibit["cases"]
    assert len(cases) == len({r["key"] for r in cases}) == 311
    assert sum(r["high"] for r in cases) == 133
    for case in cases:
        prior, cols, hold = case["prior"], case["cols"], case["hold"]
        assert len(prior) == 16 and prior[case["parent"]] == max(prior)
        assert {c["slot"] for c in cols}.isdisjoint(hold)
        assert len(cols) == (len(cols) + len(hold)) // 2
        for c in cols:
            assert len(c["visible"]) == 16 and len(c["checked"]) == len(hold)
            assert c["disagreement"] == sum(a != b and min(a, b) >= 0
                                            for a, b in combinations(c["visible"], 2))
            assert c["choice"] == max(range(16), key=lambda i: (
                i in c["matches"], prior[i], i == case["parent"], -i))
            if c["status"] != "ok":
                assert not c["matches"] and not c["correct"] and c["choice"] == case["parent"]
        best = max(cols, key=lambda c: c["disagreement"])
        assert best["slot"] == case["selected"] and best["passed"] == case["diverse_ok"]
        assert case["random_ok"] == sum(c["passed"] for c in cols) / len(cols)


def test_featured_and_summary(exhibit):
    win, loss = exhibit["cases"][:2]
    assert (win["key"], win["random_ok"], win["selected"]) == ("6.13", 0.25, 5)
    assert win["diverse_ok"] and not win["parent_ok"]
    assert (loss["key"], loss["random_ok"], loss["selected"]) == ("9.4", 0.75, 4)
    assert not loss["diverse_ok"] and set(loss["cols"][-1]["checked"]) == {"timeout"}
    groups = exhibit["summary"]
    assert [(g["id"], g["n"], round(g["delta"], 2)) for g in groups] == [
        ("pilot", 200, 2.34), ("all", 311, 1.14), ("high", 133, 0.60), ("small", 178, 1.54)]
    assert groups[1]["splits"] == 21128
    for group in groups:
        assert group["delta"] == pytest.approx(100 * (group["win"] - group["loss"]) / group["n"])
        for row in [group] + ([group["matched"]] if "matched" in group else []):
            assert row["lo"] < row["delta"] < row["hi"]
            assert row["delta"] == pytest.approx(100 * (row["win"] - row["loss"]) / group["n"])
            assert row["delta"] == pytest.approx(100 * (row["diverse"] - row["random"]))


@pytest.mark.skipif(not (REPLICA / "splits.csv").exists(), reason="Original experiment archive not installed")
def test_against_sealed_records(exhibit):
    assert build() == exhibit
    splits = {(r["key"], r["visible"]): r for r in read_csv(REPLICA / "splits.csv")}
    for case in exhibit["cases"]:
        r = splits[case["key"], " ".join(str(c["slot"]) for c in case["cols"])]
        assert case["hold"] == list(map(int, r["hold"].split()))
        assert case["selected"] == int(r["selected"])
        assert case["new_ok"] == int(r["new_ok"])
        assert case["random_ok"] == pytest.approx(float(r["random_ok"]))
        assert [c["choice"] for c in case["cols"]] == list(map(int, r["choices"].split()))
        for c in case["cols"]:
            assert c["passed"] == int(r["mask"][c["choice"]])
