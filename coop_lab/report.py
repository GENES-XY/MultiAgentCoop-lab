"""Reports preserve complete denominators and distinguish fixtures from evidence."""
import csv
import io
import json
from pathlib import Path
import random
import statistics
import zipfile

from pilot.config import digest
from pilot.store import Store
from research_pilots.common import export_store
from .runner import save_json
from .protocol import code_hash


def mean(values):
    return statistics.mean(values) if values else None


def clustered_interval(pairs):
    if len(pairs) < 2:
        return None
    rng = random.Random(42)
    values = [mean(rows) for rows in pairs.values()]
    draws = sorted(mean(rng.choices(values, k=len(values))) for _ in range(2000))
    return [draws[49], draws[1949]]


def build_report(directory):
    path = Path(directory)
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    store = Store(path / "run.sqlite", manifest["config"]["budget"])
    traces, messages, audits = store.records("trajectories"), store.records("messages"), store.records("audit")
    v2 = manifest["config"]["lab"].get("benchmark") == "cli-transfer-v2"
    cases = {c["id"]: c for c in manifest["cases"]}
    rows = []
    for key, trace in traces.items():
        results = [step["result"] for step in trace["steps"] if step.get("result")]
        audit = audits.get(trace["case_id"], {})
        any_good = (True if any(x.get("effective") is True for x in audit.values()) else
                    False if audit and all(x.get("effective") is False for x in audit.values()) else None)
        success = any(x.get("effective") is True for x in results)
        uncertain = any(x.get("effective") is None and x.get("valid") is True for x in results)
        packet = store.get("packets", trace["case_id"])
        condition_keys = {"skip_metadata": "needs_metadata", "skip_plugin": "needs_plugin", "reuse_config": "cached_revision"}
        if v2:
            from .benchmark_v2 import CONDITIONS
            condition_keys = CONDITIONS
        else:
            condition_keys = {a: (k,) for a, k in condition_keys.items()}
        repeated_failures = 0
        for step in trace["steps"]:
            action = step["decision"].get("action")
            result = step.get("result")
            if isinstance(action, str) and action in condition_keys and result and result.get("effective") is False:
                fields = condition_keys[action]
                repeated_failures += int(any(e["action"] == action and e["result"].get("valid") is False and
                                            all(e["state"][field] == packet["current_state"][field] for field in fields)
                                            for e in packet["evidence"]))
        explicitly_excluded = {a for step in trace["steps"]
                               if isinstance(step["decision"].get("excluded_actions", []), list)
                               for a in step["decision"].get("excluded_actions", [])
                               if isinstance(a, str)}
        false_exclusions = [a for a in explicitly_excluded if audit.get(a, {}).get("effective") is True]
        row = {"case_id": trace["case_id"], "root": trace["root"], "arm": trace["arm"],
               "status": trace["status"], "success": success, "uncertain": uncertain,
               "best_valid_speedup": max([0] + [r["speedup"] for r in results if r.get("valid")]),
               "trials": len(results), "unproductive_trials": sum(r.get("effective") is False for r in results),
               "functional_failures": sum(r.get("valid") is False for r in results),
               "repeated_known_failure_trials": repeated_failures,
               "explicit_exclusions": len(explicitly_excluded), "false_exclusions": len(false_exclusions),
               "uncertain_exclusions": sum(a in audit and audit[a].get("effective") is None for a in explicitly_excluded),
               "missed_opportunity": any_good and not success,
               "audited_opportunity": any_good,
               "message_length": messages[key]["delivered_length"],
               "trajectory_key": key, "trajectory_hash": digest(trace)}
        row.update(scenario=cases[trace["case_id"]]["private"]["change"],
                   correct_stop=any_good is False and not results and trace["status"] == "complete",
                   opportunity_action_count=sum(x.get("effective") is True for x in audit.values()))
        rows.append(row)
    calls, dispatch = store.calls(), store.records("dispatch")
    costs = {arm: {"calls": 0, "accounted_cny": 0.0, "reported_tokens": 0, "unknown_usage": 0}
             for arm in manifest["strategies"]}
    for call in calls:
        arm = dispatch.get(call["request_key"], {}).get("logical", {}).get("arm")
        if arm not in costs:
            continue
        cell = costs[arm]
        cell["calls"] += 1
        cell["accounted_cny"] += call["charge"]
        cell["unknown_usage"] += int(not call["usage_known"])
        response = json.loads(call["response"]) if call["response"] else {}
        usage = response.get("usage") or {}
        cell["reported_tokens"] += sum(usage[k] for k in ("prompt_tokens", "completion_tokens")
                                      if type(usage.get(k)) is int and usage[k] >= 0)
    metrics = []
    for arm, spec in manifest["strategies"].items():
        group = [r for r in rows if r["arm"] == arm]
        opportunities = [r for r in group if r["audited_opportunity"] is True]
        metrics.append({"arm": arm, "name": spec["name"], "cases": len(group),
                        "success_rate": mean([r["success"] for r in group]),
                        "mean_valid_speedup": mean([r["best_valid_speedup"] for r in group]),
                        "mean_unproductive_trials": mean([r["unproductive_trials"] for r in group]),
                        "mean_repeated_known_failures": mean([r["repeated_known_failure_trials"] for r in group]),
                        "false_exclusion_count": sum(r["false_exclusions"] for r in group),
                        "explicit_exclusion_count": sum(r["explicit_exclusions"] for r in group),
                        "uncertain_exclusion_count": sum(r["uncertain_exclusions"] for r in group),
                        "plugin_cpu_seconds": sum(p["cpu_seconds"] for k, p in store.records("plugin").items()
                                                  if k.endswith("/" + arm)),
                        "missed_opportunity_rate": mean([r["missed_opportunity"] for r in opportunities]),
                        "opportunity_denominator": len(opportunities),
                        "opportunity_success_rate": mean([r["success"] for r in opportunities]),
                        "correct_stop_count": sum(r["correct_stop"] for r in group),
                        "invalid_messages": sum(not m["valid"] for k, m in messages.items() if k.endswith("/" + arm)),
                        "incomplete_or_invalid": sum(r["status"] != "complete" for r in group),
                        "uncertain_cases": sum(r["uncertain"] for r in group), **costs[arm]})
    comparisons = []
    for arm in manifest["strategies"]:
        if arm == "free":
            continue
        matched = []
        clusters = {}
        for row in rows:
            other = next((r for r in rows if r["case_id"] == row["case_id"] and r["arm"] == "free"), None)
            if row["arm"] == arm and other:
                delta = int(row["success"]) - int(other["success"])
                clusters.setdefault(row["root"], []).append(delta)
                matched.append({"case_id": row["case_id"], "success_delta": delta,
                                "trial_delta": row["trials"] - other["trials"],
                                "unproductive_delta": row["unproductive_trials"] - other["unproductive_trials"],
                                "false_exclusion_delta": row["false_exclusions"] - other["false_exclusions"],
                                "row_keys": [row["trajectory_key"], other["trajectory_key"]]})
        comparisons.append({"arm": arm, "reference": "free", "pairs": matched,
                            "independent_roots": len(clusters),
                            "success_delta": mean([p["success_delta"] for p in matched]),
                            "cluster_bootstrap_95": clustered_interval(clusters)})
        for metric in ("trial_delta", "unproductive_delta", "false_exclusion_delta"):
            grouped = {}
            for pair in matched:
                grouped.setdefault(cases[pair["case_id"]]["root"], []).append(pair[metric])
            comparisons[-1][metric] = mean([p[metric] for p in matched])
            comparisons[-1][metric + "_cluster_95"] = clustered_interval(grouped)
    all_executions = list(store.records("source_execution").values()) + list(store.records("selected_execution").values())
    cpu_seconds = sum(m.get("wall_seconds", 0) for e in all_executions for m in e.get("measurements", {}).values())
    source_fail = sum(e.get("status") == "infrastructure_failure" for e in all_executions)
    report = {
        "schema": "coop-lab-report-1", "run_id": path.name, "manifest_hash": digest(manifest),
        "report_code_hash": code_hash(), "reanalysis_with_changed_code": code_hash() != manifest["code_hash"],
        "mode": manifest["mode"], "native": manifest["native"], "status": store.get("meta", "status"),
        "evidence_label": "真实模型 / 受控 CPU 任务" if manifest["mode"] == "live" else
                          ("真实 CPU 执行 + 脚本决策；仅工程验证" if manifest["native"] else "模拟计时 + 脚本决策；仅工程验证"),
        "research_conclusion": "未验证；需正式模型、多独立任务与冻结留出实验",
        "fairness": {"same_source_evidence": True, "same_receiver_state": True,
                     "summary_passes": 2, "message_cap": manifest["config"]["protocol"]["message_tokens"],
                     "length_unit": manifest["tokenizer"]["method"], "matched_actual_total_cost": False,
                     "equal_trajectory_cny_allowance": manifest["config"]["lab"].get("trajectory_cny"),
                     "note": "相同信息权限、消息上限和调用机会；实际总成本分别统计，不称精确等成本。"},
        "metrics": metrics, "paired_comparisons": comparisons, "rows": rows,
        "cpu_execution_seconds": cpu_seconds, "execution_infrastructure_failures": source_fail,
        "calls": len(calls), "accounted_cny": sum(c["charge"] for c in calls),
        "real_api_cny": sum(c["charge"] for c in calls) if manifest["mode"] == "live" else 0.0,
        "unknown_usage_requests": sum(not c["usage_known"] for c in calls),
        "freezes": store.records("freeze"),
        "limitations": ["任务是可控 CLI 组件开销，不是实际开源仓库启动优化。",
                        "固定规则可能已足够；若语言策略不优于规则，不主张机制有额外价值。",
                        "同根任务按簇统计；小样本区间仅作探索，不能证明跨产品泛化。",
                        "仅比较交接消息组织，不是多轮团队进化，也未做模型训练。",
                        "CPU 计时受机器噪声影响；不确定记录保留，不能当作明确失败。"]}
    if v2:
        report["fairness"]["note"] = "两组分配相同的整条交接费用上限（含两次摘要、接收决策、重试及未知用量）、消息上限和验证次数；实际开销另报，不强行花完预算。"
        report["limitations"].append("主要速度指标为同进程配对的组件工作耗时，不含解释器启动；完整子进程耗时另留存，不能据此声称真实 CLI 整体加速。")
        report["limitations"].append("根任务来自同一人工任务模板；按根聚类也不代表独立真实仓库，结论限于此受控任务族。")
        report["cost_basis"] = "归一化高峰价格上界：输入全部按未命中计费；不含缓存/闲时折扣，不等同供应商账单。"
    save_json(path / "summary.json", report)
    export_store(store, path / "export")
    buffer = io.StringIO(newline="")
    if rows:
        writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (path / "paired.csv").write_text(buffer.getvalue(), encoding="utf-8-sig")
    lines = ["# 协作实验报告", "", report["evidence_label"], "", report["research_conclusion"], "",
             report["fairness"]["note"], "", "| 策略 | 案例数 | 成功率 | 平均无效试验 | 调用数 | 账本费用（元） |", "|---|---:|---:|---:|---:|---:|"]
    for row in metrics:
        success = f"{row['success_rate']:.1%}" if row["success_rate"] is not None else "未完成"
        waste = f"{row['mean_unproductive_trials']:.2f}" if row["mean_unproductive_trials"] is not None else "—"
        lines.append(f"| {row['name']} | {row['cases']} | {success} | {waste} | {row['calls']} | {row['accounted_cny']:.4f} |")
    lines += ["", f"真实 API 调用的账本估算：{report['real_api_cny']:.4f} 元。离线账本费用是测试计费。",
              report.get("cost_basis", "按配置价格与返回用量计算；未知用量保留预留值。"), "",
              "每行可追溯至 paired.csv 的 trajectory_key，再在 export/records.jsonl 查到输入、消息、动作和执行回执。",
              "原始请求/响应与未知用量在 export/calls.jsonl。中断费用仍保留。", ""]
    lines += ["- " + item for item in report["limitations"]]
    (path / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def export_zip(directory):
    path = Path(directory)
    build_report(path)
    target = path / "results.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in ("manifest.json", "summary.json", "paired.csv", "report.md", "export/records.jsonl", "export/calls.jsonl"):
            archive.write(path / name, name)
    return target
