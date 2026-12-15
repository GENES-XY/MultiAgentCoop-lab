"""Frozen paired handoffs, autonomous receivers and delayed complete audits."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import platform
import sys
import time
import threading

from cli_handoff.caller import Caller, TokenCounter
from pilot.config import canonical, digest
from pilot.store import Store, run_lock
from . import VERSION
from . import benchmark, protocol, plugins, interface
from .quota import TrajectoryBudgetExceeded


def save_json(path, body):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


class LockedCounter:
    def __init__(self, counter):
        self.counter, self.lock = counter, threading.Lock()

    def count(self, text):
        with self.lock:
            return self.counter.count(text)


class FixtureTransport:
    """A transparent script, not a simulation of LLM quality or mechanism gains."""
    def __init__(self):
        self.count = 0

    def __call__(self, payload, context):
        self.count += 1
        packet = json.loads(payload["messages"][1]["content"])
        if context["operation"] == "summarize":
            # Identical output across strategies on purpose: never manufacture a win.
            body = {"text": "[S01] A failed source trial has limited scope. Check the current requirements before reusing it.",
                    "evidence_ids": ["S01"]}
        else:
            body = {"action": next(iter(packet["available_actions"]), "stop"),
                    "reason": "Offline scripted choice; this is not a model judgment.", "evidence_ids": [],
                    "excluded_actions": []}
        text = canonical(body)
        return {"id": "fixture-" + digest(payload), "model": "offline-script",
                "choices": [{"finish_reason": "stop", "message": {"content": text}}],
                "usage": {"prompt_tokens": len(canonical(payload).encode()) // 3 + 1,
                          "completion_tokens": len(text.encode()) // 3 + 1}}


def strategy_specs(arms, registry):
    result = {}
    for arm in arms:
        if arm in protocol.ARMS:
            result[arm] = {"id": arm, "name": protocol.ARMS[arm], "kind": "builtin",
                           "source": protocol.INSTRUCTIONS.get(arm, "")}
        else:
            if not arm.startswith("user-") or any(c not in "user-0123456789abcdef" for c in arm):
                raise ValueError("Invalid strategy ID")
            item = json.loads((Path(registry) / (arm + ".json")).read_text(encoding="utf-8"))
            original = {k: item[k] for k in ("name", "kind", "source")}
            if item["id"] != arm or item["sha256"] != digest(original) or arm != "user-" + digest(original)[:16]:
                raise ValueError("Strategy content hash mismatch")
            result[arm] = item
    return result


class Experiment:
    def __init__(self, directory, cfg, *, native=False, live=False, registry=None, transport=None):
        self.path, self.cfg, self.native, self.live = Path(directory), deepcopy(cfg), native, live
        self.registry = registry or self.path.parent.parent / "strategies"
        self.transport = transport
        self.callers = threading.local()
        self.execution_lock = threading.Lock()
        self.benchmark = benchmark
        self.explicit_interface = cfg["lab"].get("interface") == interface.VERSION
        if cfg["lab"].get("benchmark") == "cli-transfer-v2":
            from . import benchmark_v2
            self.benchmark = benchmark_v2
        if live and not native:
            raise ValueError("Paid runs require real CPU execution; fixture timing cannot support live research")
        self.path.mkdir(parents=True, exist_ok=True)
        if cfg["lab"].get("trajectory_cny"):
            from .quota import QuotaStore
            self.store = QuotaStore(self.path / "run.sqlite", cfg["budget"], cfg["lab"]["trajectory_cny"])
        else:
            self.store = Store(self.path / "run.sqlite", cfg["budget"])

    def cached(self, kind, key, function):
        value = self.store.get(kind, key)
        if value is None:
            value = function()
            self.store.put_once(kind, key, value)
        return value

    def ask(self, logical, role, messages, stage):
        logical = {**logical, "replicate_id": self.cfg["lab"]["replicate_id"]}
        model = self.cfg["models"][role]
        payload = {"model": model["name"], "messages": messages,
                   "temperature": model["temperature"], "max_tokens": model["max_tokens"]}
        for key in ("enable_thinking", "thinking", "reasoning_effort"):
            if key in model:
                payload[key] = model[key]
        request_key = digest({"logical_key": logical, "payload": payload})
        self.store.put_once("dispatch", request_key, {"logical": logical, "request_key": request_key})
        if self.cfg["lab"].get("model_concurrency", 1) == 1:
            caller = self.caller
        else:
            if not hasattr(self.callers, "caller"):
                self.callers.caller = Caller(self.cfg, self.store, live=self.live,
                    transport=self.transport or (None if self.live else FixtureTransport()))
            caller = self.callers.caller
        return caller.ask(logical, role, messages, stage, "summarize" if role == "summarizer" else "receive")

    def each_strategy(self, specs, function):
        workers = self.cfg["lab"].get("model_concurrency", 1)
        if workers == 1:
            for spec in specs.values():
                function(spec)
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                # Every submitted request remains charged, including a sibling
                # that finishes after an error in another future.
                list(pool.map(function, specs.values()))

    def source_packet(self, case):
        evidence = []
        for source in self.benchmark.sources(case):
            identity = case["root"] if self.benchmark is not benchmark else case["id"]
            key = identity + "/" + source["id"]
            result = self.cached("source_execution", key, lambda s=source: self.benchmark.compare(
                s["state"], s["action"], case["private"]["weights"], self.cfg["benchmark"], self.native))
            public_result = (interface.public_result(result, source["action"]) if self.explicit_interface else
                             {k: result.get(k) for k in ("status", "valid", "effective", "speedup", "uncertain")})
            evidence.append({**source, "result": public_result, "receipt": digest(result)})
        # The receiver's own note is shared by all arms. Others' logs stay in the handoff.
        own = [evidence[2 * case["private"]["direction"]]]
        task = "Reduce CLI startup time while preserving required outputs."
        if self.benchmark is not benchmark:
            task = (f"Find a functionally correct CLI component optimization with paired measured speedup above "
                    f"{self.cfg['benchmark']['min_speedup']:.0%}; interpreter launch is excluded. "
                    f"You have at most {self.cfg['protocol']['steps']} validation trials. "
                    "Safe but smaller improvements do not meet the objective. Stop if no worthwhile option is justified.")
        packet = {"task": task,
                "current_state": case["visible_state"], "own_notes": own,
                "evidence": evidence, "available_actions": self.benchmark.ACTIONS,
                "message_budget": self.cfg["protocol"]["message_tokens"]}
        if self.explicit_interface:
            packet.update(interface_version=interface.VERSION, measurement_definition=interface.UNITS)
            packet["task"] = (f"Find a functionally correct CLI component optimization saving more than "
                              f"{100 * self.cfg['benchmark']['min_speedup']:g} percent of baseline time "
                              "(time_reduction_pct). Require the lower paired interval bound above this threshold; "
                              "interpreter launch is excluded. "
                              f"You have at most {self.cfg['protocol']['steps']} validation trials. "
                              'Safe but smaller savings do not meet the objective. Use action "stop" if no worthwhile option is justified.')
            if self.cfg["lab"].get("target_trial_required"):
                packet["task"] += (" All S-prefixed evidence describes earlier source trials, not executions on this target. "
                                   "No optimization is applied initially. To adopt an optimization and succeed on this target, "
                                   "choose its action and obtain a successful current-target validation. "
                                   'Choosing "stop" ends the target without applying or adopting any new optimization, '
                                   "even if the reason names a promising action or source evidence already shows it works. "
                                   "Do not stop merely because a source trial succeeded; stop when no remaining action is worth validating.")
        return packet

    def message(self, case, spec, packet):
        arm = spec["id"]
        key = case["id"] + "/" + arm
        if self.store.get("messages", key) is not None:
            return
        if arm in {"self", "rule"}:
            self.store.put_once("messages", key, {"valid": True, "text": "", "raw_length": 0,
                                                 "delivered_length": 0, "evidence_ids": [], "errors": []})
            return
        preferences = None
        instruction = spec["source"]
        if spec["kind"] == "python" or arm == "boundary":
            def organize():
                started = time.perf_counter()
                ranking_packet = deepcopy(packet)
                if self.explicit_interface:
                    # Preserve the existing ranking's exact raw numeric inputs. No legacy units reach the model.
                    for row in ranking_packet["evidence"]:
                        raw = self.store.get("source_execution", case["root"] + "/" + row["id"])
                        row["result"]["speedup"] = raw.get("speedup")
                selected = (self.benchmark.organize(ranking_packet) if arm == "boundary" and self.benchmark is not benchmark
                            else plugins.run_plugin(plugins.EXAMPLE if arm == "boundary" else spec["source"], packet))
                return {**selected, "cpu_seconds": time.perf_counter() - started, "input_hash": digest(packet)}
            selected = self.cached("plugin", key, organize)
            instruction, preferences = selected["instruction"], selected["evidence_ids"]
        draft = self.ask({"case": case["id"], "arm": arm, "phase": "draft"}, "summarizer",
                         protocol.summary_messages(packet, instruction, preferences=preferences), "summarize")
        feedback = protocol.validate_message(draft, packet["evidence"], self.counter, packet["message_budget"])
        final = self.ask({"case": case["id"], "arm": arm, "phase": "revision"}, "summarizer",
                         protocol.summary_messages(packet, instruction, draft["value"],
                                                   {k: feedback[k] for k in ("valid", "errors", "raw_length", "cap")},
                                                   preferences), "summarize")
        validation = protocol.validate_message(final, packet["evidence"], self.counter, packet["message_budget"])
        self.store.put_once("messages", key, {**validation,
                             "delivered_length": validation["raw_length"] if validation["valid"] else None,
                             "draft_request": draft["request_key"], "final_request": final["request_key"]})

    def target_execution(self, case, action):
        with self.execution_lock:
            return self.cached("selected_execution", case["id"] + "/" + action, lambda: self.benchmark.compare(
                case["visible_state"], action, case["private"]["weights"], self.cfg["benchmark"], self.native))

    def receive(self, case, spec, packet):
        arm, case_id = spec["id"], case["id"]
        key = case_id + "/" + arm
        if self.store.get("trajectories", key):
            return
        message = self.store.get("messages", key)
        trace = {"case_id": case_id, "root": case["root"], "arm": arm, "steps": [], "status": "complete"}
        if not message["valid"]:
            trace["status"] = "invalid_message"
            self.store.put_once("trajectories", key, trace)
            return
        available, feedback = dict(self.benchmark.ACTIONS), []
        for step in range(self.cfg["protocol"]["steps"]):
            visible = {k: deepcopy(packet[k]) for k in ("task", "current_state", "own_notes")}
            visible.update(handoff=message["text"], available_actions=dict(available), trial_feedback=deepcopy(feedback))
            allowed_ids = set(message.get("evidence_ids", [])) | {e["id"] for e in packet["own_notes"]}
            if self.explicit_interface:
                visible.update(interface_version=interface.VERSION, measurement_definition=interface.UNITS,
                               decision_contract=interface.decision_contract(available, allowed_ids, feedback))
                if self.cfg["lab"].get("target_trial_required"):
                    visible["decision_contract"].update(
                        current_target_trials_completed=len(feedback),
                        current_target_successful_validation=False,
                        stop_outcome="End this target without applying or adopting any new optimization. Mentioning one in reason does not execute it.",
                        success_requirement="Choose the optimization action to validate it on this target. Source evidence is prior experience, not completed work on this target.",
                    )
                allowed_ids = set(visible["decision_contract"]["allowed_evidence_ids"])
            if arm == "rule":
                action = self.benchmark.rule_action(case["visible_state"])
                if action not in available:
                    action = "stop"
                decision = {"action": action, "reason": "Fixed condition rule; no language-model call", "evidence_ids": [],
                            "excluded_actions": []}
                request_key = None
            else:
                try:
                    answer = self.ask({"case": case_id, "arm": arm, "phase": "receive", "step": step},
                                      "receiver", protocol.receiver_messages(visible), "decide")
                except TrajectoryBudgetExceeded:
                    trace["status"] = "trajectory_budget_exhausted"
                    break
                decision, request_key = answer["value"], answer["request_key"]
            action = decision.get("action")
            excluded = decision.get("excluded_actions", [])
            citations = decision.get("evidence_ids", [])
            errors = interface.decision_errors(decision, available, self.benchmark.ACTIONS, allowed_ids) if self.explicit_interface else []
            if (errors or not isinstance(action, str) or (action not in available and action != "stop") or
                    not isinstance(decision.get("reason"), str) or not isinstance(excluded, list) or
                    any(not isinstance(a, str) or a not in self.benchmark.ACTIONS or a == action for a in excluded) or
                    not isinstance(citations, list) or any(not isinstance(x, str) or x not in allowed_ids for x in citations)):
                trace.update(status="invalid_decision")
                trace["steps"].append({"visible": visible, "decision": decision, "request_key": request_key,
                                       "result": None, "validation_errors": errors})
                break
            result = self.target_execution(case, action) if action != "stop" else None
            trace["steps"].append({"visible": visible, "decision": decision,
                                   "request_key": request_key, "result": result})
            if result and result["status"] == "infrastructure_failure":
                trace["status"] = "infrastructure_failure"
                break
            if action == "stop" or (result and result["effective"] is True):
                break
            del available[action]
            if self.explicit_interface:
                feedback.append({"id": f"T{step + 1:02d}", "action": action,
                                 **interface.public_result(result, action)})
            else:
                feedback.append({"action": action, **{k: result.get(k) for k in
                                ("status", "valid", "speedup", "effective", "uncertain")}})
        self.store.put_once("trajectories", key, trace)

    def run(self, resume=False):
        with run_lock(self.path), TokenCounter(self.cfg["tokenizer"], live=self.live) as counter:
            self.counter = LockedCounter(counter)
            specs = strategy_specs(self.cfg["lab"]["arms"], self.registry)
            manifest = {"version": VERSION, "code_hash": protocol.code_hash(), "config": self.cfg,
                        "strategies": specs, "cases": self.benchmark.cases(self.cfg["lab"]["split"], self.cfg["lab"]["roots"]),
                        "mode": "live" if self.live else "fixture", "native": self.native,
                        "tokenizer": counter.identity, "runtime": {"python": sys.version, "system": platform.platform()}}
            if self.store.get("meta", "manifest") is not None and not resume:
                raise ValueError("Existing run: explicitly pass --resume or choose a new directory")
            self.store.put_once("meta", "manifest", manifest)
            save_json(self.path / "manifest.json", manifest)
            self.store.recover_pending()
            self.caller = Caller(self.cfg, self.store, live=self.live,
                                 transport=self.transport or (None if self.live else FixtureTransport()))
            try:
                for case in manifest["cases"]:
                    if (self.path / "STOP").exists():
                        raise InterruptedError("Stopped at a completed-case boundary")
                    self.store.set_status({"phase": "source_evidence", "case": case["id"]})
                    packet = self.cached("packets", case["id"], lambda c=case: self.source_packet(c))
                    if self.live and any(e["result"]["status"] == "infrastructure_failure" for e in packet["evidence"]):
                        raise ValueError("Source executor failed; resolve infrastructure before paid comparisons")
                    self.store.set_status({"phase": "messages", "case": case["id"]})
                    def send(spec):
                        try:
                            self.message(case, spec, packet)
                        except TrajectoryBudgetExceeded:
                            self.store.put_once("messages", case["id"] + "/" + spec["id"], {
                                "valid": False, "text": "", "raw_length": 0, "delivered_length": None,
                                "evidence_ids": [], "errors": ["trajectory_budget_exhausted"]})
                    self.each_strategy(specs, send)
                    print(json.dumps({"phase": "messages", "case": case["id"], "completed": True}), flush=True)
                self.cached("freeze", "messages", lambda: {"hash": digest(self.store.records("messages")), "time_unix": time.time()})
                for case in manifest["cases"]:
                    if (self.path / "STOP").exists():
                        raise InterruptedError("Stopped at a completed-case boundary")
                    self.store.set_status({"phase": "receiver", "case": case["id"]})
                    self.each_strategy(specs, lambda spec: self.receive(case, spec, self.store.get("packets", case["id"])))
                    print(json.dumps({"phase": "receiver", "case": case["id"], "completed": True}), flush=True)
                self.cached("freeze", "decisions", lambda: {"hash": digest(self.store.records("trajectories")), "time_unix": time.time()})
                # Only here may unchosen target outcomes be opened for final audit.
                for case in manifest["cases"]:
                    self.store.set_status({"phase": "audit", "case": case["id"]})
                    audit = {a: self.target_execution(case, a) for a in self.benchmark.ACTIONS}
                    self.store.put_once("audit", case["id"], audit)
                self.store.set_status({"phase": "complete"})
            except Exception as exc:
                # Exceptions may include raw user/model text; persist type only here.
                self.store.set_status({"phase": "interrupted", "error_type": type(exc).__name__})
                raise
            from .report import build_report
            return build_report(self.path)
