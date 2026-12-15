"""Offline one-check selection, including independent replay of all held-out splits."""
import gzip
import hashlib
import json

import pytest

from coop_lab import plugins
from coop_lab.workbench import selector
from scripts.build_selector_data import ARCHIVE, WORKBENCH, build

LARGEST = selector.EXAMPLE.replace("disagreement", "size")


def test_public_inputs_and_curated_replay(monkeypatch):
    received = []
    original = selector._choose

    def capture(function, inputs):
        received.append(inputs)
        return original(function, inputs)

    monkeypatch.setattr(selector, "_choose", capture)
    solved = selector.preview(selector.EXAMPLE, "6.13")
    assert received == [solved["inputs"]]
    assert [i["id"] for i in received[0]] == [0, 1, 2, 5]
    assert all(set(i) == {"id", "size", "disagreement", "visible"} for i in received[0])
    assert all(len(i["visible"]) == 16 for i in received[0])
    assert (solved["selected"], solved["choice"], solved["passed"]) == (5, 1, True)
    assert solved["random_ok"] == 0.25 and not solved["parent_ok"]
    assert solved["hold"] == [3, 4, 6, 7]
    assert selector.preview(selector.EXAMPLE, "6.13", solved["split"]) == solved
    assert selector.preview(selector.EXAMPLE, "6.13", 0)["split"] == 0
    lost = selector.preview(selector.EXAMPLE, "9.4")
    assert lost["selected"] == 4 and set(lost["checked"]) == {"timeout"}
    assert not lost["passed"] and selector.preview(LARGEST, "9.4")["passed"]


@pytest.mark.parametrize("value", ["True", "None", "999", "inputs[0]", "inputs[0]['choice']",
                                    "inputs[0]['passed']", "packet", "inputs[0]['status']"])
def test_reject_illegal_or_unavailable_choices(value):
    with pytest.raises(ValueError, match="6.13"):
        selector.preview(f"def select_test(inputs):\n    return {value}")


@pytest.mark.parametrize("source", [plugins.EXAMPLE, "def select_test(inputs):\n    inputs.append(2)",
                                    "def select_test(inputs):\n    return len(inputs) * 2",
                                    "def select_test(inputs):\n    import statistics",
                                    "def select_test(inputs):\n    while True:\n        pass"])
def test_bounded_parser(source):
    with pytest.raises(ValueError):
        selector.parse(source)


def test_contracts_and_worker_boundary():
    plugins.parse(plugins.EXAMPLE)
    with pytest.raises(plugins.PluginError):
        plugins.parse(selector.EXAMPLE)
    for slot in (True, -1, 70, "2"):
        with pytest.raises(ValueError):
            selector.preview(selector.EXAMPLE, "6.13", slot)
    source = "def select_test(inputs):\n" + "".join(
        "    " * i + "for x in inputs:\n" for i in range(1, 9)) + "    " * 9 + "a = 1\n    return 0"
    with pytest.raises(ValueError, match="instruction limit"):
        selector.preview(source)
    calls = []

    def pause(phase):
        calls.append(phase)
        if len(calls) == 2:
            raise InterruptedError

    with pytest.raises(InterruptedError):
        selector.evaluate(selector.EXAMPLE, pause)
    assert calls == ["execute", "execute"]


def test_replica_full_paired_estimates():
    observed = json.loads((WORKBENCH / "static/one-check.json").read_bytes())
    matched = next(r["matched"] for r in observed["summary"] if r["id"] == "all")
    report = selector.evaluate(selector.EXAMPLE)
    assert (report["n"], report["splits"]) == (311, 21128)
    assert report["cost"] == pytest.approx(1.524504) and report["api_cny"] == 0
    assert report["fingerprint"] == selector.fingerprint()
    assert report["source_hash"] == hashlib.sha256(selector.EXAMPLE.encode()).hexdigest()
    assert report["data_hash"] == hashlib.sha256(selector.DATA.read_bytes()).hexdigest()
    methods = report["methods"]
    for name in ("parent", "diverse", "random"):
        assert methods[name]["rate"] == pytest.approx(matched[name])
    assert methods["custom"] == methods["diverse"]
    assert methods["largest"]["seconds"] > methods["random"]["seconds"] > methods["diverse"]["seconds"] > 0
    assert methods["parent"]["seconds"] == 0
    gaps = report["comparisons"]
    assert gaps["diverse"]["changes"] == 0
    assert gaps["random"]["changes"] == pytest.approx(15808 + 1/3)
    for field in ("delta", "lo", "hi", "win", "loss"):
        assert gaps["random"][field] == pytest.approx(matched[field])
    assert [round(gaps["largest"][k], 5) for k in ("delta", "lo", "hi")] == [0.30317, -1.02894, 1.61231]
    for contrast in gaps.values():
        assert contrast["delta"] == pytest.approx((contrast["win"] - contrast["loss"]) * 100 / 311)
    assert sum(c["splits"] for c in report["cases"]) == 21128
    assert sum(c["high"] for c in report["cases"]) == 133
    for case in report["cases"]:
        assert all(0 <= i < case["splits"] for i in case["examples"].values())


@pytest.mark.skipif(not (ARCHIVE / "truth.json.gz").exists(), reason="Original archive not installed")
def test_projected_replay_matches_frozen_archive():
    assert build() == json.loads(gzip.decompress(selector.DATA.read_bytes()))
