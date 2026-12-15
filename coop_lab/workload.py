"""A controlled CPU CLI workload, not an external repository benchmark.

All work is real hashing/parsing, not sleep. The parent checks functionality.
The JSON stdin interface deliberately accepts data, never executable code.
"""
import hashlib
import json
import sys


def execute(state, action, weights):
    # Model costly command metadata, a plugin hook and configuration validation.
    output = {}
    for index, name in enumerate(("metadata", "plugin", "config")):
        skip = action == ("skip_metadata", "skip_plugin", "reuse_config")[index]
        if not skip:
            data = json.dumps({"component": name, "revision": state["revision"]}, sort_keys=True).encode()
            hashlib.pbkdf2_hmac("sha256", data, b"controlled-cli-v1", int(weights[index]))
        if name == "metadata":
            output[name] = "ready" if not state["needs_metadata"] or not skip else "missing"
        elif name == "plugin":
            output[name] = "ready" if not state["needs_plugin"] or not skip else "missing"
        else:
            output[name] = state["cached_revision"] if skip else state["revision"]
    return output


if __name__ == "__main__":
    request = json.load(sys.stdin)
    if "--phase" in sys.argv:
        import time
        start = time.perf_counter_ns()
        result = execute(request["state"], request["action"], request["weights"])
        print(json.dumps([result, (time.perf_counter_ns()-start)/1e6]))
    else:
        print(json.dumps(execute(request["state"], request["action"], request["weights"])))
