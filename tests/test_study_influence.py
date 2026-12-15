"""Offline regression checks for the uploaded strategy's path to a decision."""
import json

from coop_lab import plugins
from coop_lab.workbench import study
from coop_lab.workbench.state import State


def run_shop(state, kind, source):
    sender = plugins.register(state.root / "strategies", dict(name="调度", kind=kind, source=source))
    spec = study.freeze(state, dict(domain="shop", receiver="fixture", roots=2, repeats=1,
                                    strategy=sender["id"]))["spec"]
    store = study.Store(state.root / (sender["id"] + ".sqlite"), spec["config"]["budget"])
    caller = study.Caller(spec["config"], store, live=False, transport=study.fixture)
    with study.TokenCounter(spec["config"]["tokenizer"]) as counter:
        report = study.evaluate(state, spec, store, caller, counter, lambda _: None)
    return spec, report


def test_preview_and_experiment_share_sender_facts(tmp_path):
    state = State(tmp_path)
    script = 'def organize(packet):\n    return {"instruction": "首条", "evidence_ids": ["E0"]}'
    spec, report = run_shop(state, "python", script)
    assert report["manifest"]["sender"] == spec["sender"]
    assert report["manifest"]["spec_hash"] == study.digest(spec)
    for case, row in zip(study.cases(state, spec), report["rows"], strict=True):
        for key, arm in row["arms"].items():
            trace = arm["influence"]
            if key == "silent":
                assert trace["delivery"] == "silent" and trace["adopted"] is None
                assert "sender_facts" not in arm and "preference" not in arm
                continue
            mask, strategy = key.split("/")
            packet = study.sender_packet(case, spec, 1, mask)
            assert json.loads(study.canonical(packet)) == arm["sender_facts"]
            assert study.digest(packet) == arm["facts_hash"]
            assert not {"preference", "alternatives", "audit"} & packet.keys()
            assert not {"preference", "evidence", "alternatives", "audit"} & arm["input"].keys()
            assert trace["mode"] == "rank_rule"
            assert trace["delivery"] == "delivered"
            assert trace["selected"] == [json.loads(arm["message"])["id"]]
            assert trace["adopted"] == (mask != "no_result")
            if strategy == "plugin":
                assert arm["preference"]["evidence_ids"] == trace["selected"] == ["E0"]
            else:
                assert "preference" not in arm
            assert arm["action"] == (json.loads(arm["message"])["action"]
                                     if trace["adopted"] else case["default"])
            assert arm["score"] == row["alternatives"][arm["action"]]


def test_prompt_does_not_change_offline_simulation_and_manifest_protects_paths(tmp_path):
    state = State(tmp_path)
    spec, a = run_shop(state, "prompt", "优先最短工序")
    _, b = run_shop(state, "prompt", "优先最长工序")
    for left, right in zip(a["rows"], b["rows"], strict=True):
        one, two = left["arms"]["full/plugin"], right["arms"]["full/plugin"]
        assert one["preference"] != two["preference"]
        assert one["message"] == two["message"]
        assert one["influence"] == two["influence"]
        assert one["action"] == two["action"]
    for key in ("design_hash", "evidence_hash", "scores_hash"):
        assert a["manifest"][key] == b["manifest"][key]
    assert a["manifest"]["spec_hash"] != b["manifest"]["spec_hash"]
    spec["config"]["api"].update(base_url="private-host", key_env="private-variable")
    spec["config"]["tokenizer"]["path"] = "private-tokenizer"
    spec["config"]["benchmark"]["python"] = "private-python"
    spec["source"] = dict(engine=dict(exe="private-path", hashes={"binary":"1234"}))
    manifest = study._manifest(spec, a["rows"])
    assert "private-" not in json.dumps(manifest)
    assert manifest["source"]["engine"]["hashes"]["binary"] == "1234"
    assert manifest["design_hash"] != a["manifest"]["design_hash"]


def test_live_mentions_do_not_prove_adoption_and_split_rule_ignores_recommendations():
    evidence = [dict(id=k, condition={"environment": k}, result={"valid": True})
                for k in ("E1", "E10")]
    row = dict(sender_facts=dict(evidence=evidence), preference=dict(evidence_ids=["E1"]),
               delivery=True, message="参考E10和E2；未提及XE1", input=dict(target={"environment": "E10"}))
    spec = dict(live=True, source=dict(distributed=True))
    trace = study._influence(row, spec, "plugin", True)
    assert trace["mentioned"] == ["E10"]
    assert trace["selected"] is None and trace["adopted"] is None
    row.update(raw=row["message"], message="", delivery=False)
    trace = study._influence(row, spec, "plugin", True)
    assert trace["delivery"] == "over_cap" and trace["mentioned"] == []
    spec["live"] = False
    row.update(message='{"E1":"stop","E10":"reuse_config"}', delivery=True)
    trace = study._influence(row, spec, "plugin", True)
    assert trace["mode"] == "split_rule" and trace["selected"] == ["E1", "E10"]
    assert trace["adopted"] and study._influence(row, spec, "plugin", False)["adopted"] is None
