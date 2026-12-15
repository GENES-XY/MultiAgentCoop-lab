"""Behavioral tests for read-only analysis, frozen dispatch and independent work."""
from copy import deepcopy
import io
import json
from pathlib import Path
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import zipfile

import pytest

from coop_lab import plugins
from coop_lab.workbench.catalog import Catalog, redact, sha
from coop_lab.workbench.server import export_run, make_server
from coop_lab.workbench.state import State, request_identity
from coop_lab.workbench.worker import execute, run_worker


@pytest.fixture
def historical(tmp_path):
    p = tmp_path / "runs" / "v6-dev-fixture"
    p.mkdir(parents=True)
    (p / "manifest.json").write_text(json.dumps({"version": "fixed-evidence-v6", "config": {"lab": {"split": "dev"}}, "mode": "fixture", "native": False}), encoding="utf-8")
    rows = [{"case_id": "c1", "arm": a, "repetition": 1, "trajectory_key": f"c1/{a}/r1",
             "success": a == "M", "known_opportunity": True, "missed_opportunity": a == "B",
             "unproductive_trials": int(a == "B"), "incomplete": False} for a in ("B", "M")]
    summary = {"version": "v6", "groups": {a: {"assigned": 1, "success": int(a == "M"), "missed_opportunity": int(a == "B"),
                "unproductive_trials": int(a == "B"), "incomplete": 0, "ledger_cny": .1, "calls": 1} for a in ("B", "M")},
               "rows": rows, "pairs": [{"complete": True}], "real_api_cny": 0}
    (p / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    with sqlite3.connect(p / "run.sqlite") as db:
        db.executescript("CREATE TABLE records(kind TEXT,key TEXT,body TEXT); CREATE TABLE calls(id INTEGER,request_key TEXT,stage TEXT,role TEXT,request TEXT,status TEXT,charge REAL,reserved REAL,response TEXT,error TEXT,usage_known INTEGER);")
        for a in ("B", "M"):
            action = "bad" if a == "B" else "good"
            trace = {"case_id": "c1", "arm": a, "status": "complete", "steps": [{"proposal": {"value": {"action": action}, "request_key": a},
                     "decision": {"action": action, "reason": "public rationale", "evidence_ids": ["S01"]}, "request_key": a,
                     "visible": {"x": 1}, "check": {"valid": True, "errors": []}, "result": {"valid": True, "effective": a == "M"}}]}
            db.execute("INSERT INTO records VALUES (?,?,?)", ("trajectories", f"c1/{a}/r1", json.dumps(trace)))
            db.execute("INSERT INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?)", (1, a, "decide", "receiver", '{}', 'success', .1, .1, json.dumps({"reasoning_content": "private", "authorization": "secret", "content": "public"}), None, 1))
        db.execute("INSERT INTO records VALUES (?,?,?)", ("views", "c1", json.dumps({"observations": [{"id": "S01"}]})))
    return Catalog(tmp_path), p


def test_readonly_metrics_trace_export_preserve_files(historical):
    c, p = historical
    before = {x.name: sha(x) for x in p.iterdir()}
    report = c.report(p.name)
    assert report["groups"][0]["waste"] == 1
    comparison = c.compare(p.name, "c1/B/r1", "c1/M/r1")
    assert comparison["first_difference"]["stage"] == "初选已不同"
    assert comparison["left"]["steps"][0]["citations"] == ["S01"]
    assert c.call(p.name, "B")[0]["response"]["reasoning_content"] == "[REDACTED]"
    exported = export_run(c, p.name)
    with zipfile.ZipFile(io.BytesIO(exported)) as z:
        assert "checksums.json" in z.namelist()
        assert b'"private"' not in z.read("calls.json")
        import hashlib
        checks = json.loads(z.read("checksums.json"))
        assert all(hashlib.sha256(z.read(k)).hexdigest() == v for k, v in checks.items())
    assert before == {x.name: sha(x) for x in p.iterdir()}


def test_unknown_manifest_does_not_break_catalog(historical):
    c, _ = historical
    bad = c.root / "runs" / "broken"
    bad.mkdir(); (bad / "manifest.json").write_text("bad")
    assert len(c.runs()) == 1


@pytest.mark.parametrize("run", ["../secret", "formal-r0", "heldout-r1", "a/b", ""])
def test_path_and_formal_access_denied(historical, run):
    with pytest.raises(ValueError):
        historical[0].path(run)


def test_non_dev_manifest_denied(historical):
    c, p = historical
    (p / "manifest.json").write_text(json.dumps({"config": {"lab": {"split": "test"}}}))
    assert c.runs() == []
    with pytest.raises(ValueError):
        c.report(p.name)


def test_miner_records_population_and_is_not_validation(historical):
    c, p = historical
    pool = c.mine(p.name, "B", "M")
    assert pool["total_pairs"] == 1 and len(pool["items"]) == 1
    assert "独立验证" in pool["purpose"]
    assert pool["source_hash"] == sha(p / "summary.json")


@pytest.fixture
def state(tmp_path):
    return State(tmp_path)


def test_snapshot_includes_step_order_feedback_and_repeat():
    u = dict(protocol="p",bundle="b",case="c",strategy="s",role="r",stage="x",round=0,step=0,replicate="1")
    messages = [{"role": "user", "content": "hello"}, {"role": "tool", "content": "feedback"}]
    key = request_identity(u, messages, {"temperature": .2}, {}, "code")
    assert key == request_identity(deepcopy(u), deepcopy(messages), {"temperature": .2}, {}, "code")
    for changed in [{**u, "step": 1}, {**u, "round": 1}, {**u, "replicate": "2"}, {**u, "strategy": "other"}]:
        assert key != request_identity(changed, messages, {"temperature": .2}, {}, "code")
    assert key != request_identity(u, list(reversed(messages)), {"temperature": .2}, {}, "code")
    assert key != request_identity(u, messages, {"temperature": .3}, {}, "code")
    with pytest.raises(ValueError):
        request_identity({**u, "paused": True}, messages, {}, {}, "code")


def test_freeze_idempotent_and_detects_mutation(state):
    body = {"idempotency_key": "same"}
    a = state.freeze(body)
    assert state.freeze(body)["id"] == a["id"]
    with pytest.raises(ValueError, match="Idempotency"):
        state.freeze({**body, "roots": 2})
    with state.db() as db:
        db.execute("UPDATE jobs SET spec='{}' WHERE id=?", (a["id"],))
    with pytest.raises(ValueError, match="hash"):
        state.job(a["id"])


@pytest.mark.parametrize("body", [{"live": True}, {"roots": 0}, {"repetitions": 0}, {"arms": ["free"]}, {"suite": "L4"}, {"suite": "L3", "budgets": [50]}, {"hypothesis": "not-found"}])
def test_invalid_configuration_rejected(state, body):
    with pytest.raises(ValueError):
        state.freeze(body)


def test_claim_and_pause_have_orthogonal_states(state):
    j = state.freeze({})
    state.control(j["id"], "start")
    owned = state.claim("worker")
    assert owned["phase"] == "frozen" and owned["coverage"] == "none"
    assert state.claim("other") is None
    state.control(j["id"], "pause")
    assert state.job(j["id"])["execution_status"] == "pausing"
    with pytest.raises(ValueError):
        state.control(j["id"], "resume")
    state.update_owned(j["id"], "worker", owned["generation"], execution_status="paused", lease_until=time.time())
    assert state.control(j["id"], "resume")["execution_status"] == "queued"
    claimed = state.claim("next")
    with pytest.raises(ValueError, match="lease"):
        state.update_owned(j["id"], "worker", owned["generation"], phase="audit")
    assert claimed["generation"] > owned["generation"]


def test_lease_loss_requires_explicit_resume(state):
    j=state.freeze({});state.control(j["id"], "start");owned=state.claim("worker")
    state.update_owned(j["id"], "worker", owned["generation"], lease_until=time.time()-1)
    assert state.claim("other") is None
    assert state.job(j["id"])["stop_reason"] == "worker_lost"


def test_strategy_lineage_and_hypothesis(state):
    a=plugins.register(state.root/"strategies", {"name":"a","kind":"prompt","source":"one"})
    b=plugins.register(state.root/"strategies", {"name":"b","kind":"prompt","source":"two"})
    h=state.asset("hypothesis", {"title":"H1","claim":"claim","primary":"waste","stop_rule":"stop"})
    state.asset("lineage", {"strategy":b["id"],"parents":[a["id"]],"hypothesis":h["id"],"note":"change"})
    with pytest.raises(ValueError, match="Cyclic"):
        state.asset("lineage", {"strategy":a["id"],"parents":[b["id"]],"hypothesis":h["id"],"note":"cycle"})


def test_full_offline_suite_freeze_worker_report_and_resume(state):
    j = state.freeze({"arms": ["free", "boundary"], "repetitions": 2, "suite": "L3", "budgets": [256,700]})
    state.control(j["id"], "start")
    run_worker(state.root, once=True)
    done = state.job(j["id"])
    assert done["execution_status"] == "succeeded", done["error"]
    assert done["coverage"] == "complete"
    totals, identities = [], []
    for unit in done["spec"]["units"]:
        p = state.root / "runs" / unit["id"]
        with sqlite3.connect(p / "run.sqlite") as db:
            totals.append(db.execute("SELECT COUNT(*) FROM calls").fetchone()[0])
            identities.append({r[0] for r in db.execute("SELECT key FROM records WHERE kind='request_snapshots'")})
        assert len(Catalog(state.root).report(unit["id"])["rows"]) == 6
    assert all(not a & b for i,a in enumerate(identities) for b in identities[i+1:])
    # Simulate death after reports were saved, before final control commit.
    with state.db() as db:
        db.execute("UPDATE jobs SET execution_status='failed',lease_until=0 WHERE id=?", (j["id"],))
    state.control(j["id"], "resume");run_worker(state.root, once=True)
    for unit, count in zip(done["spec"]["units"], totals):
        with sqlite3.connect(state.root / "runs" / unit["id"] / "run.sqlite") as db:
            assert db.execute("SELECT COUNT(*) FROM calls").fetchone()[0] == count


def test_pause_before_first_dispatch_has_no_calls(state):
    j=state.freeze({});state.control(j["id"],"start");owned=state.claim("worker")
    state.control(j["id"],"pause");execute(state,owned)
    assert state.job(j["id"])["execution_status"] == "paused"
    assert not (state.root/"runs").exists()


def test_http_origin_readonly_export_and_media(historical):
    c,p=historical
    server=make_server(c.root,0)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    url=f"http://127.0.0.1:{server.server_port}"
    def post(path,body,token=None,origin=None):
        headers={"Content-Type":"application/json"}
        if token: headers["X-Lab-Token"]=token
        if origin: headers["Origin"]=origin
        return urllib.request.urlopen(urllib.request.Request(url+path,json.dumps(body).encode(),headers))
    try:
        with urllib.request.urlopen(url) as r: assert "协作实验室 · Coop Lab".encode("utf-8") in r.read()
        with urllib.request.urlopen(url+"/api/state") as r: s=json.load(r)
        with pytest.raises(urllib.error.HTTPError) as e: post("/api/freeze",{})
        assert e.value.code==403
        with pytest.raises(urllib.error.HTTPError): post("/api/freeze",{},s["csrf"],"https://evil.example")
        with post("/api/freeze",{},s["csrf"]) as r: assert json.load(r)["phase"]=="frozen"
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(url+"/api/media?file=../run.sqlite")
        (c.root/"replays").mkdir(); (c.root/"replays"/"demo.mp4").write_bytes(b"0123456789")
        req=urllib.request.Request(url+"/api/media?file=demo.mp4",headers={"Range":"bytes=2-5"})
        with urllib.request.urlopen(req) as r:
            assert r.status==206 and r.read()==b"2345"
    finally:
        server.shutdown();server.server_close();thread.join()


def test_committed_wal_visible_without_modifying_source(historical):
    c, p = historical
    db = sqlite3.connect(p / "run.sqlite")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA wal_autocheckpoint=0")
    db.execute("INSERT INTO records VALUES ('wal','sentinel','42')")
    db.commit()
    before = {x.name: sha(x) for x in p.iterdir()}
    try:
        assert c.record(p.name, "wal", "sentinel") == 42
        assert before == {x.name: sha(x) for x in p.iterdir()}
    finally:
        db.close()


def test_suite_budget_competition_unknown_retry_and_release(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from pilot.store import Store, BudgetExceeded
    from coop_lab.workbench.ledger import SuiteLedger
    budget = dict(operating_cny=1, hard_cny=1, stages={"decide":1}, max_requests=20, max_hours=1)
    shared = Store(tmp_path / "global.sqlite", budget)
    ledgers = [SuiteLedger(Store(tmp_path / f"{i}.sqlite", budget), shared, str(i)) for i in range(4)]
    def reserve(i):
        try:
            return i, ledgers[i].reserve("same-request", "decide", "receiver", {}, .4)
        except BudgetExceeded:
            return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        winners = [x for x in pool.map(reserve, range(4)) if x]
    assert len(winners) == 2
    i, call = winners[0]
    ledgers[i].settle(call, error="unknown receipt")
    with pytest.raises(BudgetExceeded):
        ledgers[i].reserve("retry", "decide", "receiver", {}, .4)
    j, call = winners[1]
    ledgers[j].settle(call, response={"ok": True}, charge=.1)
    ledgers[i].reserve("retry", "decide", "receiver", {}, .4)
    assert sum(c["charge"] for c in shared.calls()) == pytest.approx(.9)
    shared.recover_pending()
    assert shared.calls()[-1]["status"] == "unknown"
    assert shared.calls()[-1]["charge"] == .4


def test_global_reservation_released_if_local_budget_rejects(tmp_path):
    from pilot.store import Store, BudgetExceeded
    from coop_lab.workbench.ledger import SuiteLedger
    budget = dict(operating_cny=1, hard_cny=1, stages={"decide":1}, max_requests=20, max_hours=1)
    shared = Store(tmp_path / "g.sqlite", budget)
    local = Store(tmp_path / "l.sqlite", {**budget, "operating_cny":0})
    with pytest.raises(BudgetExceeded):
        SuiteLedger(local, shared, "r").reserve("x", "decide", "receiver", {}, .5)
    assert shared.calls()[0]["charge"] == 0
    assert not local.calls()


def test_live_job_requires_explicit_authorized_worker(state):
    from coop_lab import protocol
    cfg = protocol.default_config()
    with pytest.raises(ValueError, match="verified"):
        state.freeze({"native":True}, live_config=cfg)
    cfg["pricing_verified"] = True
    cfg["tokenizer"]["path"] = "tokenizer.json"
    job = state.freeze({"native":True}, live_config=cfg)
    state.control(job["id"], "start")
    assert state.claim("web-worker") is None
    assert state.claim("explicit-worker", live_authorized=True, target=job["id"])["id"] == job["id"]


def test_mid_unit_pause_reuses_completed_requests(state, monkeypatch):
    from coop_lab.workbench.worker import ControlledExperiment
    original = ControlledExperiment.ask
    j = state.freeze({"arms":["free","boundary"]})
    state.control(j["id"], "start")
    paused = []
    def pause_after_receipt(self, *args, **kwargs):
        answer = original(self, *args, **kwargs)
        if not paused:
            paused.append(True)
            state.control(j["id"], "pause")
        return answer
    monkeypatch.setattr(ControlledExperiment, "ask", pause_after_receipt)
    run_worker(state.root, once=True)
    assert state.job(j["id"])["execution_status"] == "paused"
    path = state.root / "runs" / j["spec"]["units"][0]["id"] / "run.sqlite"
    with sqlite3.connect(path) as db:
        key = db.execute("SELECT request_key FROM calls").fetchone()[0]
    monkeypatch.setattr(ControlledExperiment, "ask", original)
    state.control(j["id"], "resume")
    run_worker(state.root, once=True)
    assert state.job(j["id"])["execution_status"] == "succeeded"
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM calls WHERE request_key=?", (key,)).fetchone()[0] == 1
