"""Detached, local-only worker, reusing the original caller and cost ledger."""
import json
from pathlib import Path
import threading
import time
import uuid

from coop_lab import protocol
from coop_lab.runner import Experiment, save_json, strategy_specs
from pilot.config import digest
from pilot.store import run_lock, Store, BudgetExceeded
from .state import State, request_identity, workbench_hash
from .ledger import SuiteLedger


class ControlledExperiment(Experiment):
    def __init__(self, *args, boundary, code, **kwargs):
        self.boundary, self.snapshot_code = boundary, code
        super().__init__(*args, **kwargs)

    def cached(self, kind, key, function):
        self.boundary({"packets": "prepare", "source_execution": "prepare", "plugin": "generate",
                       "selected_execution": "execute", "freeze": "seal"}.get(kind, "execute"))
        return super().cached(kind, key, function)

    def ask(self, logical, role, messages, stage):
        self.boundary("generate" if role == "summarizer" else "receive")
        unit = {"protocol": "workbench-offline-1", "bundle": digest(self.cfg["lab"]),
                "case": logical["case"], "strategy": logical["arm"], "role": role,
                "stage": logical.get("phase"), "round": 0, "step": logical.get("step", 0),
                "replicate": self.cfg["lab"]["replicate_id"]}
        identity = request_identity(unit, messages, self.cfg["models"][role], {}, self.snapshot_code)
        self.store.put_once("request_snapshots", identity, {"unit": unit, "messages": messages,
                            "model": self.cfg["models"][role], "code": self.snapshot_code})
        return super().ask({**logical, "snapshot": identity}, role, messages, stage)

    def each_strategy(self, specs, function):
        for spec in specs.values():
            self.boundary("execute")
            function(spec)

    def target_execution(self, case, action):
        sealed = self.store.get("freeze", "decisions") is not None
        self.boundary("audit" if sealed else "receive")
        return super().target_execution(case, action)


def probes(spec, registry):
    """L1 contract probes: oracle fields stay outside the strategy packet."""
    from coop_lab import plugins
    records = []
    for scenario in ("same_condition", "changed_condition", "irrelevant_change", "uncertain", "redundant"):
        packet = {"current_state": {"needs_plugin": scenario != "changed_condition", "color": "blue" if scenario == "irrelevant_change" else "gray"},
            "evidence": [{"id": "S01", "action": "skip_plugin", "state": {"needs_plugin": True},
                          "result": {"valid": False, "effective": False}},
                         {"id": "S02", "action": "skip_plugin", "state": {"needs_plugin": False},
                          "result": {"valid": True, "effective": None if scenario == "uncertain" else True}}],
            "message_budget": spec["budgets"][0]}
        if scenario == "redundant":
            packet["evidence"].append({**packet["evidence"][0], "id": "S03"})
        for arm, strategy in spec["strategies"].items():
            try:
                if strategy["kind"] == "python" or arm == "boundary":
                    value = plugins.run_plugin(plugins.EXAMPLE if arm == "boundary" else strategy["source"], packet)
                else:
                    value = {"instruction": strategy.get("source", ""), "evidence_ids": [], "note": "Prompt accepted; model behavior untested"}
                records.append({"scenario": scenario, "arm": arm, "contract_pass": True, "output": value})
            except ValueError as exc:
                records.append({"scenario": scenario, "arm": arm, "contract_pass": False, "error": str(exc)})
    return {"schema": "l1-contract-probes-1", "evidence": "Offline engineering only", "records": records,
            "api_cny": 0, "semantic_capability_verified": False}


def execute(state, job):
    key, owner, gen = job["id"], job["owner"], job["generation"]
    spec = job["spec"]
    directory = state.directory / "jobs" / key
    directory.mkdir(parents=True, exist_ok=True)
    done, lost = threading.Event(), threading.Event()

    def owned(**fields):
        state.update_owned(key, owner, gen, **fields)

    def heartbeat():
        while not done.wait(3):
            try:
                owned(lease_until=time.time() + 30)
            except ValueError:
                lost.set()
                return

    def boundary(phase):
        if lost.is_set():
            raise InterruptedError("Worker lease lost")
        current = state.job(key)
        if current["execution_status"] in {"pausing", "cancelling"}:
            raise InterruptedError("User requested stop at dispatch boundary")
        owned(phase=phase, lease_until=time.time() + 30)

    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        if spec.get("scenario"):
            from . import scenarios
            save_json(directory / "spec.json", spec)
            boundary("precheck")
            with run_lock(state.directory / "executor-lock"):
                if spec["scenario"] == "selector":
                    from . import studio
                    studio.execute_selector(state, job, boundary, owned)
                elif spec["scenario"] == "study":
                    from . import study
                    study.execute(state,job,boundary,owned)
                elif spec["scenario"] == "rts-batch":
                    from . import rts_batch
                    rts_batch.execute(state,job,boundary,owned)
                elif spec["scenario"] == "rts-agent":
                    from . import rts_agent
                    rts_agent.execute(state, job, boundary, owned)
                elif spec["scenario"] == "rts-exchange":
                    from . import rts_exchange
                    rts_exchange.execute(state, job, boundary, owned)
                elif spec["scenario"] == "shop-exchange":
                    from . import shop_exchange
                    shop_exchange.execute(state, job, boundary, owned, live=spec["live"])
                else:
                    scenarios.execute(state, job, boundary, owned)
            return
        if spec["runner_hash"] != protocol.code_hash() or spec["workbench_hash"] != workbench_hash():
            raise ValueError("Frozen code changed; create a new experiment")
        if spec["strategies"] != strategy_specs(list(spec["strategies"]), state.root / "strategies"):
            raise ValueError("Frozen strategy changed")
        save_json(directory / "spec.json", spec)
        boundary("precheck")
        save_json(directory / "probes.json", probes(spec, state.root / "strategies"))
        summaries = []
        # An OS lock fences abandoned workers even before their heartbeat recovers.
        with run_lock(state.directory / "executor-lock"):
            shared = Store(directory / "budget.sqlite", spec["config"]["budget"])
            shared.recover_pending()
            for unit in spec["units"]:
                boundary("prepare")
                path = state.root / "runs" / unit["id"]
                if (path / "summary.json").exists():
                    summaries.append(json.loads((path / "summary.json").read_text(encoding="utf-8")))
                    continue
                state.event(key, "unit_start", {"run": unit["id"], "cap": unit["cap"], "replicate": unit["replicate"]})
                exp = ControlledExperiment(path, unit["config"], native=spec["native"], live=spec.get("live", False),
                    registry=state.root / "strategies", boundary=boundary, code=spec["workbench_hash"])
                exp.store = SuiteLedger(exp.store, shared, unit["id"])
                summaries.append(exp.run(resume=exp.store.get("meta", "manifest") is not None))
                owned(coverage="partial")
                state.event(key, "unit_complete", {"run": unit["id"]})
        boundary("report")
        result = {"version": "suite-report-1", "suite": spec["suite"], "unit": "model tokens" if spec.get("live") else "UTF-8 bytes",
                  "mode": "live" if spec.get("live") else "scripted decisions", "native": spec["native"],
                  "api_cny": sum(s.get("real_api_cny", 0) for s in summaries), "rows": [],
                  "note": "Budget sweep regenerates messages at each cap. Fixture responses do not demonstrate model gains."}
        for unit, summary in zip(spec["units"], summaries):
            for g in summary["metrics"]:
                result["rows"].append({"run": unit["id"], "cap": unit["cap"], "replicate": unit["replicate"], **g})
        save_json(directory / "report.json", result)
        quality = "needs_review" if any(r.get("incomplete_or_invalid") or r.get("uncertain_cases") for r in result["rows"]) else "pass"
        owned(execution_status="succeeded", phase="report", coverage="complete", quality_status=quality, lease_until=time.time())
        state.event(key, "complete", {"quality": quality, "api_cny": result["api_cny"]})
    except Exception as exc:
        if not lost.is_set():
            current = state.job(key)
            status = {"pausing": "paused", "cancelling": "cancelled"}.get(current["execution_status"], "failed")
            coverage = "partial" if any((state.root / "runs" / u["id"] / "run.sqlite").exists() for u in spec["units"]) else "none"
            try:
                owned(execution_status=status, coverage=coverage, error=f"{type(exc).__name__}: {exc}"[:500],
                      stop_reason="user" if status in {"paused", "cancelled"} else "budget" if isinstance(exc, BudgetExceeded) else "infrastructure", lease_until=time.time())
                state.event(key, "stopped", {"status": status, "error_type": type(exc).__name__})
            except ValueError:
                pass
    finally:
        done.set()
        thread.join(timeout=4)


def run_worker(root, once=False, live_authorized=False, target=None):
    state = State(root)
    owner = uuid.uuid4().hex
    while True:
        job = state.claim(owner, live_authorized=live_authorized, target=target)
        if job:
            execute(state, job)
        elif target and state.job(target)["execution_status"] == "queued":
            time.sleep(1)
            continue
        elif once:
            return
        else:
            time.sleep(1)
        if once:
            return
