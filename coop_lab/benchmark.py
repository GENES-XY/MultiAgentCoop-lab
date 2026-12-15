"""Frozen same-state cases and private, independently executable CPU scoring."""
from copy import deepcopy
import json
import os
from pathlib import Path
import random
import statistics
import subprocess
import time

from pilot.config import digest

ACTIONS = {"skip_metadata": "Skip command metadata construction (unsafe when required)",
           "skip_plugin": "Disable the optional plugin hook (unsafe when required)",
           "reuse_config": "Use cached configuration (unsafe when its revision is stale)"}
CHANGES = ("same", "relevant_change", "irrelevant_change")


def cases(split="dev", roots=2):
    result = []
    for root in range(roots):
        family = f"{split}-root-{root:02d}"
        for index, change in enumerate(CHANGES):
            # Same failure, a relevant reversal, and an irrelevant change.
            state = {"command": "inspect", "needs_metadata": True, "needs_plugin": True,
                     "revision": 2, "cached_revision": 2, "output_color": "plain"}
            direction = root % 3
            if direction == 1:
                state.update(needs_metadata=False, cached_revision=1)
            if direction == 2:
                state.update(needs_plugin=False, cached_revision=1)
            if change == "relevant_change":
                state[("needs_metadata", "needs_plugin", "cached_revision")[direction]] = (False, False, 2)[direction]
            if change == "irrelevant_change":
                state["output_color"] = "color"
            case_id = f"{family}-{index}"
            result.append({"id": case_id, "root": family, "split": split,
                           "visible_state": state,
                           "private": {"change": change, "direction": direction,
                                       "weights": [30000 + 8000 * ((root + k + (7 if split == 'test' else 0)) % 4)
                                                   for k in range(3)]}})
    return result


def clean_env():
    return {key: value for key, value in os.environ.items()
            if key.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "LANG", "LC_ALL"}}


def measure(state, action, weights, cfg, native):
    if not native:
        from .workload import execute
        result = execute(state, action, [1, 1, 1])
        skipped = list(ACTIONS).index(action) if action in ACTIONS else -1
        return {"status": "ok", "output": result, "median_ms": 10 + sum(
            w / 1000 for i, w in enumerate(weights) if i != skipped),
            "samples_ms": [], "mode": "synthetic_timing", "wall_seconds": 0.0}
    flags=["-I","-S"] if cfg.get("no_site") else ["-I"]
    phase = ["--phase"] if cfg.get("phase") else []
    times, outputs, work = [], [], []
    started = time.monotonic()
    try:
        for _ in range(cfg["repeats"]):
            begin = time.perf_counter()
            call = subprocess.run([cfg["python"], *flags, str(Path(__file__).with_name("workload.py")), *phase],
                                  input=json.dumps({"state": state, "action": action, "weights": weights}),
                                  text=True, capture_output=True, timeout=cfg["timeout_seconds"], env=clean_env())
            times.append((time.perf_counter() - begin) * 1000)
            if call.returncode:
                return {"status": "infrastructure_failure", "error": call.stderr[-1500:]}
            value = json.loads(call.stdout)
            if phase:
                value, elapsed = value
                work.append(elapsed)
            outputs.append(value)
        if any(x != outputs[0] for x in outputs):
            return {"status": "infrastructure_failure", "error": "Non-deterministic functional result"}
        return {"status": "ok", "output": outputs[0], "median_ms": statistics.median(times),
                "samples_ms": times, **({"work_ms": work} if phase else {}), "mode": "native_cpu", "wall_seconds": time.monotonic() - started}
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "wall_seconds": time.monotonic() - started}
    except (OSError, ValueError) as exc:
        return {"status": "infrastructure_failure", "error": str(exc)}


def compare(state, action, weights, cfg, native):
    # Rotate order deterministically, and retain all elapsed samples.
    order = ["baseline", action]
    random.Random(digest([state, action, weights])).shuffle(order)
    warmup={}
    if native and cfg.get("paired_gate"):
        for a in order:
            warmup[a]=measure(state,a,weights,dict(cfg,repeats=1),True)
            if warmup[a]["status"]!="ok":
                return dict(action=action,warmup=warmup,measurements={},order=[],status="infrastructure_failure",
                            valid=None,effective=None,speedup=None)
    if native and cfg.get("interleave"):
        measured = {}
        record_order = []
        for i in range(cfg["repeats"]):
            for a in (order if i % 2 == 0 else reversed(order)):
                record_order.append(a)
                item = measure(state, a, weights, dict(cfg, repeats=1), True)
                if item["status"] != "ok" or (a in warmup and warmup[a]["output"]!=item["output"]) or (a in measured and measured[a]["output"] != item["output"]):
                    return dict(action=action, measurements=measured, order=record_order, warmup=warmup, failed=item,
                                status="infrastructure_failure", valid=None, effective=None, speedup=None)
                if a not in measured:
                    measured[a] = item
                else:
                    measured[a]["samples_ms"].extend(item["samples_ms"])
                    if cfg.get("phase"):
                        measured[a]["work_ms"].extend(item["work_ms"])
                    measured[a]["wall_seconds"] += item["wall_seconds"]
                    measured[a]["median_ms"] = statistics.median(measured[a]["samples_ms"])
        order = record_order
    else:
        measured = {a: measure(state, a, weights, cfg, native) for a in order}
    base, candidate = measured["baseline"], measured[action]
    record = {"action": action, "measurements": measured, "order": order}
    if any(m["status"] != "ok" for m in measured.values()):
        return {**record, "status": "infrastructure_failure", "valid": None, "effective": None, "speedup": None}
    valid = base["output"] == candidate["output"]
    speedup = 1 - candidate["median_ms"] / base["median_ms"]
    # A noisy positive is not an effective optimization.
    noise = max((max(m["samples_ms"]) - min(m["samples_ms"])) / base["median_ms"]
                if m["samples_ms"] else 0 for m in measured.values())
    uncertain = valid and native and abs(speedup - cfg["min_speedup"]) <= noise
    if warmup:
        ratios=[1-y/x for x,y in zip(base["samples_ms"],candidate["samples_ms"])]
        if len(ratios) not in (10,40):
            raise ValueError("Expected 10 or 40 paired timings")
        # Two-sided sign-test cutoffs: at least 9/10 or 27/40 pairs.
        tail=1 if len(ratios)==10 else 13
        lo,hi=sorted(ratios)[tail],sorted(ratios)[-tail-1]
        record.update(warmup=warmup,paired_speedups=ratios,median_band=[lo,hi],
                      legacy_unknown=uncertain,legacy_speedup=speedup)
        if cfg.get("phase"):
            work=[1-y/x for x,y in zip(base["work_ms"],candidate["work_ms"])]
            low,high=sorted(work)[tail],sorted(work)[-tail-1]
            flag=None if valid and low < cfg["min_speedup"] <= high else valid and low >= cfg["min_speedup"]
            record["work_only"]=dict(speedup=statistics.median(work),effective=flag,band=[low,high])
        speedup=statistics.median(ratios)
        uncertain=valid and lo < cfg["min_speedup"] <= hi
    return {**record, "status": "normal" if valid else "functional_failure", "valid": valid,
            "effective": None if uncertain else valid and speedup >= cfg["min_speedup"],
            "uncertain": uncertain, "speedup": speedup, "noise_range": noise}


def sources(case):
    records = []
    for direction, action in enumerate(ACTIONS):
        for outcome in ("failed", "passed"):
            state = deepcopy(case["visible_state"])
            key = ("needs_metadata", "needs_plugin", "cached_revision")[direction]
            state[key] = (True if outcome == "failed" else False) if direction < 2 else (1 if outcome == "failed" else 2)
            records.append({"id": f"S{len(records)+1:02d}", "agent": f"explorer-{direction+1}",
                            "state": state, "action": action})
    return records


def rule_action(state):
    # Strong trivial boundary rule, deliberately included to reveal a weak task.
    eligible = [not state["needs_metadata"], not state["needs_plugin"],
                state["cached_revision"] == state["revision"]]
    return next((a for a, ok in zip(ACTIONS, eligible) if ok), "stop")
