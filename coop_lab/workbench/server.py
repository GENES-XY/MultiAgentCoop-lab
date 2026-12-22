"""Local workbench API, trusted historical readers and offline-only launch."""
import io
import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import subprocess
import sys
import zipfile
from urllib.parse import parse_qs, urlsplit

from coop_lab import exchange, plugins, protocol
from pilot.config import digest
from .catalog import Catalog, redact, sha
from .state import State
from .worker import probes
from . import scenarios, shop_exchange, rts_exchange, rts_agent, rts_batch, study, studio, selector, challenges, community


STUDIO_EXAMPLE = '''def organize(packet):
    selected = []
    fastest = None
    for item in packet["evidence"]:
        result = item.get("result") or item
        duration = result.get("makespan")
        if duration != None:
            if fastest == None or duration < fastest:
                fastest = duration
                selected = [item["id"]]
        if result.get("won") or result.get("effective"):
            selected.append(item["id"])
    return {"instruction": "优先说明表现好的做法和适用条件，缺少结果时保留不确定性。", "evidence_ids": selected}
'''


def studio_preview(body, registry):
    """Keep the original CLI probes separate from the workbench's masked examples."""
    spec = {"budgets": [700], "strategies": {"preview": body}}
    report = probes(spec, registry)
    if body["kind"] == "python":
        for domain, action, condition, result in [
            ("shop", "short", {"jobs": []}, {"makespan": 27}),
            ("rts", "generic", {"base": "small", "rotation": 0, "map": "example"}, {"won": True, "timeout": False}),
        ]:
            for mask in ("full", "no_result", "no_condition"):
                evidence = {"id": "E0", "action": action, "condition": None if mask == "no_condition" else condition,
                            "result": None if mask == "no_result" else result}
                packet = {"target": condition, "evidence": [evidence], "own": [], "memory": [],
                          "default": action, "actions": [action], "task": study.TASKS[domain]}
                row = {"scenario": domain + "/" + mask, "arm": "preview"}
                try:
                    row.update(contract_pass=True, output=plugins.run_plugin(body["source"], packet))
                except ValueError as exc:
                    row.update(contract_pass=False, error=str(exc))
                report["records"].append(row)
    return report


def export_run(catalog, run):
    report = catalog.report(run)
    if report.get("pending"):
        raise ValueError("Export after run is sealed")
    files = {"report.json": report, "manifest.json": catalog.manifest(run)}
    for row in report["rows"]:
        key = row.get("trajectory_key") or row["case_id"] + "/" + row["arm"]
        files["traces/" + digest(key) + ".json"] = catalog.trace(run, key)
    # Extract JSON, not a mutable database or arbitrary files from a run directory.
    with catalog.db(run) as db:
        calls = [dict(r) for r in db.execute("SELECT * FROM calls ORDER BY id")]
    for call in calls:
        for k in ("request", "response"):
            if call.get(k):
                call[k] = json.loads(call[k])
    files["calls.json"] = calls
    buf, hashes = io.BytesIO(), {}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in files.items():
            data = json.dumps(redact(body), ensure_ascii=False, indent=2).encode()
            z.writestr(name, data)
            import hashlib
            hashes[name] = hashlib.sha256(data).hexdigest()
        z.writestr("checksums.json", json.dumps(hashes, indent=2))
        z.writestr("README.txt", "Read-only analysis export. Private credential fields and provider reasoning are removed. Review prose before external sharing. Original metrics are preserved, not rescored.\n")
    return buf.getvalue()


def make_server(root, port=8766, allow_study_live=False):
    state, catalog = State(root), Catalog(root)
    token = secrets.token_urlsafe(32)
    static = Path(__file__).with_name("static")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def respond(self, value, status=200, kind="application/json; charset=utf-8"):
            data = value if isinstance(value, bytes) else json.dumps(redact(value), ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(data)

        def host_ok(self):
            return self.headers.get("Host") in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}

        def do_GET(self):
            if not self.host_ok():
                return self.respond({"error": "Local host required"}, 403)
            route = urlsplit(self.path)
            q = {k: v[0] for k, v in parse_qs(route.query).items()}
            try:
                if route.path in {"/", "/app.js", "/style.css", "/lab.js", "/lab.css",
                                   "/studio.js", "/studio.css", "/influence.js", "/influence.css",
                                   "/selection.js", "/selection.css", "/challenges.js", "/challenges.css",
                                   "/community.js", "/community.css",
                                   "/verify.js", "/verify.css", "/scenes.js", "/scenes.css",
                                   "/one-check.json", "/schedule.json", "/battle-arena.jpg"}:
                    name = "index.html" if route.path == "/" else route.path[1:]
                    kind = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                            ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
                            ".jpg": "image/jpeg"}[Path(name).suffix]
                    return self.respond((static / name).read_bytes(), kind=kind)
                if route.path == "/api/challenges":
                    return self.respond(challenges.catalogue())
                if route.path == "/api/community":
                    return self.respond(community.board(state))
                if route.path == "/api/public-results":
                    return self.respond(exchange.leaderboard(state))
                if route.path == "/api/community-sample":
                    return self.respond(json.loads((Path(__file__).resolve().parents[2] / "examples" / "community-shop.json").read_bytes()))
                if route.path == "/api/community-proof":
                    return self.respond(community.proof(state, q["ref"]))
                if route.path == "/api/community-export":
                    return self.respond(community.export(state, q["ref"]))
                if route.path == "/api/community-losses":
                    return self.respond([dict(e, hash=digest(e)) for e in community.losses(state, q["ref"])])
                if route.path == "/api/counterexample":
                    return self.respond(challenges.replay(q["key"], int(q["slot"])))
                if route.path == "/api/state":
                    strategies = [{"id": k, "name": v, "kind": "builtin"} for k, v in protocol.ARMS.items()]
                    for p in sorted((state.root / "strategies").glob("*.json")):
                        strategies.append(json.loads(p.read_text(encoding="utf-8")))
                    return self.respond({"csrf": token, "runs": catalog.runs(), "jobs": state.jobs(), "strategies": strategies,
                        "hypotheses": state.assets("hypothesis"), "lineage": state.assets("lineage"), "pools": state.assets("pool"),
                        "archives": state.assets("archive"), "plugin_example": STUDIO_EXAMPLE,
                        "selector_example": selector.EXAMPLE, "studio_examples": studio.EXAMPLES,
                        "versions": state.assets("version"),
                        "rts_panels": list(rts_exchange.panels(state)), "rts_example": rts_exchange.EXAMPLE, "memory_example": rts_agent.MEMORY,
                        "capabilities": {"study_v7": True, "study_v6": True, "study_v5": True, "study_v3": True, "study_v2": True, "study_live": allow_study_live, "live_launch": False, "native_cli": True, "historical_readonly": True,
                                         "multi_round": True, "native_rts_launch": True, "native_shop_launch": True}})
                if route.path == "/api/study-overview":
                    return self.respond(study.overview(state))
                if route.path in {"/api/study-artifact", "/api/native-artifact", "/api/rts-artifact", "/api/agent-artifact"}:
                    if route.path == "/api/study-artifact":
                        p=study.artifact(state,q["job"],q["key"],q["kind"])
                    elif route.path == "/api/agent-artifact":
                        p = rts_agent.artifact(state,q["job"],int(q["round"]),q["route"],q["kind"])
                    elif route.path == "/api/rts-artifact":
                        p = rts_exchange.artifact(state,q["job"],int(q["round"]),q["route"],q["kind"])
                    else:
                        p = scenarios.artifact(state, q["job"], q["trial"], q["kind"])
                    data = p.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Disposition", 'attachment; filename="' + p.name.replace('"', '') + '"')
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if route.path == "/api/native-export":
                    return self.respond(scenarios.export(state,q["job"]),kind="application/zip")
                if route.path == "/api/report":
                    return self.respond(catalog.report(q["run"]))
                if route.path == "/api/trace":
                    return self.respond(catalog.trace(q["run"], q["key"]))
                if route.path == "/api/compare":
                    return self.respond(catalog.compare(q["run"], q["left"], q["right"]))
                if route.path == "/api/call":
                    return self.respond(catalog.call(q["run"], q["key"]))
                if route.path == "/api/export":
                    return self.respond(export_run(catalog, q["run"]), kind="application/zip")
                if route.path == "/api/job":
                    job = state.job(q["id"])
                    report_file = state.directory / "jobs" / job["id"] / "report.json"
                    return self.respond({"job": job, "events": state.events(job["id"]),
                        "report": json.loads(report_file.read_text(encoding="utf-8")) if report_file.exists() else None})
                if route.path in {"/api/media", "/battle-rules.mp4", "/battle-replay.mp4"}:
                    bundled = route.path != "/api/media"
                    base = (static if bundled else state.root / "replays").resolve()
                    path = (base / (route.path[1:] if bundled else q["file"])).resolve()
                    if not path.is_relative_to(base) or path.suffix.lower() not in {".mp4", ".webm", ".png", ".jpg"}:
                        raise ValueError("Unsupported replay file")
                    size = path.stat().st_size
                    start, end = 0, size - 1
                    ranged = self.headers.get("Range")
                    if ranged:
                        import re
                        match = re.fullmatch(r"bytes=(\d+)-(\d*)", ranged)
                        if not match:
                            return self.respond({"error": "Invalid range"}, 416)
                        start = int(match[1]); end = min(int(match[2]), end) if match[2] else end
                        if start > end:
                            return self.respond({"error": "Range outside file"}, 416)
                    self.send_response(206 if ranged else 200)
                    self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(end - start + 1))
                    if ranged:
                        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                    self.end_headers()
                    with path.open("rb") as stream:
                        stream.seek(start)
                        remaining = end - start + 1
                        while remaining:
                            chunk = stream.read(min(remaining, 65536))
                            if not chunk:
                                break
                            self.wfile.write(chunk); remaining -= len(chunk)
                    return
                self.respond({"error": "Not found"}, 404)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                # Browsers can cancel a Range request when jumping to the next clip.
                self.close_connection = True
            except (ValueError, KeyError, OSError, TypeError) as exc:
                self.respond({"error": str(exc)[:500]}, 400)

        def do_POST(self):
            origin = self.headers.get("Origin")
            if not self.host_ok() or self.headers.get("X-Lab-Token") != token or (origin and origin != "http://" + self.headers.get("Host", "")):
                return self.respond({"error": "Same-origin token required"}, 403)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 2_000_000:
                    raise ValueError("Body must be 1 byte..2 MB")
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError("Object required")
                path = urlsplit(self.path).path
                if path == "/api/public-sync":
                    if body:
                        raise ValueError("仅允许同步固定的 GitHub 仓库。")
                    return self.respond(exchange.sync(state))
                if path == "/api/public-import":
                    item = exchange.select(state, body["id"])
                    return self.respond(community.receive(state, exchange.packet(item)), 201)
                if path == "/api/community-submit":
                    return self.respond(community.submit(state, body), 201)
                if path == "/api/community-prepare":
                    return self.respond(community.prepare(state, body), 201)
                if path == "/api/community-example":
                    return self.respond(community.example(state, body), 201)
                if path == "/api/community-import":
                    return self.respond(community.receive(state, body), 201)
                if path == "/api/studio-preview":
                    return self.respond(studio.preview(body))
                if path == "/api/studio-version":
                    return self.respond(studio.save_version(state, body), 201)
                if path == "/api/selector-freeze":
                    return self.respond(studio.freeze_selector(state, body), 201)
                if path == "/api/selector-replay":
                    return self.respond(studio.replay_selection(state, body))
                if path == "/api/version-comparison":
                    return self.respond(studio.compare(state, body["left"], body["right"]))
                if path == "/api/strategies":
                    return self.respond(plugins.register(state.root / "strategies", body), 201)
                if path == "/api/preview-strategy":
                    if body.get("kind") == "python":
                        plugins.parse(body["source"])
                    elif body.get("kind") != "prompt" or not isinstance(body.get("source"), str) or not body["source"].strip():
                        raise ValueError("Nonempty prompt or Python required")
                    if len(body["source"].encode()) > 16000:
                        raise ValueError("Source exceeds 16 KB")
                    return self.respond(studio_preview(body, state.root / "strategies"))
                if path == "/api/preflight":
                    return self.respond(state.preview(body))
                if path == "/api/native-preflight":
                    return self.respond(scenarios.preview(body))
                if path == "/api/study":
                    studio.check_for_study(state, body)
                    return self.respond(study.freeze(state,body),201)
                if path == "/api/rts-batch":
                    return self.respond(rts_batch.freeze(state,body),201)
                if path == "/api/rts-fork":
                    return self.respond(rts_agent.fork(state,body),201)
                if path == "/api/rts-agent":
                    return self.respond(rts_agent.freeze(state,body),201)
                if path == "/api/rts-exchange":
                    return self.respond(rts_exchange.freeze(state, body), 201)
                if path == "/api/shop-exchange":
                    return self.respond(shop_exchange.freeze(state, body), 201)
                if path == "/api/native-freeze":
                    return self.respond(scenarios.freeze(state, body), 201)
                if path == "/api/freeze":
                    return self.respond(state.freeze(body), 201)
                if path == "/api/study-live":
                    spec=state.job(body["id"])["spec"]
                    if not (allow_study_live and spec.get("live") and spec.get("scenario")=="study"
                            and body.get("confirm")==body["id"] and body.get("cap")==spec["estimate"]["hard_cap_cny"]
                            and spec["code"]==study.code()):
                        raise ValueError("真实模型未授权或配置已变化")
                    action=body["action"]
                    if action not in ("start","resume"):
                        raise ValueError("无效操作")
                    job=state.control(body["id"],action)
                    with (state.directory/"worker.log").open("ab") as output:
                        subprocess.Popen([sys.executable,"-c","from coop_lab.workbench.worker import run_worker; import sys; run_worker(sys.argv[1],once=True,live_authorized=True,target=sys.argv[2])",str(state.root),job["id"]],
                            cwd=Path(__file__).resolve().parents[2],stdout=output,stderr=output,stdin=subprocess.DEVNULL)
                    return self.respond(job)
                if path == "/api/control":
                    if state.job(body["id"])["spec"].get("live") and body["action"] in {"start", "resume"}:
                        raise ValueError("Live dispatch requires explicit local CLI --live")
                    job = state.control(body["id"], body["action"])
                    if body["action"] in {"start", "resume"}:
                        log = state.directory / "worker.log"
                        with log.open("ab") as output:
                            kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {"start_new_session": True}
                            subprocess.Popen([sys.executable, "-m", "coop_lab.workbench", "worker", "--root", str(state.root), "--once", "--job", job["id"]],
                                cwd=Path(__file__).resolve().parents[2], stdout=output, stderr=output, stdin=subprocess.DEVNULL, **kwargs)
                    return self.respond(job)
                if path == "/api/mine":
                    pool = catalog.mine(body["run"], body["baseline"], body["candidate"])
                    return self.respond(state.asset("pool", pool), 201)
                if path in {"/api/hypotheses", "/api/lineage"}:
                    return self.respond(state.asset("hypothesis" if path.endswith("hypotheses") else "lineage", body), 201)
                if path == "/api/archives":
                    if set(body) - {"title", "scenario", "report", "media", "schedule"} or body.get("scenario") not in {"RTS", "排程"} or not isinstance(body.get("report"), dict):
                        raise ValueError("Archive requires scenario RTS/排程 and report object")
                    if body.get("media"):
                        base = (state.root / "replays").resolve()
                        p = (base / body["media"]).resolve()
                        if not p.is_relative_to(base) or not p.is_file() or p.suffix.lower() not in {".mp4", ".webm"}:
                            raise ValueError("Place video under the replay folder first")
                        body["media_hash"] = sha(p)
                    if body.get("schedule"):
                        for op in body["schedule"]:
                            if not all(k in op for k in ("job", "machine", "start", "end")) or not 0 <= op["start"] < op["end"]:
                                raise ValueError("Schedule operations require job, machine, start < end")
                    body["evidence_label"] = "历史导入；未由本平台重新执行"
                    return self.respond(state.asset("archive", body), 201)
                self.respond({"error": "Not found"}, 404)
            except (ValueError, KeyError, OSError, TypeError, RecursionError) as exc:
                self.respond({"error": str(exc)[:500]}, 400)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.state, server.catalog = state, catalog
    return server
