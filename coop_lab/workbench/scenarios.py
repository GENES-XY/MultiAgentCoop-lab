"""Native development baselines. No language-model inference or hidden test sets."""
from collections import Counter
from itertools import product
import json
from pathlib import Path
import sqlite3
import time
import uuid

from coop_search import shop
from coop_lab import protocol
from coop_lab.runner import save_json
from pilot.config import canonical, digest
from pilot.store import Store
from .catalog import sha
from .state import workbench_hash

SHOP_RULES = ("short", "work", "ready", "long")
RTS_ROUTES = ("generic", "hover", "turtle")
DEV_MAPS = ("Sk-UrbanDuel", "Sk-Rush")
PIN = {"exe": "45ac9f9a68e1fae77386d74ee18304ce2c719eaf9ba68b807621bd9e39311775",
       "mp": "d698475eaa7b3386c2465e5850e5609b0d524157280c7d659dc5f79cde6e5688",
       "base": "f3f131e7cdfb9e550221ca3ad074debf5c946417240799da1a53238804cdd71d"}


def integer(body, key, default, low, high):
    n = body.get(key, default)
    if type(n) is not int or not low <= n <= high:
        raise ValueError(f"{key} must be an integer in {low}..{high}")
    return n


def adapter_hash(scenario):
    files = [Path(shop.__file__)]
    if scenario == "rts":
        from rts_lab.warzone import native, protocol as wz
        files = [Path(native.__file__), Path(wz.__file__)]
    return digest({p.name: sha(p) for p in files})


def engine_check(exe, mp):
    files = {"exe": Path(exe).resolve(strict=True), "mp": Path(mp).resolve(strict=True)}
    files["base"] = files["mp"].with_name("base.wz")
    hashes = {k: sha(p) for k, p in files.items()}
    if hashes != PIN:
        raise ValueError("Expected pinned Warzone 2100 4.7.0 binary and game assets")
    return {"paths": {k: str(p) for k, p in files.items()}, "hashes": hashes}


def preview(body):
    allowed = {"scenario", "cases", "size", "seed", "rules", "routes", "bases", "rotations",
               "repetitions", "minutes", "map", "exe", "mp", "idempotency_key"}
    if set(body) - allowed:
        raise ValueError("Unexpected native experiment field")
    scenario = body.get("scenario")
    if scenario not in {"shop", "rts"}:
        raise ValueError("Choose shop or rts")
    trials = []
    if scenario == "shop":
        count = integer(body, "cases", 3, 1, 12)
        size = integer(body, "size", 5, 2, 12)
        seed = integer(body, "seed", 41100, 0, 2**31 - 1)
        rules = body.get("rules", list(SHOP_RULES))
        if not isinstance(rules, list) or not 2 <= len(rules) <= 4 or len(set(rules)) != len(rules) or set(rules) - set(SHOP_RULES):
            raise ValueError("Choose 2..4 distinct fixed scheduling rules")
        tasks = [{"id": f"shop-dev-{seed+i}", "seed": seed+i, "jobs": shop.instance(seed+i, size)} for i in range(count)]
        for task, rule in product(tasks, rules):
            trials.append({"id": task["id"] + "-" + rule, "case": task, "arm": rule})
        settings = {"rules": rules, "seed": seed, "size": size}
    else:
        routes, bases = body.get("routes", list(RTS_ROUTES)), body.get("bases", ["small"])
        rotations = body.get("rotations", [0])
        for vals, options in ((routes, RTS_ROUTES), (bases, ("small", "advanced")), (rotations, (0, 1, 2, 3))):
            if not isinstance(vals, list) or not vals or len(set(vals)) != len(vals) or any(type(v) is not type(options[0]) or v not in options for v in vals):
                raise ValueError("Invalid route, opening or spawn rotation")
        if len(routes) < 2:
            raise ValueError("RTS comparison needs at least two routes")
        reps = integer(body, "repetitions", 1, 1, 2)
        minutes = integer(body, "minutes", 30, 30, 60)
        if minutes not in {30, 60}:
            raise ValueError("Pinned engine time limit must be 30 or 60 minutes")
        map_name = body.get("map", "Sk-UrbanDuel")
        if map_name not in DEV_MAPS:
            raise ValueError("Only existing development maps are enabled")
        engine = engine_check(body.get("exe", ""), body.get("mp", ""))
        for base, rotation, rep, route in product(bases, rotations, range(1, reps+1), routes):
            key = f"rts-dev-{base}-s{rotation}-r{rep}-{route}"
            case = {"id": key, "map": map_name, "base": base, "rotation": rotation,
                    "routes": [route, "hover", "turtle"], "replicate": rep, "limit_minutes": minutes}
            trials.append({"id": key, "case": case, "arm": route})
        if len(trials) > 48:
            raise ValueError("At most 48 native games per job")
        settings = {"engine": engine, "map": map_name, "routes": routes, "bases": bases,
                    "rotations": rotations, "repetitions": reps, "minutes": minutes}
    cfg = protocol.default_config()
    return {"version": "native-scenarios-1", "scenario": scenario, "suite": "native", "native": True,
            "live": False, "strategies": {}, "units": [], "trials": trials, "settings": settings,
            "workbench_hash": workbench_hash(), "adapter_hash": adapter_hash(scenario),
            "config": cfg, "estimate": {"episodes": len(trials), "api_cny": 0, "model": "fixed program", "message_unit": "none"},
            "evidence_label": "真实原生执行＋固定程序；用于基线和执行验收，不验证交流机制",
            "fairness": {"same_tasks": True, "fixed_opponents": scenario == "rts",
                         "common_rng": scenario == "shop", "in_game_communication": False,
                         "note": "RTS uses separate engine RNG seeds, not common-random-number pairs; timeouts are not defeats."}}


def freeze(state, body):
    spec = preview(body)
    token = body.get("idempotency_key") or uuid.uuid4().hex
    if not isinstance(token, str) or not 1 <= len(token) <= 100:
        raise ValueError("Invalid idempotency key")
    key = "wb-native-" + digest(token)[:16]
    spec["units"] = [{"id": key + "-results", "replicate": 1, "cap": None}]
    return state.save_spec(key, spec)


def schedule_trial(trial):
    started = time.monotonic()
    jobs = trial["case"]["jobs"]
    starts = shop.dispatch(jobs, trial["arm"])
    makespan = shop.verify(jobs, starts)
    schedule = [{"job": f"J{j}", "operation": k, "machine": f"M{m}", "start": starts[j*len(job)+k],
                 "end": starts[j*len(job)+k]+duration} for j, job in enumerate(jobs) for k, (m, duration) in enumerate(job)]
    return {"kind": "native", "status": "valid", "makespan": makespan, "schedule": schedule,
            "wall_seconds": time.monotonic()-started, "input_hash": digest(trial["case"])}


def replay_seed(path):
    with Path(path).open("rb") as f:
        head = f.read(8)
        length = int.from_bytes(head[4:], "big")
        if head[:4] != b"WZrp" or not 0 < length <= 2**20:
            raise ValueError("Invalid replay header")
        seed = json.loads(f.read(length))["gameOptions"]["randSeed"]
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("Invalid replay seed")
    return seed


def finish_rts(path, case, outcome):
    from rts_lab.warzone import native
    for field in ("log", "replay"):
        artifact = (path / outcome[field]).resolve(strict=True)
        if not artifact.is_relative_to(path.resolve()) or sha(artifact) != outcome[field+"_sha256"]:
            raise ValueError("Changed or misplaced native artifact")
    parsed = native.parse_log(path/outcome["log"], case)
    if any(outcome.get(k) != v for k, v in parsed.items()):
        raise ValueError("Native receipt disagrees with log")
    profile=(path/outcome["log"]).parent.parent
    mod=profile/"mods"/"4.7.0"/"autoload"/(native.MOD+".wz")
    if sha(mod)!=sha(path/"engine"/(native.MOD+".wz")) or json.loads((profile/"tests"/"case.json").read_text(encoding="utf-8"))!=native.game_config(case):
        raise ValueError("Native profile changed")
    return {**outcome, "seed": replay_seed(path/outcome["replay"]), "status": "timeout" if outcome["timeout"] else "settled"}


def game_trial(path, trial, installed):
    from rts_lab.warzone import native
    exe, mod = installed
    case = trial["case"]
    # A process may have completed before its receipt was committed. Adopt its
    # verified terminal artifacts rather than silently running it again.
    for attempt in sorted((path / "games" / case["id"]).glob("attempt-*")):
        logs = [p for p in (attempt/"logs").glob("*") if p.is_file() and b"__REPORTextended__" in p.read_bytes()]
        replays = list((attempt/"replay"/"skirmish").glob("*.wzrp"))
        if len(logs) == len(replays) == 1:
            saved_mod = attempt/"mods"/"4.7.0"/"autoload"/mod.name
            if sha(saved_mod)!=sha(mod) or json.loads((attempt/"tests"/"case.json").read_text(encoding="utf-8"))!=native.game_config(case):
                raise ValueError("Recovered game profile disagrees with frozen settings")
            result = native.parse_log(logs[0], case)
            return finish_rts(path, case, {**result, "kind":"native", "log":str(logs[0].relative_to(path)),
                "replay":str(replays[0].relative_to(path)), "replay_sha256":sha(replays[0]),
                "config_sha256":digest(native.game_config(case)), "wall_seconds":None, "recovered_terminal":True})
    return finish_rts(path, case, native.play(exe, mod, path, case, timeout=900))


def report(spec, rows):
    groups = []
    for arm in dict.fromkeys(r["arm"] for r in rows):
        chosen = [r for r in rows if r["arm"] == arm]
        if spec["scenario"] == "shop":
            groups.append({"arm":arm, "cases":len(chosen), "mean_makespan":sum(r["result"]["makespan"] for r in chosen)/len(chosen)})
        else:
            n=len(chosen); wins=sum(r["result"]["winner"]==1 for r in chosen)
            groups.append({"arm":arm, "cases":n, "sole_wins":wins, "timeouts":sum(r["result"]["timeout"] for r in chosen), "sole_win_rate":wins/n})
    duplicates = []
    if spec["scenario"] == "rts":
        duplicates = [seed for seed,n in Counter(r["result"]["seed"] for r in rows).items() if n>1]
    return {"version":"native-scenario-report-1", "scenario":spec["scenario"], "evidence_label":spec["evidence_label"],
            "api_cny":0, "rows":rows, "groups":groups, "duplicate_seeds":duplicates,
            "quality":"needs_review" if duplicates or any(r["result"].get("timeout") for r in rows) else "pass",
            "note":"Fixed-policy development baselines. Deterministic shop repetitions are not independent evidence. RTS timeouts and duplicated RNG seeds remain explicit; no significance claim."}


def execute(state, job, boundary, owned):
    spec=job["spec"]; root=state.root / "runs" / spec["units"][0]["id"]
    root.mkdir(parents=True, exist_ok=True)
    if spec["workbench_hash"] != workbench_hash() or spec["adapter_hash"] != adapter_hash(spec["scenario"]):
        raise ValueError("Frozen scenario code changed; create a new job")
    store=Store(root/"run.sqlite", spec["config"]["budget"])
    store.put_once("meta", "native_spec", spec)
    installed=None
    if spec["scenario"]=="rts":
        from rts_lab.warzone import native
        paths=spec["settings"]["engine"]["paths"]
        if engine_check(paths["exe"], paths["mp"]) != spec["settings"]["engine"]:
            raise ValueError("Frozen game engine changed")
        exe,mod,audit=native.install(paths["exe"],paths["mp"],root)
        store.put_once("engine","audit",audit); installed=(exe,mod)
    # The entire action schedule is sealed before any outcomes are opened.
    store.put_once("freeze","decisions",spec["trials"])
    rows=[]
    for trial in spec["trials"]:
        boundary("execute")
        result=store.get("native_results",trial["id"])
        if result is None:
            state.event(job["id"],"native_trial_start",{"id":trial["id"]})
            try:
                result=schedule_trial(trial) if spec["scenario"]=="shop" else game_trial(root,trial,installed)
                store.put_once("native_results",trial["id"],result)
            except Exception as exc:
                state.event(job["id"],"native_trial_failed",{"id":trial["id"],"error":str(exc)[:500]})
                raise
            state.event(job["id"],"native_trial_complete",{"id":trial["id"]})
        elif spec["scenario"]=="rts":
            finish_rts(root,trial["case"],result)
        else:
            starts=[op["start"] for op in result["schedule"]]
            if shop.verify(trial["case"]["jobs"],starts)!=result["makespan"] or result["input_hash"]!=digest(trial["case"]):
                raise ValueError("Changed cached schedule")
        rows.append({**trial,"result":result})
        owned(coverage="partial")
    boundary("report")
    result=report(spec,rows)
    save_json(root/"native-report.json",result)
    save_json(state.directory/"jobs"/job["id"]/"report.json",result)
    owned(execution_status="succeeded",phase="report",coverage="complete",quality_status=result["quality"],lease_until=time.time())
    state.event(job["id"],"complete",{"api_cny":0,"scenario":spec["scenario"]})


def artifact(state, job_id, trial_id, kind):
    if kind not in {"replay","log"}:
        raise ValueError("Only recorded replay/log downloads are available")
    job=state.job(job_id)
    if job["spec"].get("scenario")!="rts" or not any(t["id"]==trial_id for t in job["spec"]["trials"]):
        raise ValueError("Unknown RTS trial")
    root=state.root/"runs"/job["spec"]["units"][0]["id"]
    with sqlite3.connect((root/"run.sqlite").as_uri()+"?mode=ro",uri=True) as db:
        row=db.execute("SELECT body FROM records WHERE kind='native_results' AND key=?",(trial_id,)).fetchone()
    if row is None:
        raise ValueError("Native trial is not complete")
    receipt=json.loads(row[0]); path=(root/receipt[kind]).resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or sha(path)!=receipt[kind+"_sha256"]:
        raise ValueError("Artifact hash mismatch")
    return path


def export(state, job_id):
    import io
    import zipfile
    import hashlib
    job=state.job(job_id)
    if not job["spec"].get("scenario") or job["execution_status"]!="succeeded":
        raise ValueError("Export requires a completed native experiment")
    report_path=state.directory/"jobs"/job_id/"report.json"
    result=json.loads(report_path.read_text(encoding="utf-8"))
    files={"spec.json":canonical(job["spec"]).encode(),"report.json":report_path.read_bytes(),
           "events.json":canonical(state.events(job_id)).encode()}
    if job["spec"]["scenario"]=="rts":
        for row in result["rows"]:
            for kind in ("log","replay"):
                p=artifact(state,job_id,row["id"],kind)
                files[row["id"]+"/"+p.name]=p.read_bytes()
            log=artifact(state,job_id,row["id"],"log")
            profile=log.parent.parent
            for relative in ("tests/case.json","mods/4.7.0/autoload/postgame-isolation.wz"):
                files[row["id"]+"/profile/"+relative]=(profile/relative).read_bytes()
    files["checksums.json"]=canonical({k:hashlib.sha256(v).hexdigest() for k,v in files.items()}).encode()
    output=io.BytesIO()
    with zipfile.ZipFile(output,"w",zipfile.ZIP_DEFLATED) as archive:
        for k,v in files.items():archive.writestr(k,v)
    return output.getvalue()
