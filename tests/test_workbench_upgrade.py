"""Historical report adapters and the offline workbench's browser assets."""
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import sqlite3
import threading

import pytest

from coop_lab.workbench import server
from coop_lab.workbench.catalog import Catalog, sha


def archive(tmp_path, version, summary):
    path = tmp_path / "runs" / "dev-fixture"
    path.mkdir(parents=True)
    manifest = {"version": version, "config": {"lab": {"split": "dev"}}}
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (path / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    return path


def test_v4_interface_replay_preserves_keys_and_delivery(tmp_path):
    rows, metrics, records = [], [], []
    for policy in ("free", "boundary"):
        failed = policy == "boundary"
        source = {"view": {"evidence": [{"id": "S01"}]}, "message": {"text": "source draft"}}
        records.append(("source_inputs", f"c/{policy}", json.dumps(source)))
        for interface in ("original", "explained"):
            metrics.append({"policy": policy, "interface": interface, "assigned": 2, "success": 0 if failed else 2,
                            "known_opportunities": 2, "not_found_itt": 2 if failed else 0,
                            "unproductive_trials": 0, "incomplete": 2 if failed else 0, "ledger_cny": 0,
                            "calls": 0 if failed else 2, "api_prompt_tokens": 0 if failed else 9,
                            "api_completion_tokens": 0 if failed else 4})
            for rep in (1, 2):
                arm = f"{policy}/{interface}/rep-{rep}"
                row = {"case_id": "c", "arm": arm, "trajectory_key": f"c/{arm}", "policy": policy,
                       "interface": interface, "repetition": rep, "incomplete": failed, "success": not failed}
                rows.append(row)
                step = {"decision": {"action": interface}, "visible": {"handoff": "delivered"}}
                trace = {**row, "steps": [] if failed else [step],
                         "status": "source_delivery_failed" if failed else "complete"}
                records.append(("trajectories", row["trajectory_key"], json.dumps(trace)))
    summary = {"rows": rows, "metrics": metrics, "comparisons": [
        {"policy": policy, "pairs": [{"censored": policy == "boundary", "repetition": n} for n in (1, 2)]}
        for policy in ("free", "boundary")]}
    path = archive(tmp_path, "v4-interface-replay-1", summary)
    with closing(sqlite3.connect(path / "run.sqlite")) as db:
        db.execute("CREATE TABLE records(kind TEXT,key TEXT,body TEXT)")
        db.executemany("INSERT INTO records VALUES (?,?,?)", records)
        db.commit()
    before = {p.name: sha(p) for p in path.iterdir()}
    catalog = Catalog(tmp_path)
    assert catalog.runs()[0]["supported"]
    report = catalog.report(path.name)
    assert report["raw"] == summary
    assert report["complete_pairs"] == 2 and len(report["pairs"]) == 4
    assert [g["arm"] for g in report["groups"]] == ["free/original", "free/explained",
                                                   "boundary/original", "boundary/explained"]
    assert report["groups"][0]["tokens"] == 13
    assert report["groups"][2]["missed"] == report["groups"][2]["opportunities"] == 2
    assert report["rows"][1]["arm"] == "free/original"
    assert report["rows"][1]["trajectory_key"] == "c/free/original/rep-2"
    pair = catalog.compare(path.name, "c/free/original/rep-2", "c/free/explained/rep-2")
    assert pair["left"]["view"]["evidence"] == [{"id": "S01"}]
    assert pair["left"]["message"]["text"] == "delivered"
    assert pair["right"]["arm"] == "free/explained"
    assert pair["first_difference"]["step"] == 1
    assert catalog.trace(path.name, "c/boundary/original/rep-1")["message"] is None
    with pytest.raises(ValueError, match="same repetition"):
        catalog.compare(path.name, "c/free/original/rep-1", "c/free/explained/rep-2")
    assert catalog.mine(path.name, "free/original", "free/explained")["total_pairs"] == 2
    assert before == {p.name: sha(p) for p in path.iterdir()}


@pytest.mark.parametrize("version,costs", [
    ("checked-handoff-v3", {"accounted_cny": .2, "total_api_tokens": 123, "requests": 3}),
    ("scoped-handoff-v4", {"ledger_cny": .2, "api_tokens": 123, "calls": 3}),
])
def test_historical_handoff_denominators(tmp_path, version, costs):
    g = {"arm": "free/full", "assigned": 4, "success": 2, "not_found_itt": 1, "opportunities": 3,
         "incomplete": 1, "unproductive_trials": 5, **costs}
    path = archive(tmp_path, version, {"metrics": [g]})
    group = Catalog(tmp_path).report(path.name)["groups"][0]
    assert (group["success"], group["assigned"], group["missed"], group["opportunities"]) == (2, 4, 1, 3)
    assert (group["cost"], group["tokens"], group["calls"]) == (.2, 123, 3)


@pytest.fixture(scope="module")
def get(tmp_path_factory):
    httpd = server.make_server(tmp_path_factory.mktemp("workbench"), port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    def request(path, **headers):
        with closing(HTTPConnection("127.0.0.1", httpd.server_port, timeout=5)) as conn:
            conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            return response.status, response.headers, response.read()

    try:
        yield request
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()


STATIC = Path(server.__file__).with_name("static")


def test_studio_python_handles_missing_results_and_old_cli_contract(tmp_path):
    report = server.studio_preview({"kind": "python", "source": server.STUDIO_EXAMPLE}, tmp_path)
    records = {row["scenario"]: row for row in report["records"]}
    assert len(records) == 11 and all(r["contract_pass"] for r in records.values())
    for domain in ("rts", "shop"):
        assert records[domain + "/full"]["output"]["evidence_ids"] == ["E0"]
        assert records[domain + "/no_result"]["output"]["evidence_ids"] == []
    cli = server.studio_preview({"kind": "python", "source": server.plugins.EXAMPLE}, tmp_path)
    assert all(r["contract_pass"] for r in cli["records"] if "/" not in r["scenario"])
    assert not any(r["contract_pass"] for r in cli["records"] if r["scenario"].startswith("shop/"))


def test_static_assets(get):
    types = {".html": "text/html", ".js": "text/javascript", ".css": "text/css",
             ".json": "application/json", ".jpg": "image/jpeg"}
    for name in ("index.html", "app.js", "style.css", "lab.js", "lab.css", "verify.js", "verify.css",
                 "scenes.js", "scenes.css", "challenges.js", "challenges.css", "community.js", "community.css",
                 "one-check.json", "schedule.json", "battle-arena.jpg"):
        status, headers, body = get("/" if name == "index.html" else "/" + name)
        path = STATIC / name
        assert status == 200 and body == path.read_bytes(), name
        assert headers.get_content_type() == types[path.suffix]
        assert "script-src 'self'" in headers["Content-Security-Policy"]
    assert get("/server.py")[0] == 404


@pytest.mark.parametrize("name", ["battle-rules.mp4", "battle-replay.mp4"])
def test_video_seek(get, name):
    path = STATIC / name
    size = path.stat().st_size
    for start, end in ((16, 63), (size - 32, None)):
        status, headers, body = get("/" + name, Range=f"bytes={start}-{end or ''}")
        last = end if end is not None else size - 1
        assert status == 206 and headers.get_content_type() == "video/mp4"
        assert headers["Accept-Ranges"] == "bytes"
        assert headers["Content-Range"] == f"bytes {start}-{last}/{size}"
        assert int(headers["Content-Length"]) == len(body) == last - start + 1
        with path.open("rb") as video:
            video.seek(start)
            assert body == video.read(len(body))
    assert get("/" + name, Range=f"bytes={size}-")[0] == 416
