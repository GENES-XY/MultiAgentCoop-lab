"""Six optimization choices, fixed source trials, and paired component timing."""
from copy import deepcopy
import json
from pathlib import Path
import random
import statistics
import subprocess
import time

from pilot.config import digest
from .benchmark import clean_env
from .workload_v2 import execute

VERSION = "cli-transfer-v2"
ACTIONS = {
    "lazy_metadata": "Defer construction of command-completion metadata",
    "cache_metadata": "Reuse command metadata from the previous build",
    "lazy_plugins": "Defer initialization of tenant plugin hooks",
    "cache_plugins": "Reuse the previous plugin registry",
    "defer_config": "Use defaults without loading the project configuration",
    "cache_config": "Reuse the saved configuration without revalidation",
}
CONDITIONS = {
    "lazy_metadata": ("command",), "cache_metadata": ("command", "build", "cached_build"),
    "lazy_plugins": ("plugin_set",),
    "cache_plugins": ("plugin_set", "plugin_revision", "cached_plugin_revision"),
    "defer_config": ("config_mode",),
    "cache_config": ("config_mode", "profile", "cached_profile", "config_revision", "cached_config_revision"),
}
CHANGES = ("same_failure", "relevant_reversal", "irrelevant_change")


def base_state(root, split):
    revision = 20 + root * 3 + (100 if split == "test" else 0)
    return {"command": "complete", "build": revision, "cached_build": revision - 1,
            "plugin_set": "tenant", "plugin_revision": revision, "cached_plugin_revision": revision - 1,
            "config_mode": "project", "profile": "team", "cached_profile": "team",
            "config_revision": revision, "cached_config_revision": revision - 1,
            "output_color": "plain"}


def passing(state, direction):
    state = deepcopy(state)
    if direction == 0:
        state["command"] = "status"
    elif direction == 1:
        state["cached_build"] = state["build"]
    elif direction == 2:
        state["plugin_set"] = "stock"
    elif direction == 3:
        state["cached_plugin_revision"] = state["plugin_revision"]
    elif direction == 4:
        state["config_mode"] = "defaults"
    else:
        state["cached_config_revision"] = state["config_revision"]
    return state


def cases(split="dev", roots=6):
    result = []
    for root in range(roots):
        direction = root % 6
        weights = [8000, 8000, 8000]
        weights[direction // 2] = 160000 + root * 4000
        for index, change in enumerate(CHANGES):
            state = base_state(root, split)
            # Other components offer safe but low-value cache optimizations.
            for other in range(3):
                if other != direction // 2:
                    state = passing(state, 2 * other + 1)
            if change == "relevant_reversal":
                state = passing(state, direction)
            if change == "irrelevant_change":
                state["output_color"] = "color"
            family = f"{split}-root-{root:02d}"
            result.append({"id": f"{family}-{index}", "root": family, "split": split,
                           "visible_state": state, "private": {"root_index": root, "direction": direction,
                           "change": change, "weights": weights}})
    return result


def sources(case):
    # Fixed source evidence for all three sibling targets; never derived from the target state.
    state = base_state(case["private"]["root_index"], case["split"])
    result = []
    for direction, action in enumerate(ACTIONS):
        for current in (state, passing(state, direction)):
            result.append({"id": f"S{len(result)+1:02d}", "agent": f"explorer-{direction//2+1}",
                           "state": deepcopy(current), "action": action})
    return result


def rule_action(state):
    # Baseline with no source outcomes: first compatible optimization in fixed order.
    reference = execute(state, "baseline", [1, 1, 1])
    return next((a for a in ACTIONS if execute(state, a, [1, 1, 1]) == reference), "stop")


def summarize_samples(pairs, action, threshold):
    effects = [1 - p["samples"][action]["wall_ms"] / p["samples"]["baseline"]["wall_ms"] for p in pairs]
    # Predeclared paired median bootstrap interval; resamples measurement pairs, not tasks.
    rng = random.Random(2026)
    draws = sorted(statistics.median(rng.choices(effects, k=len(effects))) for _ in range(2000))
    interval = [draws[49], draws[1949]]
    valid = all(p["samples"][action]["valid"] for p in pairs)
    uncertain = valid and interval[0] <= threshold <= interval[1]
    return {"status": "normal" if valid else "functional_failure", "valid": valid,
            "speedup": statistics.median(effects), "speedup_interval": interval,
            "uncertain": uncertain, "effective": None if uncertain else valid and interval[0] > threshold}


def compare(state, action, weights, cfg, native):
    if not native:
        valid = execute(state, action, [1, 1, 1]) == execute(state, "baseline", [1, 1, 1])
        speedup = weights[list(ACTIONS).index(action) // 2] / sum(weights)
        return {"action": action, "status": "normal" if valid else "functional_failure", "valid": valid,
                "speedup": speedup, "uncertain": False, "effective": valid and speedup > cfg["min_speedup"],
                "measurements": {}, "mode": "synthetic_timing"}
    request = {"state": state, "action": action, "weights": weights, "repeats": cfg["repeats"],
               "seed": int(digest([state, action])[:8], 16)}
    started = time.perf_counter()
    try:
        process = subprocess.run([cfg["python"], "-I", str(Path(__file__).with_name("workload_v2.py"))],
                                 input=json.dumps(request), capture_output=True, text=True,
                                 timeout=cfg["timeout_seconds"], env=clean_env())
        if process.returncode:
            raise ValueError(process.stderr[-1000:])
        response = json.loads(process.stdout)
        return {"action": action, **summarize_samples(response["pairs"], action, cfg["min_speedup"]),
                "mode": "paired_component_wall_time", "measurement_scope": "excludes interpreter launch",
                "measurements": {"paired_worker": {**response, "wall_seconds": time.perf_counter() - started}},
                "process_elapsed_ms": (time.perf_counter() - started) * 1000}
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return {"action": action, "status": "infrastructure_failure", "error": type(exc).__name__,
                "valid": None, "effective": None, "speedup": None, "uncertain": True}


def organize(packet):
    """Public-data-only contrast ranking; free summary retains exactly the same logs."""
    ranked = []
    current = packet["current_state"]
    for failed in packet["evidence"]:
        if failed["result"]["valid"] is not False:
            continue
        for passed in packet["evidence"]:
            if passed["action"] != failed["action"] or passed["result"]["valid"] is not True:
                continue
            changed = [k for k in current if failed["state"][k] != passed["state"][k]]
            if not changed:
                continue
            match = all(current[k] == passed["state"][k] for k in changed)
            benefit = passed["result"].get("speedup") or 0
            ranked.append((match, benefit, failed["id"], passed["id"], changed))
    ranked.sort(reverse=True)
    return {"instruction": "Prioritize comparable same-action failure/success contrasts. For each proposed "
            "exclusion, check whether the failure's discriminating condition still holds in the receiver. "
            "Separate functional safety from measured benefit. Say what remains untested; retain the best "
            "justified next trial and a fallback within the message budget. Ranking is a heuristic, not truth.",
            "evidence_ids": [identifier for row in ranked for identifier in row[2:4]],
            "contrasts": [{"failed": r[2], "passed": r[3], "changed": r[4], "target_matches_pass": r[0]}
                          for r in ranked]}
