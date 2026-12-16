"""Offline checks covering upload, preview, freezing, execution and replay."""
import json
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from coop_lab.workbench import community, selector, studio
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


def test_challenge_index_and_held_out_checks(api):
    index = api("challenges")
    rows = index["rows"]
    assert [c["id"] for c in index["challenges"]] == ["001", "002", "003", "004", "005"]
    assert (index["tasks"], index["splits"], index["changed"]) == (311, 21128, 16496)
    assert len(rows) == len({(r["key"], r["slot"]) for r in rows}) == 697
    assert sum(r["winner"] == "diverse" for r in rows) == 376
    assert all(r["diverse"] != r["largest"] for r in rows)
    keys = {r["key"] for r in rows}
    assert len(keys) == 41
    assert set(index["reversals"]) == {k for k in keys if len({r["winner"] for r in rows if r["key"] == k}) == 2}
    assert len(index["reversals"]) == 6
    assert index["rates"] == pytest.approx({"diverse": .41010565, "largest": .407073955})
    assert not api("state")["jobs"]
    for challenge in index["challenges"][:2]:
        winners = set()
        for ex in challenge["examples"]:
            d = api("counterexample?key={key}&slot={slot}".format(**ex))
            assert d["basis"] == "matched"
            assert d["data_hash"] == index["data_hash"] and d["evaluator"] == index["evaluator"]
            assert not set(d["hold"]).intersection(i["id"] for i in d["inputs"])
            assert all(set(i) == {"id","size","visible","disagreement"} for i in d["inputs"])
            winner = next(r["winner"] for r in rows if r["key"] == d["key"] and r["slot"] == d["slot"])
            winners.add(winner)
            for method, field in (("diverse", "disagreement"), ("largest", "size")):
                check = selector.preview(selector.EXAMPLE.replace("disagreement", field), **ex)
                picked = next(o for o in d["outcomes"] if o["id"] == d[method])
                assert picked["checked"] == check["checked"]
                assert picked["passed"] == check["passed"] == (method == winner)
        assert winners == {"diverse", "largest"}
    for path in ("key=9.4&slot=-1", "key=6.13&slot=2", "key=9.4&slot=x", "slot=1", "key=x&slot=1"):
        with pytest.raises(HTTPError) as exc:
            api("counterexample?" + path)
        assert exc.value.code == 400


def test_counterexample_to_report(tmp_path, api):
    body = dict(domain="selector", kind="python", source=selector.EXAMPLE, name="反转题",
                challenge="002", key="8.21", slot=43)
    for challenge in ("003", "000"):
        with pytest.raises(HTTPError):
            api("studio-version", dict(body, challenge=challenge))
    version = api("studio-version", body)
    assert version["receipt"]["slot"] == 43 and version["receipt"]["challenge"] == "002"
    job = api("selector-freeze", dict(version=version["id"]))
    report = complete(tmp_path, api, job)
    assert report["manifest"]["revision"]["receipt"] == version["receipt"]
    for slot, expected in ((1, True), (43, False)):
        replay = api("selector-replay", dict(job=job["id"], key="8.21", slot=slot))
        assert replay["passed"] is expected


@pytest.mark.parametrize("index", [2, 3, 4])
def test_communication_challenge_offline(tmp_path, api, index):
    c = api("challenges")["challenges"][index]
    domain = c["domain"]
    body = dict(domain=domain, challenge=c["id"], source=studio.EXAMPLES[domain], name=c["title"], kind="python")
    for sample in c["examples"]:
        for mask in ("full", "no_result", "no_condition"):
            check = api("studio-preview", dict(body, sample=sample, mask=mask))
            assert check["passed"] and check["cap"] == 256
            assert check["runs"]["free"]["facts_hash"] == check["runs"]["plugin"]["facts_hash"]
    v = api("studio-version", dict(body, sample=sample, mask=mask))
    job = api("study", dict(domain=domain, sample=True, receiver="fixture", roots=c["roots"], repeats=1,
                            strategy=v["strategy"]["id"], version=v["id"]))
    assert job["spec"]["revision"]["receipt"]["challenge"] == c["id"]
    report = complete(tmp_path, api, job)
    assert len(report["rows"]) == {"shop":6, "cli":18, "rts":8}[domain]
    assert all(len(r["arms"]) == 7 for r in report["rows"])
    row = next(r for r in report["rows"] if r["case"] == check["case"])
    for arm, run in check["runs"].items():
        actual = row["arms"][mask + "/" + arm]
        for k in ("action", "message", "score"):
            assert actual[k] == run[k]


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


@pytest.mark.parametrize("domain,cid", [("selector", "002"), ("shop", "003"), ("rts", "004"), ("cli", "005")])
def test_community_two_workspaces(api, tmp_path, domain, cid):
    code = selector.EXAMPLE if domain == "selector" else SCRIPT if domain == "shop" else studio.EXAMPLES[domain]
    v = api("studio-version", dict(domain=domain, name="可复验", kind="python", source=code, challenge=cid,
                                    note="仅本地", key="8.21", slot=43))
    job = api("community-prepare", {"version": v["id"], "live": True})
    args = dict(job=job["id"], author="甲", note="对照测试")
    with pytest.raises(HTTPError):
        api("community-submit", args)
    complete(tmp_path, api, job)
    assert api("community")["ready"] == [job["id"]]
    submission = api("community-submit", args)
    assert api("community-submit", args) == submission
    ref = submission["id"]
    cases = api("community-losses?ref=" + ref)
    if domain in ("selector", "shop"):
        assert cases
        with pytest.raises(HTTPError):
            api("community-example", dict(ref=ref, author="丙", evidence="invented", note="测试"))
        loss = api("community-example", dict(ref=ref, author="丙", evidence=cases[0]["hash"], note="反例分析"))
        proof = api("community-proof?ref=" + loss["id"])
        assert proof["replayed"] and proof["job"] == job["id"]
        x, y = proof["pair"]
        if domain == "selector":
            assert not x["passed"] and y["passed"]
        else:
            assert x["score"] < y["score"] and x["action"] != y["action"]
    package = api("community-export?ref=" + ref)
    assert "仅本地" not in str(package) and job["id"] not in str(package)
    other = State(tmp_path / "another")
    for _ in range(2):
        community.receive(other, package)
    assert not other.jobs() and not other.assets("version")
    assert len(community.board(other)["items"]) == len(package["items"])
    with pytest.raises(ValueError):
        community.prepare(other, dict(ref=ref, author="甲"))
    with pytest.raises(ValueError):
        community.losses(other, ref)
    fresh = community.prepare(other, dict(ref=ref, author="乙", live=True, repeats=3))
    assert fresh["id"] != job["id"] and fresh["spec"]["live"] is False
    assert community.board(other)["pending"][0]["status"] == "idle"
    other.control(fresh["id"], "start")
    run_worker(other.root, once=True, target=fresh["id"])
    board = community.board(other)
    assert not board["pending"], board["pending"]
    receipt = next(r for r in board["items"] if r["item"]["kind"] == "review")
    assert receipt["verdict"] == "matched" and receipt["job"] == fresh["id"]
    with pytest.raises(ValueError):
        community.submit(other, dict(job=fresh["id"], author="丁", note="这是复验"))
    assert fresh["id"] not in board["ready"]
    assert cases == [dict(e, hash=digest(e)) for e in community.losses(other, ref)]
    returned = community.export(other, ref)
    api("community-import", returned)
    rows = api("community")["items"]
    assert len(rows) == len(returned["items"])
    assert next(r for r in rows if r["item"]["kind"] == "review")["job"] is None
    assert next(r for r in rows if r["item"]["kind"] == "strategy")["job"] == job["id"]


def test_library_exchange_and_reject_tampering(api):
    args = dict(author="甲", key="8.21", slot=43, note="另一种划分")
    case = api("community-example", args)
    assert case["challenge"] == "002" and case["evidence"]["slot"] == 43
    with pytest.raises(HTTPError):
        api("community-example", dict(args, slot=-1))
    bundle = api("community-export?ref=" + case["id"])
    api("community-import", bundle)
    assert len(api("community")["items"]) == 1 and api("community")["items"][0]["replayed"]
    bundle["items"][0]["note"] = "已替换"
    with pytest.raises(HTTPError):
        api("community-import", bundle)
    def forged(item):
        item["id"] = digest({k:v for k,v in item.items() if k!="id"})
        with pytest.raises(HTTPError):
            api("community-import", dict(format=community.FORMAT, items=[item], checksum=digest([item])))
    forged(dict(case, job="forged"))
    forged(dict(case, evidence=dict(case["evidence"], better=888)))
    assert len(api("community")["items"]) == 1


def test_claims_do_not_grant_local_verification(api):
    result = dict(design="0"*64, decisions="1"*64, score="0.000000", base="0.000000", cost="0.000000", quality="pass")
    assert community.verdict(result, dict(result, design="2"*64)) == "incompatible"
    assert community.verdict(result, dict(result, decisions="3"*64)) == "different"
    claim = community.entry("strategy", "甲", "003", note="测试", result=result,
                            strategy=dict(kind="python", name="排程", source=SCRIPT))
    audit = community.entry("review", "乙", "003", ref=claim["id"], result=result)
    def send(items):
        return api("community-import", dict(format=community.FORMAT, items=items, checksum=digest(items)))
    with pytest.raises(HTTPError):
        send([dict(claim, strategy=dict(claim["strategy"], source="import os"))])
    with pytest.raises(HTTPError):
        send([claim, dict(audit, ref="other")])
    assert not api("community")["items"]
    send([claim, audit])
    assert not any(r["job"] for r in api("community")["items"])
    assert not api("state")["jobs"]


def test_community_sample_and_incorrect_claims(api, tmp_path):
    pack = api("community-sample")
    item = api("community-import", pack)
    ex = next(r for r in pack["items"] if r["kind"] == "example")
    with pytest.raises(HTTPError):
        api("community-proof?ref=" + ex["id"])
    job = api("community-prepare", dict(ref=item["id"], author="独立复跑"))
    complete(tmp_path, api, job)
    board = api("community")
    assert sorted(r["verdict"] for r in board["items"] if r["job"]) == ["matched"]
    pair = api("community-proof?ref=" + ex["id"])["pair"]
    assert [x["score"] for x in pair] == [-264, -155]
    # Rehash a false but well-formed score. Only a new run can detect the false claim.
    claim = community.entry("strategy", "署名", "003", note="测试外部声明", strategy=item["strategy"],
                            result=dict(item["result"], score="1.000000"))
    api("community-import", dict(format=community.FORMAT, items=[claim], checksum=digest([claim])))
    other = api("community-prepare", dict(ref=claim["id"], author="独立复跑"))
    complete(tmp_path, api, other)
    assert next(r for r in api("community")["items"] if r["job"] == other["id"])["verdict"] == "different"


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
