"""Explicit public units and decision syntax; raw measurements stay immutable."""
import statistics

VERSION = "explicit-units-v1"
UNITS = (
    "time_reduction_pct is percent of baseline time saved, not a speedup multiple or a runtime ratio. "
    "It is 100 * (1 - candidate_wall_ms / baseline_wall_ms), summarized as the median across paired samples. "
    "Example: baseline 1000 ms and candidate 87 ms means 91.3 percent time saved. "
    "The displayed baseline and candidate medians are descriptive; their ratio can differ from the median paired ratio. "
    "A positive number means faster; a negative number means slower. Functional validity is required separately. "
    "Uncertain measurements are not proof of failure."
)


def public_result(raw, action):
    """Expose only observed measurement fields, including their unambiguous units."""
    result = {k: raw.get(k) for k in ("status", "valid", "effective", "uncertain")}
    fraction = raw.get("speedup")
    interval = raw.get("speedup_interval")
    pairs = raw.get("measurements", {}).get("paired_worker", {}).get("pairs", [])
    result.update(
        time_reduction_pct=None if fraction is None else round(100 * fraction, 6),
        time_reduction_interval_pct=None if interval is None else [round(100 * v, 6) for v in interval],
        baseline_median_wall_ms=statistics.median(p["samples"]["baseline"]["wall_ms"] for p in pairs) if pairs else None,
        candidate_median_wall_ms=statistics.median(p["samples"][action]["wall_ms"] for p in pairs) if pairs else None,
        measurement_scope=raw.get("measurement_scope", "synthetic timing; no measured milliseconds"),
    )
    return result


def decision_contract(available, source_ids, feedback):
    return {
        "required_fields": ["action", "reason", "evidence_ids", "excluded_actions"],
        "action_enum": [*available, "stop"],
        "allowed_evidence_ids": sorted(set(source_ids) | {row["id"] for row in feedback}),
        "stop_rule": 'Use the exact string "stop" to stop. null, empty strings and missing action are invalid.',
        "citation_rule": "Use individual exact IDs from allowed_evidence_ids. No ranges, action names, paths or invented IDs. Use [] when relying only on the visible current state.",
        "exclusion_rule": "List only actions judged inapplicable, not merely untested or uncertain. This is a recorded judgment; it does not permanently remove those actions.",
    }


def decision_errors(decision, available, all_actions, allowed_ids):
    errors = []
    action = decision.get("action")
    if not isinstance(action, str) or action not in [*available, "stop"]:
        errors.append("action must be an available action or the exact string stop")
    if not isinstance(decision.get("reason"), str) or not decision["reason"].strip():
        errors.append("reason must be nonempty text")
    excluded = decision.get("excluded_actions")
    if not isinstance(excluded, list) or any(not isinstance(a, str) or a not in all_actions or a == action for a in excluded):
        errors.append("excluded_actions must be a list of other known actions")
    citations = decision.get("evidence_ids")
    if not isinstance(citations, list) or any(not isinstance(c, str) or c not in allowed_ids for c in citations):
        errors.append("evidence_ids must contain only individual allowed IDs")
    return errors
