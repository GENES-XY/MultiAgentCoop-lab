"""Offline two-round scheduling study using a registered evidence selector."""
import argparse
import json
from pathlib import Path

from cli_handoff.caller import Caller, TokenCounter
from coop_lab import plugins, protocol
from coop_lab.runner import save_json
from coop_search import shop
from pilot.config import canonical, digest
from pilot.store import Store, run_lock
from .scenarios import SHOP_RULES, adapter_hash, schedule_trial
from .state import workbench_hash


def run(root, output, strategy_id, seed, count, size):
    with run_lock(output):
        return _run(root, output, strategy_id, seed, count, size)


def _run(root, output, strategy_id, seed, count, size):
    strategy = registered(root, strategy_id)
    return run_frozen(output, strategy, seed, count, size)


def registered(root, strategy_id):
    registry = Path(root) / "strategies"
    path = registry / (strategy_id + ".json")
    if not strategy_id.startswith("user-") or path.resolve().parent != registry.resolve():
        raise ValueError("Expected a registered strategy ID")
    strategy = json.loads(path.read_text(encoding="utf-8"))
    body = {key: strategy[key] for key in ("name", "kind", "source")}
    if strategy["kind"] != "python" or strategy_id != "user-" + digest(body)[:16]:
        raise ValueError("Offline experiment requires a registered Python selector")
    return strategy


def run_frozen(output, strategy, seed, count, size, model_config=None, transport=None,
               live=False, boundary=lambda phase: None, diagnostics=False):
    with TokenCounter((model_config or protocol.default_config())["tokenizer"], live=live) as counter:
        return _evaluate(output, strategy, seed, count, size, model_config, transport,
                         live, counter, boundary, diagnostics)


def _evaluate(output, strategy, seed, count, size, model_config, transport, live, counter, boundary, diagnostics):
    config = {"diagnostics": diagnostics, "strategy": strategy, "seed": seed, "count": count, "size": size,
              "code": workbench_hash(), "shop": adapter_hash("shop"),
              "plugin": digest(Path(plugins.__file__).read_text(encoding="utf-8")),
              "message_records": 1, "message_bytes": 256, "counter": counter.identity,
              "model_config": model_config, "live": live}
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    store = Store(output / "run.sqlite", (model_config or protocol.default_config())["budget"])
    store.recover_pending()
    caller = Caller(model_config, store, live=live, transport=transport) if model_config else None
    store.put_once("meta", "manifest", config)
    rows = []
    for index in range(count):
        boundary("execute")
        key = str(index)
        row = store.get("pairs", key)
        if row is None:
            source_seed = seed + index * 2
            initial = {"id": f"dev-{source_seed}", "jobs": shop.instance(source_seed, size)}
            target = {"id": f"dev-{source_seed+1}", "jobs": shop.instance(source_seed+1, size)}
            own = SHOP_RULES[index % len(SHOP_RULES)]
            first = {rule: schedule_trial({"case": initial, "arm": rule}) for rule in SHOP_RULES}
            evidence = [{"id": f"S{i+1}", "rule": rule, "makespan": first[rule]["makespan"]}
                        for i, rule in enumerate(SHOP_RULES) if rule != own]
            packet = {"evidence": evidence, "own_record": {"rule": own, "makespan": first[own]["makespan"]},
                      "next_workload": target}
            frozen = store.get("decisions", key)
            if frozen is None:
                selected = plugins.run_plugin(strategy["source"], json.loads(canonical(packet)))
                ids = selected["evidence_ids"]
                if len(ids) > 1 and not caller:
                    raise ValueError("Selector may share at most one evidence ID")
                best = min(evidence, key=lambda record: (record["makespan"], record["id"]))
                messages = {"self": [], "best_record": [best],
                            "plugin": [record for record in evidence if record["id"] in ids][:1]}
                decisions = {}
                for arm, message in messages.items():
                    encoded = canonical(message).encode("utf-8")
                    if len(encoded) > config["message_bytes"]:
                        raise ValueError("Message exceeds byte allowance")
                    # The receiver compares peer evidence with its own trial and can reject it.
                    adopted = bool(message and message[0]["makespan"] < first[own]["makespan"])
                    decisions[arm] = {"message": message, "bytes": len(encoded) if message else 0,
                                      "adopted": adopted, "reason": ("同伴记录的完工时间更短" if adopted else
                                      "没有可用的同伴记录" if not message else "同伴记录未优于自身记录"), "rule": message[0]["rule"] if adopted else own}
                if caller:
                    decisions.update(model_pair(caller, counter, key, packet, selected, boundary, diagnostics))
                store.put_once("decisions", key, {"packet": packet, "plugin_output": selected, "arms": decisions})
            else:
                decisions = frozen["arms"]
            row = {"case": index, "round1": first, "round2_case": target,
                   "arms": {arm: {**decision, "result": schedule_trial({"case": target, "arm": decision["rule"]})}
                            for arm, decision in decisions.items()}}
            if diagnostics:
                # Score all alternatives only after all receiver choices are immutable.
                scores = {rule: schedule_trial({"case": target, "arm": rule})["makespan"]
                          for rule in SHOP_RULES}
                row["audit"] = {"scores": scores, "best": min(scores.values()),
                                "initial": initial, "own": own,
                                "selection": store.get("decisions", key)["plugin_output"]}
            store.put_once("pairs", key, row)
        rows.append(json.loads(canonical(row)))
    deltas = [row["arms"]["plugin"]["result"]["makespan"] -
              row["arms"]["best_record"]["result"]["makespan"] for row in rows]
    report = {"manifest": config, "api_cny": sum(c["charge"] for c in store.calls()) if live else 0,
              "mode": "真实模型" if live else "离线模拟", "rows": rows,
              "plugin_minus_best_record": deltas,
              "mean_delta": sum(deltas) / len(deltas)}
    if caller:
        report["model_paired_deltas"] = [
            row["arms"]["model_plugin"]["result"]["makespan"] -
            row["arms"]["model_free"]["result"]["makespan"] for row in rows]
        if diagnostics:
            report["comparisons"] = comparisons(rows)
        report["calls"] = []
        answers = store.records("answers")
        for c in store.calls():
            receipt = {k: c[k] for k in ("request_key", "stage", "status", "charge", "usage_known")}
            receipt["usage"] = json.loads(c["response"]).get("usage") if c["response"] else None
            receipt["arm"] = next((answer["logical"]["arm"] for answer in answers.values()
                                  if answer["request_key"] == c["request_key"]), None)
            report["calls"].append(receipt)
    save_json(output / "report.json", report)
    return report


def comparisons(rows):
    pairs = []
    for treatment, reference in (("model_plugin", "model_free"),
                                 ("model_plugin", "model_silent"),
                                 ("model_free", "model_silent")):
        effects = []
        for row in rows:
            a, b = (row["arms"][k] for k in (treatment, reference))
            valid = all(x["decision_valid"] and x["delivery_valid"] for x in (a, b))
            effects.append({"case": row["case"], "valid": valid, "changed": a["rule"] != b["rule"],
                            "saved": b["result"]["makespan"] - a["result"]["makespan"]})
        pairs.append({"treatment": treatment, "reference": reference, "effects": effects,
                      "mean_saved": sum(e["saved"] for e in effects) / len(rows),
                      "better": sum(e["saved"] > 0 for e in effects),
                      "worse": sum(e["saved"] < 0 for e in effects),
                      "ties": sum(e["saved"] == 0 for e in effects),
                      "invalid": sum(not e["valid"] for e in effects)})
    return pairs


def model_pair(caller, counter, key, packet, selected, boundary, diagnostics):
    """Both arms see all evidence; only the sender's organization preference changes."""
    result = {}
    def receive(arm, delivered, valid, message, answer):
        receiver = [{"role": "system", "content":
                     "Choose independently. You may retain your current rule or switch. "
                     "Return JSON with rule and a short reason. Allowed rules: " + ", ".join(SHOP_RULES)},
                    {"role": "user", "content": canonical({
                        "own_record": packet["own_record"], "next_workload": packet["next_workload"],
                        "message": delivered})}]
        boundary("decide")
        decision = caller.ask({"case": key, "arm": arm, "role": "receive"},
                              "receiver", receiver, "decide", "receive")
        value = decision["value"]
        own = packet["own_record"]["rule"]
        accepted = value.get("rule") in SHOP_RULES and isinstance(value.get("reason"), str) and bool(value["reason"].strip())
        rule = value["rule"] if accepted else own
        return {"message": delivered, "bytes": len(delivered.encode()),
                       "message_units": counter.count(delivered), "rule": rule, "adopted": rule != own,
                       "reason": value["reason"] if accepted else "决策格式无效，保留原规则",
                       "delivery_valid": valid, "decision_valid": accepted,
                       "raw_summary": message, "sender_receipt": answer["request_key"] if answer else None, "receiver_receipt": decision["request_key"]}

    cap = 256
    for arm in ("model_free", "model_plugin"):
        preference = ("Use any organization, including structured comparisons and caveats."
                      if arm == "model_free" else
                      "Consider this strategy preference, without inventing facts: " + canonical(selected))
        sender = [{"role": "system", "content":
                   "Write a high-quality handoff to improve scheduling on the new workload. "
                   "Use only supplied facts. Return JSON with text. Maximum 256 units under "
                   "the configured message counter. " + preference},
                  {"role": "user", "content": canonical(packet)}]
        boundary("summarize")
        answer = caller.ask({"case": key, "arm": arm, "role": "send"},
                            "summarizer", sender, "summarize", "summarize")
        message = answer["value"].get("text")
        valid = isinstance(message, str) and bool(message.strip()) and counter.count(message) <= cap
        delivered = message if valid else ""
        result[arm] = receive(arm, delivered, valid, message, answer)
    if diagnostics:
        result["model_silent"] = receive("model_silent", "", True, None, None)
    return result


def freeze(state, body, model_config=None):
    from .scenarios import integer
    import uuid
    strategy = registered(state.root, body["strategy"])
    settings = {"seed": integer(body, "seed", 76100, 0, 2**31-25),
                "count": integer(body, "cases", 6, 1, 12), "size": 5, "diagnostics": True}
    probe = {"evidence": [{"id": "S2", "rule": "work", "makespan": 31},
                          {"id": "S3", "rule": "ready", "makespan": 29},
                          {"id": "S4", "rule": "long", "makespan": 32}],
             "own_record": {"rule": "short", "makespan": 30},
             "next_workload": {"id": "probe", "jobs": shop.instance(10, 5)}}
    try:
        plugins.run_plugin(strategy["source"], probe)
    except Exception as exc:
        raise ValueError("策略未通过排程输入检查，请使用排程示例。记录字段为 id、rule、makespan。") from exc
    spec = {"scenario": "shop-exchange", "suite": "native", "strategies": strategy,
            "settings": settings, "workbench_hash": workbench_hash(),
            "live": model_config is not None, "config": model_config,
            "estimate": {"episodes": settings["count"] * 6, "logical_calls": settings["count"] * 5, "api_cny": 0}}
    if model_config is not None:
        if not model_config.get("pricing_verified") or not model_config.get("tokenizer", {}).get("path"):
            raise ValueError("真实对照需要核验价格和本地词元计数器")
        spec["estimate"].update(api_cny=None, hard_cap_cny=model_config["budget"]["hard_cny"])
    key = "wb-exchange-" + uuid.uuid4().hex[:16]
    spec["units"] = [{"id": key + "-results"}]
    return state.save_spec(key, spec)


def execute(state, job, boundary, owned, live=False):
    import time
    spec = job["spec"]
    if spec["workbench_hash"] != workbench_hash() or spec["live"] != live:
        raise ValueError("冻结代码或运行模式不匹配")
    directory = state.directory / "jobs" / job["id"]
    config = spec["config"] or protocol.default_config()
    report = run_frozen(directory, spec["strategies"], **spec["settings"],
                        model_config=config, transport=None if live else fixture,
                        live=live, boundary=boundary)
    valid = all(a["delivery_valid"] and a["decision_valid"] for row in report["rows"]
                for arm, a in row["arms"].items() if arm.startswith("model_"))
    owned(execution_status="succeeded", phase="report", coverage="complete",
          quality_status="pass" if valid else "needs_review", lease_until=time.time())


def fixture(payload, context):
    user = json.loads(payload["messages"][1]["content"])
    if "evidence" in user:
        best = min(user["evidence"], key=lambda item: item["makespan"])
        marker = "without inventing facts: "
        instruction = payload["messages"][0]["content"]
        if marker in instruction:
            ids = json.loads(instruction.split(marker, 1)[1])["evidence_ids"]
            best = next((item for item in user["evidence"] if item["id"] in ids), best)
        value = {"text": canonical(best)}
    else:
        own = user["own_record"]
        peer = json.loads(user["message"]) if user["message"] else own
        switch = peer["makespan"] < own["makespan"]
        value = {"rule": peer["rule"] if switch else own["rule"],
                 "reason": "未收到同伴消息，沿用自身规则" if not user["message"] else (
                     "同伴完工时间更短" if switch else "自身结果不差于同伴记录")}
    return {"choices": [{"message": {"content": canonical(value)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": len(canonical(payload).encode()) // 3 + 1,
                      "completion_tokens": len(canonical(value).encode()) // 3 + 1}}


def main():
    parser = argparse.ArgumentParser(description="离线两轮排程协作验证")
    parser.add_argument("--root", default="outputs/coop-lab")
    parser.add_argument("--output", required=True)
    parser.add_argument("--strategy", required=True)
    parser.add_argument("--seed", type=int, default=76100)
    parser.add_argument("--cases", type=int, choices=range(1, 13), default=6)
    parser.add_argument("--size", type=int, choices=range(2, 13), default=5)
    args = parser.parse_args()
    report = run(args.root, args.output, args.strategy, args.seed, args.cases, args.size)
    print("cases:", len(report["rows"]), "paired differences:", report["plugin_minus_best_record"])


if __name__ == "__main__":
    main()
