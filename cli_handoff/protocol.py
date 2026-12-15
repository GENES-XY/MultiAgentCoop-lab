"""Frozen communication protocol for the CPU CLI handoff pilot."""
from copy import deepcopy
import math
from pathlib import Path

import yaml

from pilot.config import canonical

VERSION = "cli-handoff-v1"
ARMS = ("self", "free", "targeted")
KINDS = frozenset({"finding", "condition", "result", "other"})
HIDDEN_KEYS = frozenset({"oracle", "target_results", "hidden_results", "ground_truth",
                         "evaluation_table", "best_candidate", "private_evaluation"})


def default_config():
    model = {"name": "SET_EXACT_MODEL_BEFORE_LIVE", "temperature": 0.2,
             "max_tokens": 1024, "input_price": 5.0, "output_price": 20.0}
    return {
        "protocol_version": VERSION,
        "pricing_verified": False,
        "api": {"base_url": "https://api.deepseek.com/v1", "key_env": "CLI_HANDOFF_API_KEY",
                "timeout_seconds": 90, "concurrency": 4, "max_input_bytes": 48000,
                "max_retries": 1},
        "models": {name: deepcopy(model) for name in ("investigator", "summarizer", "receiver")},
        "budget": {"operating_cny": 40.0, "hard_cny": 50.0,
                   "stages": {"explore": 8.0, "summarize": 16.0, "decide": 16.0},
                   "max_requests": 1200, "max_hours": 48},
        "protocol": {"message_tokens": 300, "steps": 3, "repeats": 2,
                     "ablation_cases": ["test-0", "test-1", "test-2", "test-3"], "seed": 42},
        "benchmark": {"python": "python", "repeats": 7, "timeout_seconds": 30,
                      "min_speedup": 0.05},
        "tokenizer": {"path": None, "python": None},
    }


def _number(value, name, minimum=0, integer=False):
    if type(value) not in (int, float) or not math.isfinite(value) or value < minimum:
        raise ValueError(f"Invalid numeric configuration: {name}")
    if integer and type(value) is not int:
        raise ValueError(f"Integer required: {name}")


def _reject_credentials(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key.lower() in {"api_key", "secret", "password", "authorization", "access_token"}:
                raise ValueError("Credentials must be supplied through the named environment variable")
            _reject_credentials(child)
    elif isinstance(value, list):
        for child in value:
            _reject_credentials(child)


def load_config(path=None):
    cfg = default_config() if path is None else yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(cfg, dict):
        raise ValueError("Configuration must be a mapping")
    _reject_credentials(cfg)
    if cfg.get("protocol_version") != VERSION:
        raise ValueError("Unsupported protocol version")
    if type(cfg.get("pricing_verified")) is not bool:
        raise ValueError("pricing_verified must be a boolean")
    try:
        api, budget, protocol = cfg["api"], cfg["budget"], cfg["protocol"]
        if not api["base_url"].startswith("https://") or not api["key_env"]:
            raise ValueError("Use an HTTPS endpoint and a credential environment variable name")
        for name in ("timeout_seconds", "concurrency", "max_input_bytes"):
            _number(api[name], "api." + name, 1, integer=name != "timeout_seconds")
        _number(api["max_retries"], "api.max_retries", integer=True)
        for name in ("operating_cny", "hard_cny", "max_hours"):
            _number(budget[name], "budget." + name, 0.000001)
        _number(budget["max_requests"], "budget.max_requests", 1, integer=True)
        if budget["operating_cny"] > budget["hard_cny"]:
            raise ValueError("Operating allowance exceeds hard budget")
        if set(budget["stages"]) != {"explore", "summarize", "decide"}:
            raise ValueError("Expected explore/summarize/decide budget stages")
        for name, limit in budget["stages"].items():
            _number(limit, "budget.stages." + name)
        if sum(budget["stages"].values()) > budget["operating_cny"] + 1e-9:
            raise ValueError("Stage allowances exceed operating allowance")
        if set(cfg["models"]) != {"investigator", "summarizer", "receiver"}:
            raise ValueError("Expected investigator/summarizer/receiver model roles")
        for role, model in cfg["models"].items():
            if not isinstance(model["name"], str) or not model["name"].strip():
                raise ValueError("A model name is required")
            for name in ("input_price", "output_price", "temperature"):
                _number(model[name], role + "." + name)
            _number(model["max_tokens"], role + ".max_tokens", 1, integer=True)
        for name in ("message_tokens", "steps", "repeats"):
            _number(protocol[name], "protocol." + name, 1, integer=True)
        _number(protocol["seed"], "protocol.seed", integer=True)
        if protocol["steps"] > 3:
            raise ValueError("The pilot permits at most three receiver trials")
        ids = protocol["ablation_cases"]
        valid_ids = {case["id"] for case in cases() if case["split"] == "test"}
        if not isinstance(ids, list) or len(ids) != len(set(ids)) or not set(ids) <= valid_ids:
            raise ValueError("Ablation cases must be unique preregistered test cases")
        bench = cfg["benchmark"]
        if not isinstance(bench["python"], str) or not bench["python"]:
            raise ValueError("Benchmark interpreter is required")
        _number(bench["repeats"], "benchmark.repeats", 1, integer=True)
        _number(bench["timeout_seconds"], "benchmark.timeout_seconds", 0.001)
        _number(bench["min_speedup"], "benchmark.min_speedup")
        if bench["min_speedup"] >= 1:
            raise ValueError("min_speedup must be below one")
        if set(cfg["tokenizer"]) != {"path", "python"}:
            raise ValueError("Expected tokenizer path and python")
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Missing or malformed pilot configuration") from exc
    return cfg


def cases():
    result = [dict(id="dev-0", split="dev", mode="collect", requires_plugin=False, variant=0),
              dict(id="dev-1", split="dev", mode="run", requires_plugin=True, variant=1)]
    for index, mode in enumerate(("help", "help", "collect", "collect", "run", "run")):
        result.append(dict(id=f"test-{index}", split="test", mode=mode,
                           requires_plugin=bool(index % 2), variant=index + 2))
    return result


def make_source_case(case):
    value = deepcopy(case)
    value.update(id=case["id"] + "-source", mode="collect" if case["mode"] == "help" else "help",
                 requires_plugin=False)
    return value


def _check_public(value):
    if isinstance(value, dict):
        if HIDDEN_KEYS.intersection(value):
            raise ValueError("Hidden evaluator information cannot enter model input")
        for child in value.values():
            _check_public(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            _check_public(child)


def _messages(system, packet):
    _check_public(packet)
    return [{"role": "system", "content": system},
            {"role": "user", "content": canonical(packet)}]


SUMMARY_SYSTEM = """Write an accurate, high-quality handoff that helps the receiver choose the next useful experiment. You have the same evidence, current task, previously delivered records, and message budget as other summarizers. Decide which facts matter most. You may include applicability conditions, measured outcomes, failed attempts, uncertainty, and counterexamples when useful. Use only supplied evidence and English prose. Return exactly a JSON object with a blocks list. Each block has kind (finding, condition, result, or other), text, and evidence_ids (a list of supplied evidence IDs). Kind labels are audit metadata and are hidden from the receiver. The final visible message concatenates block text and [evidence IDs]; all visible characters count toward the supplied token allowance. Do not add filler or pad short messages. A citation records provenance, not a guarantee that an interpretation is correct."""


def summary_messages(packet, arm, phase, draft=None):
    if arm not in {"free", "targeted"} or phase not in {"draft", "revise"}:
        raise ValueError("Unknown summary arm or phase")
    system = SUMMARY_SYSTEM
    if arm == "targeted":
        system += " Prioritize measured outcomes the receiver has not received, and conditions whose differences could change whether an outcome applies. Check the current task and already delivered evidence before spending space on a fact. Preserve uncertainty about transfer."
    else:
        system += " Freely choose the most informative content and organization for this receiver and task."
    visible = deepcopy(packet)
    if phase == "revise":
        system += " Revise the draft once for fidelity, relevance, clarity and the visible token allowance. You may keep a strong draft. Return the same JSON format."
        visible["draft"] = draft
    return _messages(system, visible)


def receiver_messages(packet):
    if {"arm", "condition_name", "policy_name"}.intersection(packet):
        raise ValueError("Receiver inputs must hide treatment names")
    return _messages("Choose the next useful experiment for the current task using only visible evidence. You decide independently. Return JSON with action (one candidate ID or stop), reason (a brief verifiable explanation), and evidence_ids (the evidence you relied on). Respect prior trial results and the remaining trial allowance. A prior success under different conditions needs verification before reuse. Do not infer missing measurements.", packet)


def investigator_messages(packet):
    return _messages("Investigate the assigned CLI performance direction. Choose one allowed next experiment using the visible observations. Return JSON with action (an allowed candidate ID) and reason (a brief verifiable explanation). Judge timing together with the command and required behavior. Do not invent measurements.", packet)


def validate_summary(value, evidence_ids):
    if not isinstance(value, dict) or set(value) != {"blocks"} or not isinstance(value["blocks"], list):
        raise ValueError("Summary requires exactly a blocks list")
    if not 1 <= len(value["blocks"]) <= 16:
        raise ValueError("Summary requires one to sixteen blocks")
    if not isinstance(evidence_ids, (list, tuple, set, frozenset)) or any(
            not isinstance(item, str) or not item for item in evidence_ids):
        raise ValueError("Available evidence IDs must be nonempty strings")
    allowed = set(evidence_ids)
    for block in value["blocks"]:
        if not isinstance(block, dict) or set(block) != {"kind", "text", "evidence_ids"}:
            raise ValueError("Invalid summary block fields")
        if (not isinstance(block["kind"], str) or block["kind"] not in KINDS
                or not isinstance(block["text"], str) or not block["text"].strip()):
            raise ValueError("Invalid summary content")
        refs = block["evidence_ids"]
        if not isinstance(refs, list) or not refs or any(not isinstance(x, str) or not x for x in refs):
            raise ValueError("Every block needs evidence references")
        if len(refs) != len(set(refs)) or not set(refs) <= allowed:
            raise ValueError("Unknown or repeated evidence reference")
    return deepcopy(value)


def render_summary(value):
    return "\n".join(block["text"].strip() + " [" + ", ".join(block["evidence_ids"]) + "]"
                     for block in value["blocks"])


def ablate(summary, field, replacement=None):
    if field not in {"condition", "result"}:
        raise ValueError("Only condition/result ablations are registered")
    blocks = [deepcopy(block) for block in summary["blocks"] if block["kind"] != field]
    if replacement is not None:
        replacements = replacement["blocks"] if isinstance(replacement, dict) and "blocks" in replacement else [replacement]
        blocks.extend(deepcopy(replacements))
    return {"blocks": blocks}
