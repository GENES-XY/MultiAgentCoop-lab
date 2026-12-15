"""Offline checks covering upload, preview, freezing, execution and replay."""
import json
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from coop_lab.workbench import selector, studio
from coop_lab.workbench.server import make_server
from coop_lab.workbench.state import State
from coop_lab.workbench.worker import run_worker
from pilot.config import digest


SCRIPT = 'def organize(packet):\n    return {"instruction":"先看另一种方案", "evidence_ids":["E1"]}'


@pytest.fixture
def api(tmp_path):
    server = make_server(tmp_path, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = f"http://127.0.0.1:{server.server_port}/api/"
    try:
        with urlopen(root + "state") as response:
            token = json.load(response)["csrf"]

        def send(route, body=None):
            headers = {"Content-Type": "application/json", "X-Lab-Token": token}
            data = None if body is None else json.dumps(body).encode()
            with urlopen(Request(root + route, data, headers)) as response:
                return json.load(response)
        yield send
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def complete(tmp_path, api, job):
    assert job["phase"] == "frozen" and not job["spec"]["live"]
    State(tmp_path).control(job["id"], "start")
    run_worker(tmp_path, once=True, target=job["id"])
    result = api("job?id=" + job["id"])
    assert result["job"]["execution_status"] == "succeeded", result["job"]["error"]
    assert result["report"]["api_cny"] == 0
    return result["report"]


@pytest.mark.parametrize("domain", ["shop", "rts", "cli"])
def test_debugger_all_masks_and_public_inputs(domain):
    for mask in ("full", "no_condition", "no_result"):
        check = studio.preview(dict(domain=domain, kind="python", source=SCRIPT, mask=mask))
        assert check["passed"] and len(check["checks"]) == 3
        packet = check["packet"]
        assert not {"audit", "alternatives", "preference"} & packet.keys()
        for item in packet["evidence"]:
            assert (item["result"] is None) == (mask == "no_result")
            assert (item["condition"] is None) == (mask == "no_condition")
        plugin, free = (check["runs"][k] for k in ("plugin", "free"))
        assert plugin["facts_hash"] == free["facts_hash"] == digest(packet)
        assert plugin["influence"]["selected"] == ["E1"]
        assert "preference" not in free and plugin["input"]["message"] == plugin["message"]


def test_invalid_plugin_cannot_persist_or_freeze(api):
    script = SCRIPT.replace("return", 'duration = packet["evidence"][0]["result"]["makespan"]\n    return')
    body = dict(domain="shop", kind="python", source=script, name="缺失结果", mask="no_result")
    check = api("studio-preview", body)
    assert not check["passed"] and "runs" not in check
    assert [r["mask"] for r in check["checks"] if not r["passed"]] == ["no_result"]
    with pytest.raises(HTTPError) as err:
        api("studio-version", body)
    assert err.value.code == 400
    assert api("state")["versions"] == []
    legacy = api("strategies", {k: body[k] for k in ("name", "kind", "source")})
    with pytest.raises(HTTPError) as err:
        api("study", dict(domain="shop", receiver="fixture", strategy=legacy["id"]))
    assert err.value.code == 400
    assert not api("state")["jobs"]


def test_versioned_rts_preview_matches_sample_run(tmp_path, api):
    body = dict(domain="rts", kind="python", source=SCRIPT, name="第二条")
    check = api("studio-preview", body)
    v1 = api("studio-version", body)
    assert v1["receipt"]["hash"] == digest(check)
    assert v1 == api("studio-version", body)
    v2 = api("studio-version", dict(body, parent=v1["id"], source=SCRIPT.replace("E1", "E0")))
    assert v2["parent"] == v1["id"] and v2["strategy"]["id"] != v1["strategy"]["id"]
    assert api("state")["versions"] == [v1, v2]
    with pytest.raises(HTTPError):
        api("studio-version", dict(body, domain="shop", parent=v1["id"]))
    params = dict(domain="rts", sample=True, receiver="fixture", strategy=v1["strategy"]["id"])
    with pytest.raises(HTTPError):
        api("study", dict(params, version=v2["id"]))
    job = api("study", dict(params, version=v1["id"]))
    report = complete(tmp_path, api, job)
    assert report["manifest"]["sender"] == v1["strategy"]
    assert report["manifest"]["strategy_version"] == v1["id"]
    assert len(report["rows"]) * 7 == job["spec"]["estimate"]["episodes"]
    row = report["rows"][0]
    assert row["case"] == check["case"]
    for k, expected in check["runs"].items():
        arm = row["arms"]["full/" + k]
        for field in ("sender_facts", "influence", "message", "action", "score"):
            assert arm[field] == expected[field]


def test_selection_preview_and_frozen_replay(tmp_path, api):
    body = dict(domain="selector", kind="python", source=selector.EXAMPLE, name="分歧优先", key="6.13", slot=0)
    result = api("studio-preview", body)["result"]
    assert result["selected"] == result["diverse"]
    assert all(set(row) == {"id", "size", "disagreement", "visible"} for row in result["inputs"])
    with pytest.raises(HTTPError):
        api("studio-version", dict(body, source='def select_test(inputs):\n    return inputs[0]["passed"]'))
    version = api("studio-version", body)
    assert not api("state")["versions"][0]["strategy"]["id"].startswith("user-")
    job = api("selector-freeze", dict(version=version["id"]))
    params = dict(job=job["id"], key=body["key"], slot=0)
    with pytest.raises(HTTPError):
        api("selector-replay", params)
    report = complete(tmp_path, api, job)
    assert report["manifest"]["version"] == version["id"]
    assert report["splits"] == job["spec"]["estimate"]["episodes"]
    assert report["methods"]["custom"] == report["methods"]["diverse"]
    assert report["comparisons"]["diverse"]["changes"] == 0
    assert api("selector-replay", params) == result
    with pytest.raises(HTTPError):
        api("selector-replay", dict(params, slot=-1))
    alt = api("studio-version", dict(body, source=selector.EXAMPLE.replace("disagreement", "size"), name="最大输入"))
    other = api("selector-freeze", dict(version=alt["id"]))
    result = complete(tmp_path, api, other)
    both = api("version-comparison", dict(left=job["id"], right=other["id"]))
    assert both["count"] == both["roots"] == 311
    assert both["delta"] == pytest.approx(result["comparisons"]["diverse"]["delta"])
    assert "size" in both["diff"]
    assert both["ci"] == pytest.approx([result["comparisons"]["diverse"][k] for k in ("lo", "hi")])


@pytest.mark.parametrize("domain", studio.EXAMPLES)
def test_scene_examples(api, domain):
    body = dict(domain=domain, kind="python", source=studio.EXAMPLES[domain])
    check = api("studio-preview", body)
    assert check["passed"] and check["runs"]["plugin"]["influence"]["selected"]
    if domain == "cli":
        assert check["runs"]["plugin"]["score"] > check["runs"]["free"]["score"]


def test_match_study_versions_and_reject_different_design(tmp_path, api):
    def run(evidence, roots=2):
        source = SCRIPT.replace("E1", evidence)
        v = api("studio-version", dict(domain="shop", kind="python", source=source, name=evidence))
        j = api("study", dict(domain="shop", roots=roots, receiver="fixture", strategy=v["strategy"]["id"]))
        complete(tmp_path, api, j)
        return j["id"]

    first, second = run("E1"), run("E0")
    both = api("version-comparison", dict(left=first, right=second))
    assert both["roots"] == both["count"] == 2 and both["ci"] is None
    assert both["left"] == "E1" and both["right"] == "E0"
    assert both["delta"] == sum(r["delta"] for r in both["rows"]) / 2
    other = run("E0", 1)
    for key in [first, other]:
        with pytest.raises(HTTPError) as err:
            api("version-comparison", dict(left=first, right=key))
        assert err.value.code == 400
