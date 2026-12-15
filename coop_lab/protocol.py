"""Versioned contracts; no target evaluator data belongs in a model packet."""
from copy import deepcopy
from pathlib import Path
import sys

from cli_handoff.protocol import default_config as base_config, load_config as validate_base
from pilot.config import canonical, digest
from . import VERSION


ARMS = {
    "self": "独自复盘",
    "free": "高质量自由摘要",
    "structured": "普通结构化摘要",
    "boundary": "条件对照经验（候选机制）",
    "rule": "固定条件规则",
}
HIDDEN = {"oracle", "audit", "target_results", "ground_truth", "private", "arm", "strategy_id"}


def default_config():
    cfg = base_config()
    cfg["benchmark"].update(python=sys.executable, repeats=3, timeout_seconds=10)
    cfg["protocol"].update(message_tokens=700, steps=2, repeats=1)
    cfg["lab"] = {"version": VERSION, "split": "dev", "replicate_id": "r0",
                  "arms": list(ARMS), "roots": 2}
    return cfg


def load_config(path=None):
    cfg = validate_base(path) if path else default_config()
    lab = cfg.get("lab", {})
    if lab.get("version") != VERSION or lab.get("split") not in {"dev", "test"}:
        raise ValueError("Expected coop-lab version and dev/test split")
    if type(lab.get("roots")) is not int or not 1 <= lab["roots"] <= 10:
        raise ValueError("roots must be 1..10")
    if not isinstance(lab.get("replicate_id"), str) or not lab["replicate_id"].strip():
        raise ValueError("replicate_id is required")
    if not isinstance(lab.get("arms"), list) or len(set(lab["arms"])) != len(lab["arms"]) or not lab["arms"]:
        raise ValueError("Unique nonempty strategy list required")
    if not 128 <= cfg["protocol"]["message_tokens"] <= 4096:
        raise ValueError("Message allowance must be 128..4096")
    if cfg["protocol"]["repeats"] != 1:
        raise ValueError("Use distinct lab.replicate_id and run directories for independent repetitions")
    if lab.get("benchmark", "cli-transfer-v1") not in {"cli-transfer-v1", "cli-transfer-v2"}:
        raise ValueError("Unknown benchmark version")
    if lab.get("interface", "legacy") not in {"legacy", "explicit-units-v1"}:
        raise ValueError("Unknown public interface version")
    if lab.get("interface") == "explicit-units-v1" and lab.get("benchmark") != "cli-transfer-v2":
        raise ValueError("Explicit units require paired CLI v2 measurements")
    if type(lab.get("target_trial_required", False)) is not bool:
        raise ValueError("target_trial_required must be boolean")
    if lab.get("target_trial_required") and lab.get("interface") != "explicit-units-v1":
        raise ValueError("Target execution contract requires the explicit interface")
    if "trajectory_cny" in lab and (type(lab["trajectory_cny"]) not in (int, float) or lab["trajectory_cny"] <= 0):
        raise ValueError("trajectory_cny must be positive")
    if type(lab.get("model_concurrency", 1)) is not int or not 1 <= lab.get("model_concurrency", 1) <= 4:
        raise ValueError("model_concurrency must be 1..4")
    return cfg


def public_check(value):
    if isinstance(value, dict):
        if HIDDEN.intersection(value):
            raise ValueError("Evaluator/treatment data cannot enter public input")
        for child in value.values():
            public_check(child)
    elif isinstance(value, list):
        for child in value:
            public_check(child)


COMMON = (
    "You are handing off CLI startup investigations. Optimize the receiver's next decision, not prose quality. "
    "Use any relevant conditions, outcomes, counterexamples, uncertainty, failed trials and next-step advice. "
    "You have all source evidence and the receiver's current public state. Do not assume a source failure "
    "generalizes when its conditions change. Cite only supplied short evidence IDs. Return JSON with "
    "text (the complete message including inline [S01] references) and evidence_ids (list). "
    "Respect message_budget, counting the entire transmitted text and references. Do not invent measurements. "
)
INSTRUCTIONS = {
    "free": "Write the strongest freely organized handoff. You may use any structure, including condition contrasts.",
    "structured": "Organize as: observation; tried action; measured outcome; applicability; uncertainty; next step.",
    "boundary": "Prioritize a failed trial and a comparable trial of the SAME action with a different result. "
                "State the changed condition, when the failure applies, when it does not, and what remains unknown. "
                "Do not blacklist an action merely because it failed before.",
}


def summary_messages(packet, instruction, draft=None, feedback=None, preferences=None):
    public_check(packet)
    body = deepcopy(packet)
    if preferences is not None:
        body["selection_preferences"] = preferences
    if draft is not None:
        body.update(draft=draft, validation_feedback=feedback)
    units = ""
    if packet.get("interface_version") == "explicit-units-v1":
        from .interface import UNITS
        units = " " + UNITS + " Always attach percent or ms to reported measurements in the handoff. "
    return [{"role": "system", "content": COMMON + units + instruction},
            {"role": "user", "content": canonical(body)}]


def receiver_messages(packet):
    public_check(packet)
    contract = ""
    if packet.get("interface_version") == "explicit-units-v1":
        from .interface import UNITS
        contract = (" " + UNITS + " Follow decision_contract exactly. action must be one of its action_enum strings. "
                    'Stopping requires the literal string "stop", never null. Cite only individual IDs in '
                    "allowed_evidence_ids, including T-prefixed trial feedback IDs when available. "
                    "Never use citation ranges, action names or feedback paths as IDs.")
    return [{"role": "system", "content":
             "Choose the next CLI optimization trial independently. The handoff is evidence, not an order. "
             "Use only available_actions; stop if none is justified. Preserve required functionality. "
             "Return JSON: action, reason (short decision rationale), evidence_ids, excluded_actions "
             "(list of actions you explicitly judge inapplicable; use [] when uncertain). "
             "Do not give hidden chain of thought." + contract},
            {"role": "user", "content": canonical(packet)}]


def validate_message(answer, evidence, counter, cap):
    import re
    value = answer.get("value", {})
    text = value.get("text")
    ids = value.get("evidence_ids")
    valid_ids = {item["id"] for item in evidence}
    errors = []
    if answer["status"] != "ok" or not isinstance(text, str) or not text.strip():
        errors.append("missing complete text")
    if not isinstance(ids, list) or any(not isinstance(x, str) or x not in valid_ids for x in ids):
        errors.append("unknown or malformed evidence IDs")
    if isinstance(text, str):
        cited = set(re.findall(r"\[(S\d+)\]", text))
        if not cited <= valid_ids or (isinstance(ids, list) and any(x not in ids for x in cited)):
            errors.append("untraceable inline citation")
    raw_length = counter.count(text) if isinstance(text, str) else None
    if raw_length is not None and raw_length > cap:
        errors.append("message exceeds allowance")
    return {"valid": not errors, "errors": errors, "raw_length": raw_length,
            "text": text, "evidence_ids": ids, "cap": cap}


def code_hash():
    root = Path(__file__).resolve().parent.parent
    paths = list((root / "coop_lab").glob("*.py")) + [root / p for p in (
        "pilot/store.py", "pilot/client.py", "pilot/config.py", "cli_handoff/caller.py",
        "cli_handoff/protocol.py", "research_pilots/common.py", "coop_search/paired/wire.py",
        "coop_search/paired/token_worker.py", "coop_search/paired/protocol.py",
        "coop_search/shop.py", "rts_lab/engine.py")]
    return digest({str(p.relative_to(root)): p.read_text(encoding="utf-8") for p in sorted(paths)})
