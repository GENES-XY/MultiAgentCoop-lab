import importlib.metadata
import json
import math
import os
from pathlib import Path

import yaml

from pilot.client import Client, HTTPTransport
from pilot.config import canonical, digest
from pilot.store import Store


def load_config(path, topic):
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if cfg.get("topic") != topic:
        raise ValueError("Configuration belongs to a different topic")
    if not cfg["api"]["base_url"].startswith("https://"):
        raise ValueError("Live endpoint must use HTTPS")
    if not 0 < cfg["budget"]["operating_cny"] <= 40 or cfg["budget"]["hard_cny"] != 50:
        raise ValueError("Normal dispatch is limited to 40 CNY; 10 CNY remains reserved")
    if cfg["api"]["concurrency"] not in range(1, 5):
        raise ValueError("Concurrency must be 1..4")
    for role, model in cfg["models"].items():
        if not model["name"] or any(not math.isfinite(model[x]) or model[x] <= 0 for x in ("input_price", "output_price", "max_tokens")):
            raise ValueError(f"Invalid model or price: {role}")
    if topic == "topic2" and cfg["models"]["judge"]["temperature"] != 0.3:
        raise ValueError("Both disagreement arms require temperature 0.3")
    text = canonical(cfg).lower()
    if any(word in text for word in ('"api_key"', '"authorization"', '"secret"', '"password"')):
        raise ValueError("Credentials must be supplied through the environment")
    return cfg


def versions():
    result = {}
    for package in ("numpy", "scipy", "scikit-learn", "PyYAML", "benchflow"):
        try:
            result[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            pass
    return result


def source_hash():
    root = Path(__file__).parent
    files = list(root.glob("*.py")) + [root.parent / "pilot" / f for f in ("client.py", "store.py", "config.py")]
    return digest({str(p.relative_to(root.parent)): p.read_text(encoding="utf-8") for p in sorted(files)})


def open_run(cfg, directory, mode, resume, replicate, assets=None):
    directory = Path(directory)
    exists = (directory / "run.sqlite").exists()
    if exists and not resume:
        raise ValueError("Run exists: use --resume or a new directory")
    store = Store(directory / "run.sqlite", cfg["budget"])
    identity = {"topic": cfg["topic"], "config": cfg, "source_hash": source_hash(),
                "mode": mode, "versions": versions(), "assets": assets or {}}
    store.put_once("meta", "identity", identity)
    store.put_once("replicates", replicate, {"replicate_id": replicate})
    store.recover_pending()
    (directory / "config.frozen.json").write_text(canonical(cfg), encoding="utf-8")
    return store


class MockTransport:
    """Synthetic predictions/actions; never evidence of model performance."""
    def __init__(self):
        self.count = 0

    def __call__(self, payload, context):
        self.count += 1
        operation = context.get("operation")
        if operation == "propose":
            content = {"candidate_ids": list(context["candidate_ids"]), "reason": "Synthetic ordering fixture"}
        elif operation == "score":
            n = int(digest([payload, context])[:8], 16)
            content = {"predicted_gain": (n % 180 - 60) / 1000, "reason": "Synthetic score fixture"}
        else:
            content = {"done": True}
        text = canonical(content)
        return {"id": f"mock-{self.count}", "model": payload["model"],
                "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": len(canonical(payload).encode()) // 3 + 1,
                          "completion_tokens": len(text.encode()) // 3 + 1}}


class TrackedClient(Client):
    def complete(self, role, messages, logical_key, stage, context=None):
        model = self.config["models"][role]
        payload = {"model": model["name"], "messages": messages,
                   "temperature": model["temperature"], "max_tokens": model["max_tokens"]}
        for option in ("enable_thinking", "thinking", "reasoning_effort"):
            if option in model:
                payload[option] = model[option]
        if role in {"judge", "proposer"}:
            payload["response_format"] = {"type": "json_object"}
        request_key = digest({"logical_key": logical_key, "payload": payload})
        self.store.put_once("api_links", digest(logical_key), {"logical_key": logical_key, "request_key": request_key, "stage": stage})
        return super().complete(role, messages, logical_key, stage, context)


def make_client(cfg, store, live):
    return TrackedClient(cfg, store, HTTPTransport(cfg["api"]) if live else MockTransport())


def redact(text, cfg):
    key = os.environ.get(cfg["api"]["key_env"], "")
    return str(text).replace(key, "[REDACTED]") if key else str(text)


def costs(store):
    calls = store.calls()
    live = store.get("meta", "identity")["mode"] == "live"
    tokens = 0
    for call in calls:
        response = json.loads(call["response"]) if call["response"] else None
        usage = response.get("usage") if isinstance(response, dict) else None
        if isinstance(usage, dict):
            tokens += sum(usage[k] for k in ("prompt_tokens", "completion_tokens") if type(usage.get(k)) is int and usage[k] >= 0)
    return {"requests": len(calls), "accounted_cny": sum(c["charge"] for c in calls),
            "real_api_cny": sum(c["charge"] for c in calls) if live else 0,
            "unknown_usage_requests": sum(not c["usage_known"] for c in calls),
            "tokens": tokens,
            "billing": "conservative estimate, reconcile with provider bill" if live else "simulated ledger; no API called"}


def linked_cost(store, predicate):
    keys = {v["request_key"] for v in store.records("api_links").values() if predicate(v["logical_key"])}
    calls = [c for c in store.calls() if c["request_key"] in keys]
    return {"requests_including_retries": len(calls), "accounted_cny": sum(c["charge"] for c in calls)}


def export_store(store, directory):
    import contextlib
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(store.connect()) as db:
        rows = [dict(r) for r in db.execute("SELECT * FROM records ORDER BY kind,key")]
    (directory / "records.jsonl").write_text("".join(canonical(r) + "\n" for r in rows), encoding="utf-8")
    (directory / "calls.jsonl").write_text("".join(canonical(c) + "\n" for c in store.calls()), encoding="utf-8")


def write_report(store, directory, summary):
    summary.update({"cost": costs(store), "training": "本轮未验证", "independent_teammate_rerun": "待组员验收",
                    "identity": store.get("meta", "identity"), "status": store.get("meta", "status")})
    directory = Path(directory)
    (directory / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [f"# {summary['identity']['topic']} pilot", "",
             f"运行模式：{summary['identity']['mode']}。模型训练：本轮未验证。", "",
             "工程链、研究现象与方法优势分别判断；模拟结果不能作为真实模型实验。", "",
             f"工程链：{summary.get('engineering', 'incomplete')}", "",
             f"研究现象：{summary.get('phenomenon', 'not measured')}", "",
             f"方法增量：{summary.get('method', 'not measured')}", "",
             "完整指标、失败与证据引用见 summary.json；原始响应和决策见 run.sqlite / export。", "",
             "```json", json.dumps({k: v for k, v in summary.items() if k != "identity"}, ensure_ascii=False, indent=2), "```", ""]
    (directory / "report.md").write_text("\n".join(lines), encoding="utf-8")
    export_store(store, directory / "export")
    return summary
