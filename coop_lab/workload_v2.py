"""Controlled CLI component workload; no sleeping, credentials or generated code.

Primary timing excludes interpreter launch and fixture preparation. Cold process
elapsed time is retained separately and is NOT claimed as a startup speedup.
"""
import hashlib
import json
import sys
import time


ACTIONS = ("lazy_metadata", "cache_metadata", "lazy_plugins", "cache_plugins",
           "defer_config", "cache_config")


def execute(state, action, weights):
    output = {}
    needed = (state["command"] == "complete", state["plugin_set"] == "tenant",
              state["config_mode"] == "project")
    actual = (state["build"], state["plugin_revision"],
              (state["config_revision"], state["profile"]))
    cached = (state["cached_build"], state["cached_plugin_revision"],
              (state["cached_config_revision"], state["cached_profile"]))
    for i, name in enumerate(("metadata", "plugins", "config")):
        lazy, cache = ACTIONS[2 * i:2 * i + 2]
        if action not in (lazy, cache):
            # Fixed CPU service work, deliberately not a simulation of a real repo.
            hashlib.pbkdf2_hmac("sha256", name.encode(), b"cli-component-v2", weights[i])
            value = actual[i]
        else:
            value = None if action == lazy else cached[i]
        output[name] = value if needed[i] else "unused"
    return output


def paired(request):
    state, action, weights = (request[k] for k in ("state", "action", "weights"))
    reference = execute(state, "baseline", weights)
    execute(state, action, weights)  # warm-up; excluded, identical for every arm
    pairs = []
    for index in range(request["repeats"]):
        order = ["baseline", action]
        # Random initial orientation and alternating AB/BA limit linear drift.
        if (index + request["seed"]) % 2:
            order.reverse()
        samples = {}
        for name in order:
            begin, cpu = time.perf_counter_ns(), time.process_time_ns()
            value = execute(state, name, weights)
            samples[name] = {"wall_ms": (time.perf_counter_ns() - begin) / 1e6,
                             "cpu_ms": (time.process_time_ns() - cpu) / 1e6,
                             "valid": value == reference, "output": value}
        pairs.append({"order": order, "samples": samples})
    return {"pairs": pairs, "reference": reference}


if __name__ == "__main__":
    print(json.dumps(paired(json.load(sys.stdin))))
