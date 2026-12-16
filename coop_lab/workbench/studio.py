"""Public single-case debugger, version receipts and budgeted test selection."""
import json
import time
import uuid
from difflib import unified_diff
from itertools import islice
from pathlib import Path
from statistics import mean

from coop_lab import plugins, protocol
from coop_lab.runner import save_json, strategy_specs
from pilot.config import digest
from . import challenges, study
from .study_stats import grouped, inference

EXAMPLES = {
    "shop": '''def organize(packet):
    best = None
    ids = []
    for item in packet["evidence"]:
        result = item.get("result") or item
        time = result.get("makespan")
        if time != None and (best == None or time < best):
            best = time
            ids = [item["id"]]
    return {"instruction":"说明最快排法和工期", "evidence_ids":ids}
''',
    "rts": '''def organize(packet):
    ids = []
    for item in packet["evidence"]:
        result = item.get("result") or item
        if result.get("won") and not result.get("timeout"):
            ids.append(item["id"])
    return {"instruction":"说明获胜打法与开局条件", "evidence_ids":ids}
''',
    "cli": '''def organize(packet):
    ids = []
    for item in packet["evidence"]:
        result = item.get("result") or {}
        if item.get("condition") == packet["target"].get("state"):
            if result.get("effective"):
                ids.append(item["id"])
    return {"instruction":"优先分享条件匹配的有效优化", "evidence_ids":ids}
''',
}


class _PreviewCaller:
    """Use the same deterministic fixture as study jobs, with no client or API key."""

    @staticmethod
    def ask(logical, role, messages, *args):
        result = study.fixture({"messages": messages}, {})
        return dict(value=json.loads(result["choices"][0]["message"]["content"]), request_key="preview")


class _EmptyStore:
    def get(self, *args):
        return None

    def put_once(self, *args):
        pass


def _sample(domain, n):
    if domain not in study.TASKS or type(n) is not int or not 0 <= n < (8 if domain == "rts" else 6):
        raise ValueError("请选择可用的调试场景和样例。")
    source = {}
    if domain == "rts":
        archive = json.loads(Path(__file__).with_name("rts_sample.json").read_bytes())
        source = dict(sample=archive["job"], hash=digest(archive))
    spec = dict(domain=domain, config=protocol.default_config(), source=source,
                roots=6, live=False, cap=study.rts_batch.CAP)
    case = next(islice(study.cases(None, spec, _EmptyStore()), n, None))
    return case, spec


def _strategy(body):
    source, kind = body["source"], body["kind"]
    if kind not in ("python", "prompt") or not isinstance(source, str) or not source.strip():
        raise ValueError("请输入有效的策略。")
    if len(source.encode("utf-8")) > 16000:
        raise ValueError("策略超过 16,000 字节。")
    return dict(source=source, kind=kind)


def _probe(case, spec, strategy):
    rows = []
    for mask in ("full", "no_result", "no_condition"):
        packet = study.sender_packet(case, spec, 1, mask)
        try:
            result = plugins.run_plugin(strategy["source"], packet) if strategy["kind"] == "python" else None
            rows.append(dict(mask=mask, passed=True, output=result))
        except ValueError as exc:
            rows.append(dict(mask=mask, passed=False, error=str(exc)))
    return rows


def check_for_study(state, body):
    # Standard trials can be checked against an actual public packet before freezing.
    key = body.get("strategy", "boundary")
    if key == "boundary" or (body["domain"] == "cli" and (body.get("distributed") or body.get("exclusive"))):
        return
    if body["domain"] not in study.TASKS:
        raise ValueError("请选择场景。")
    sender = strategy_specs([key], state.root / "strategies")[key]
    if sender["kind"] == "python":
        rows = _probe(*_sample(body["domain"], 0), sender)
        if any(not r["passed"] for r in rows):
            raise ValueError("策略未通过这个场景的输入检查。请返回策略编辑，查看完整证据和隐藏字段下的调试结果。")


def preview(body):
    domain, strategy = body["domain"], _strategy(body)
    if domain == "selector":
        from . import selector
        if strategy["kind"] != "python":
            raise ValueError("选点策略需要受限 Python。")
        return dict(domain=domain, passed=True, result=selector.preview(
            strategy["source"], body.get("key", "6.13"), body.get("slot")))
    case, spec = _sample(domain, body.get("sample", 0))
    spec["sender"] = strategy
    mask = body.get("mask", "full")
    if mask not in ("full", "no_result", "no_condition"):
        raise ValueError("请选择有效的证据条件。")
    rows = _probe(case, spec, strategy)
    result = dict(domain=domain, case=case["id"], mask=mask, checks=rows,
                  passed=all(r["passed"] for r in rows), cap=spec["cap"],
                  packet=study.sender_packet(case, spec, 1, mask))
    if not next(r["passed"] for r in rows if r["mask"] == mask):
        return result
    with study.TokenCounter(spec["config"]["tokenizer"], live=False) as counter:
        runs = {arm: study.trial(case, spec, 1, arm, mask, _PreviewCaller(), counter, lambda phase: None)
                for arm in ("free", "plugin")}
    if runs["free"]["facts_hash"] != runs["plugin"]["facts_hash"]:
        raise ValueError("调试证据未对齐。")
    scores = study.audit(case, spec)
    for entry in runs.values():
        entry["score"] = scores[entry["action"]]["score"]
    result["runs"] = runs
    return result


def save_version(state, body):
    name = body["name"].strip() if isinstance(body["name"], str) else ""
    if not 1 <= len(name) <= 80 or not isinstance(body.get("note", ""), str) or len(body.get("note", "")) > 500:
        raise ValueError("名称限 1 至 80 个字符，修改说明限 500 个字符。")
    item = dict(_strategy(body), name=name)
    domain = body["domain"]
    if body.get("challenge"):
        challenges.validate(body["challenge"], domain)
    parent, hypothesis = body.get("parent"), body.get("hypothesis")
    if parent and not any(v["id"] == parent and v["domain"] == domain for v in state.assets("version")):
        raise ValueError("父版本与当前场景不匹配。")
    if hypothesis and not any(h["id"] == hypothesis for h in state.assets("hypothesis")):
        raise ValueError("研究假设不存在。")
    check = preview(body)
    if not check["passed"]:
        raise ValueError("当前场景仍有未通过的检查，请修正后再保存。")
    if domain == "selector":
        strategy = dict(item, sha256=digest(item), id="test-" + digest(item)[:16])
    else:
        strategy = plugins.register(state.root / "strategies", item)
    receipt = {k: check[k] for k in ("case", "mask", "checks", "passed") if k in check}
    if domain == "selector":
        receipt.update(key=body.get("key", "6.13"), slot=body.get("slot"))
    else:
        receipt["sample"] = body.get("sample", 0)
    receipt["hash"] = digest(check)
    if body.get("challenge"):
        receipt["challenge"] = body["challenge"]
    return state.asset("version", dict(domain=domain, strategy=strategy, parent=parent, hypothesis=hypothesis,
                                       note=body.get("note", ""), receipt=receipt))


def version(state, key):
    for v in state.assets("version"):
        if v["id"] == key:
            return v
    raise ValueError("找不到这个策略版本。")


def freeze_selector(state, body):
    from . import selector
    v = version(state, body["version"])
    if v["domain"] != "selector":
        raise ValueError("需要代码核验策略版本。")
    spec = dict(scenario="selector", suite="native", domain="selector", live=False,
                code=selector.fingerprint(), sender=v["strategy"], version=v["id"], units=[],
                revision={k:v[k] for k in ("parent","hypothesis","note","receipt")},
                estimate=dict(episodes=21128, api_cny=0))
    return state.save_spec("wb-check-" + uuid.uuid4().hex[:16], spec)


def execute_selector(state, job, boundary, owned):
    from . import selector
    spec = job["spec"]
    if selector.fingerprint() != spec["code"]:
        raise ValueError("选点逻辑或封存数据已改变，请新建实验。")
    start = time.monotonic()
    result = selector.evaluate(spec["sender"]["source"], boundary=boundary)
    boundary("audit")
    result.update(manifest=spec, strategy=spec["sender"]["name"], elapsed_seconds=time.monotonic()-start)
    save_json(state.directory / "jobs" / job["id"] / "report.json", result)
    owned(execution_status="succeeded", phase="report", coverage="complete", quality_status="pass", lease_until=time.time())
    state.event(job["id"], "complete", {"tasks": result["n"], "api_cny": 0})


def replay_selection(state, body):
    from . import selector
    job = state.job(body["job"])
    spec = job["spec"]
    if spec.get("scenario") != "selector" or job["execution_status"] != "succeeded" or spec["code"] != selector.fingerprint():
        raise ValueError("无法按照这个报告的已冻结版本重放。")
    return selector.preview(spec["sender"]["source"], body["key"], body.get("slot"))


def compare(state, left, right):
    """Compare two completed jobs, with the sender as the only variable."""
    if left == right:
        raise ValueError("请选择两次不同的实验。")
    jobs = [state.job(key) for key in (left, right)]
    a, b = (j["spec"] for j in jobs)
    scenario = a.get("scenario")
    if scenario not in ("study", "selector") or any(
        j["execution_status"] != "succeeded" or j["spec"].get("scenario") != scenario
        or j["spec"]["domain"] != a["domain"] for j in jobs
    ):
        raise ValueError("请选择同一场景下两份已完成的对照报告。")
    old, new = (json.loads((state.directory / "jobs" / j["id"] / "report.json").read_bytes()) for j in jobs)
    x, y = old.get("manifest", {}), new.get("manifest", {})
    if not x or not y or a["code"] != b["code"]:
        raise ValueError("缺少实验清单或执行版本不同，请用当前平台重跑两个版本。")
    rows = []
    if scenario == "selector":
        from .selector import paired_interval
        if not old.get("data_hash") or old["data_hash"] != new.get("data_hash"):
            raise ValueError("代码核验数据不同，请在同一批题上重跑。")
        for p, q in zip(old["cases"], new["cases"], strict=True):
            if p["key"] != q["key"] or p["splits"] != q["splits"]:
                raise ValueError("题号或核验划分不同。")
            rows.append(dict(root=p["key"], case=p["key"], rep=1,
                             delta=100 * (q["rates"]["custom"] - p["rates"]["custom"])))
        costs = [r["methods"]["custom"]["seconds"] for r in (old, new)]
        unit, cost_unit = "通过率百分点", "秒 / 划分（历史均值）"
        ci = paired_interval([row["delta"]/100 for row in rows])
    else:
        for field, name in (("design_hash", "实验设置"), ("evidence_hash", "可见证据"), ("scores_hash", "动作验收结果")):
            if not x.get(field) or x[field] != y.get(field):
                raise ValueError(name + "不一致，无法隔离策略的影响。请用相同任务与评测条件重跑。")
        for p, q in zip(old["rows"], new["rows"], strict=True):
            if (p["root"], p["case"], p["rep"]) != (q["root"], q["case"], q["rep"]):
                raise ValueError("案例或重复编号不一致。")
            before, after = (r["arms"]["full/plugin"] for r in (p, q))
            rows.append(dict(root=p["root"], case=p["case"], rep=p["rep"], before=before["action"],
                             after=after["action"], delta=after["score"] - before["score"]))
        costs = [sum(p["arms"]["full/plugin"]["message_units"] for p in r["rows"]) for r in (old, new)]
        unit, cost_unit = old["unit"], "交付词元总数" if a["live"] else "交付字节总数"
    roots = grouped(rows)
    if scenario == "study":
        ci, _ = inference(list(roots.values()))
    senders = [s["sender"] for s in (a, b)]
    diff = unified_diff(*(s["source"].splitlines() for s in senders), fromfile="原版本", tofile="新版本", lineterm="")
    return dict(left=senders[0]["name"], right=senders[1]["name"], unit=unit, delta=mean(roots.values()),
                ci=ci, roots=len(roots), wins=sum(p["delta"] > 0 for p in rows),
                losses=sum(p["delta"] < 0 for p in rows), count=len(rows), rows=rows,
                diff="\n".join(diff), costs=costs, cost_unit=cost_unit)
