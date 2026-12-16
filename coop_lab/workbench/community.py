"""Portable challenges. Only locally completed jobs can attest to a local run."""
import json
import re
import time
import unicodedata
from functools import lru_cache
from statistics import fmean

from coop_lab import plugins
from pilot.config import canonical, digest
from . import challenges, selector, studio, study
from .catalog import redact


FORMAT = "coop-lab-contribution-1"
TASKS = {c["id"]: c for c in challenges.CHALLENGES}
COUNTS = {"selector": 311, "shop": 6, "rts": 8, "cli": 18}
ARMS = {"silent"} | {m + "/" + a for m in ("full", "no_result", "no_condition") for a in ("free", "plugin")}


def require(condition, message="贡献包格式不符合要求。"):
    if not condition:
        raise ValueError(message)


def text(value, limit):
    require(isinstance(value, str) and value.strip() and len(value) <= limit and "\x00" not in value,
            f"请填写有效内容，最多 {limit} 个字符。")
    return value.strip()


def author(value):
    name = unicodedata.normalize("NFKC", text(value, 32)).strip()
    require(re.fullmatch(r"[\w.@ -]{1,32}", name), "署名限 32 字，支持中英文、数字、空格和 . @ _ -")
    return name


def eligible(job, *, archived=False):
    spec = job["spec"]
    cid = spec.get("revision", {}).get("receipt", {}).get("challenge")
    task = TASKS.get(cid)
    if (not task or spec.get("domain") != task["domain"] or spec.get("live") is not False
            or job["execution_status"] != "succeeded" or job["coverage"] != "complete"):
        return False
    if spec["domain"] == "selector":
        return spec["scenario"] == "selector" and (archived or spec["code"] == selector.fingerprint())
    src = spec["source"]
    return (spec["scenario"] == "study" and spec["repeats"] == 1 and spec["roots"] == task["roots"]
            and spec["cap"] == 256 and (archived or spec["code"] == study.code())
            and (set(src) == {"sample", "hash"} if spec["domain"] == "rts" else not src))


def report_for(state, job, *, archived=False):
    require(eligible(job, archived=archived), "请先用当前版本完成挑战的标准离线对照。")
    path = state.directory / "jobs" / job["id"] / "report.json"
    report = json.loads(path.read_bytes())
    manifest = report["manifest"]
    if job["spec"]["scenario"] == "selector":
        require(digest(manifest) == job["spec_hash"] and report["scoring"] == "same_sandbox"
                and report["splits"] == 21128 and len(report["cases"]) == 311, "代码核验清单不匹配。")
    else:
        require(manifest["spec_hash"] == job["spec_hash"] and len(report["rows"]) == COUNTS[report["domain"]]
                and all(set(r["arms"]) == ARMS for r in report["rows"]), "七组对照不完整。")
    return report


def summary(state, job, *, archived=False):
    """Portable scores are decimal strings. Exclude job ids, timings of the host and request keys."""
    r = report_for(state, job, archived=archived)
    spec = job["spec"]
    if spec["scenario"] == "selector":
        design = [spec["code"], r["data_hash"], r["scoring"]]
        decisions = r["cases"]
        score, base = (100 * r["methods"][k]["rate"] for k in ("custom", "diverse"))
        cost = r["methods"]["custom"]["seconds"]
    else:
        design = [r["manifest"][k] for k in ("design_hash", "evidence_hash", "scores_hash")]
        decisions = [[row["case"], row["root"], name, a["action"], a["message"], a["score"],
                      a["message_units"], a["valid"], a["delivery"], a["timeout"]]
                     for row in r["rows"] for name, a in sorted(row["arms"].items())]
        def average(key):
            return fmean(row["arms"]["full/" + key]["score"] for row in r["rows"])
        score, base = average("plugin"), average("free")
        if spec["domain"] == "shop":
            score, base = -score, -base
        cost = fmean(row["arms"]["full/plugin"]["message_units"] for row in r["rows"])
    return dict(design=digest(design), decisions=digest(decisions), quality=job["quality_status"],
                score=f"{score:.6f}", base=f"{base:.6f}", cost=f"{cost:.6f}")


def verdict(expected, actual):
    if expected["design"] != actual["design"]:
        return "incompatible"
    if expected != actual:
        return "different"
    return "matched" if expected["quality"] == "pass" else "needs_review"


def entry(kind, who, cid, **fields):
    data = dict(kind=kind, author=author(who), challenge=cid, **fields)
    require(redact(data) == data, "请先移除疑似密钥，再分享。")
    return dict(id=digest(data), **data)


def store(state, items, job=None):
    # Local proof links never cross the import boundary. Import the entire graph atomically.
    with state.db() as db:
        db.execute("BEGIN IMMEDIATE")
        for item in items:
            key = "community-" + item["id"]
            body = canonical(dict(item=item, job=job))
            db.execute("INSERT OR IGNORE INTO assets VALUES (?,?,?,?)", (key, "community", body, time.time()))
            if job:
                db.execute("UPDATE assets SET body=? WHERE id=? AND json_extract(body,'$.job') IS NULL", (body, key))
        db.commit()


def lookup(state, ref):
    with state.db() as db:
        row = db.execute("SELECT body FROM assets WHERE kind='community' AND id=?", ("community-" + ref,)).fetchone()
    require(row, "没有找到这项贡献。")
    return json.loads(row[0])


def submit(state, body):
    job = state.job(body["job"])
    require(not any(r["job"] == job["id"] for r in reviews(state)), "复验任务只生成回执。请从自己的版本提交策略。")
    result = summary(state, job)
    spec = job["spec"]
    cid = spec["revision"]["receipt"]["challenge"]
    item = entry("strategy", body["author"], cid, note=text(body["note"], 500), result=result,
                 strategy={k: spec["sender"][k] for k in ("kind", "name", "source")})
    store(state, [item], job["id"])
    return item


def prepare(state, body):
    """Freeze new, standard runs only. Never execute or trust a spec from a file."""
    if "ref" in body:
        item = lookup(state, body["ref"])["item"]
        require(item["kind"] == "strategy")
        who = author(body["author"])
        require(who.casefold() != item["author"].casefold(), "独立复验请由另一位参与者署名。本人可在工作台复跑。")
        cid = item["challenge"]
        task = TASKS[cid]
        example = task["examples"][0]
        probe = example if task["domain"] == "selector" else dict(sample=example)
        version = studio.save_version(state, dict(item["strategy"], challenge=cid, domain=task["domain"], **probe))
    else:
        version = studio.version(state, body["version"])
        cid = version["receipt"].get("challenge")
        require(cid in TASKS, "请先从挑战大厅保存关联版本。")
    domain = version["domain"]
    if domain == "selector":
        job = studio.freeze_selector(state, dict(version=version["id"]))
    else:
        options = dict(domain=domain, receiver="fixture", sample=domain == "rts", repeats=1,
                       roots=TASKS[cid]["roots"], version=version["id"], strategy=version["strategy"]["id"])
        studio.check_for_study(state, options)
        job = study.freeze(state, options)
    if "ref" in body:
        state.event(job["id"], "community-review", dict(ref=item["id"], author=who))
    return job


def reviews(state):
    with state.db() as db:
        return [dict(job=r["job"], created=r["created"], **json.loads(r["body"]))
                for r in db.execute("SELECT * FROM events WHERE kind='community-review' ORDER BY id")]


def local_job(state, ref):
    original = lookup(state, ref)
    require(original["item"]["kind"] == "strategy")
    for job_id in [original["job"]] + [r["job"] for r in reviews(state) if r["ref"] == ref]:
        if job_id:
            job = state.job(job_id)
            if eligible(job):
                return job
    raise ValueError("请先在本机复验此策略，再贡献反例。")


def losses(state, ref):
    job = local_job(state, ref)
    report = report_for(state, job)
    if job["spec"]["scenario"] == "selector":
        return selector_losses(job["spec"]["sender"]["source"], job["spec"]["code"])
    results = []
    for row in report["rows"]:
        a = row["arms"]["full/plugin"]
        for against in ("full/free", "silent"):
            b = row["arms"][against]
            if a["score"] < b["score"]:
                results.append(dict(key=row["case"], against=against, actual=a["action"], better=b["action"],
                                    loss=b["score"]-a["score"]))
    return results


@lru_cache(maxsize=8)
def selector_losses(source, fingerprint):
    # One concrete loss per task and reference, even when the task average improved.
    data, _ = selector._load()
    function = selector.parse(source)
    results = []
    for task in data["cases"]:
        pending = {"diverse", "largest"}
        for slot, seen in enumerate(selector._splits(len(task["inputs"]))):
            t = selector._replay(task, slot, seen, function)
            if not t["passed"]:
                for name in sorted(pending):
                    if next(o["passed"] for o in t["outcomes"] if o["id"] == t[name]):
                        results.append(dict(key=task["key"], slot=slot, against=name, actual=t["selected"],
                                            better=t[name], loss=1))
                        pending.remove(name)
            if not pending:
                break
    return results


def example(state, body):
    ref = body.get("ref", "")
    if ref:
        cid = lookup(state, ref)["item"]["challenge"]
        options = losses(state, ref)
        evidence = next((e for e in options if digest(e) == body["evidence"]), None)
        require(evidence, "本机无法复现这个退步案例。")
    else:
        evidence = library_evidence(body["key"], body["slot"])
        cid = "002" if evidence["key"] in challenges.catalogue()["reversals"] else "001"
    item = entry("example", body["author"], cid, ref=ref, note=text(body["note"], 500), evidence=evidence)
    store(state, [item])
    return item


def library_evidence(key, slot):
    r = challenges.replay(key, slot)
    passed = next(x["passed"] for x in r["outcomes"] if x["id"] == r["diverse"])
    good, bad = ("diverse", "largest") if passed else ("largest", "diverse")
    return dict(key=key, slot=slot, against=good, actual=r[bad], better=r[good], loss=1)


def proof(state, ref):
    """Show the local witness only after checking the claimed pair against a completed run."""
    item = lookup(state, ref)["item"]
    require(item["kind"] == "example" and item["ref"])
    e = item["evidence"]
    if e not in losses(state, item["ref"]):
        return dict(replayed=False)
    job = local_job(state, item["ref"])
    if "slot" in e:
        trace = studio.replay_selection(state, dict(job=job["id"], key=e["key"], slot=e["slot"]))
        options = {o["id"]: o for o in trace["outcomes"]}
        pair = [options[e[k]] for k in ("actual", "better")]
    else:
        row = next(row for row in report_for(state, job)["rows"] if row["case"] == e["key"])
        pair = [{k:row["arms"][arm][k] for k in ("action","message","score","message_units")}
                for arm in ("full/plugin", e["against"])]
    return dict(replayed=True, job=job["id"], pair=pair)


def board(state):
    jobs = {j["id"]: j for j in state.jobs()}
    with state.db() as db:
        rows = {r["id"][10:]: dict(created=r["created"], **json.loads(r["body"]))
                for r in db.execute("SELECT * FROM assets WHERE kind='community' ORDER BY created")}
    pending = []
    audits = reviews(state)
    for audit in audits:
        job = jobs[audit["job"]]
        target = rows[audit["ref"]]["item"]
        if not eligible(job, archived=True):
            pending.append(dict(audit, status=job["execution_status"], error=job["error"]))
            continue
        try:
            result = summary(state, job, archived=True)
        except (OSError, ValueError, KeyError):
            pending.append(dict(audit, status="failed", error="缺少可核对的本机报告"))
            continue
        item = entry("review", audit["author"], target["challenge"], ref=target["id"], result=result)
        rows[item["id"]] = dict(item=item, job=audit["job"], created=audit["created"])
    for row in rows.values():
        item = row["item"]
        if item["kind"] == "review":
            row["verdict"] = verdict(rows[item["ref"]]["item"]["result"], item["result"])
        if item["kind"] == "example" and not item["ref"]:
            evidence = item["evidence"]
            row["replayed"] = evidence == library_evidence(evidence["key"], evidence["slot"])
    review_jobs = {a["job"] for a in audits}
    return dict(items=sorted(rows.values(), key=lambda r: r["created"], reverse=True), pending=pending,
                ready=[j["id"] for j in jobs.values() if j["id"] not in review_jobs and eligible(j)])


def export(state, ref):
    items = [row["item"] for row in board(state)["items"]]
    target = next((i for i in items if i["id"] == ref), None)
    require(target, "未找到贡献。")
    root = target.get("ref") or ref
    group = [next(i for i in items if i["id"] == root)] + [i for i in items if i.get("ref") == root]
    package = dict(format=FORMAT, items=group, checksum=digest(group))
    require(len(canonical(package).encode()) < 1_950_000, "贡献包超出导入上限。")
    return package


def validate(item, root):
    require(isinstance(item, dict) and item["challenge"] in TASKS and author(item["author"]) == item["author"])
    kind, cid = item["kind"], item["challenge"]
    fields = set("id kind author challenge".split())
    if root is not None:
        require(root["kind"] == "strategy" and kind in ("example", "review")
                and item["ref"] == root["id"] and cid == root["challenge"], "贡献引用与父策略不一致。")
    if kind in ("strategy", "example"):
        fields.add("note")
        text(item["note"], 500)
    if kind in ("strategy", "review"):
        fields.add("result")
        r = item["result"]
        require(isinstance(r, dict) and set(r) == {"score", "base", "cost", "design", "decisions", "quality"})
        require(r["quality"] in ("pass", "needs_review"))
        require(all(re.fullmatch(r"-?\d{1,12}\.\d{6}", r[k]) for k in ("score", "base", "cost")))
        require(all(re.fullmatch("[0-9a-f]{64}", r[k]) for k in ("design", "decisions")))
    if kind == "strategy":
        fields.add("strategy")
        s = item["strategy"]
        require(isinstance(s, dict) and set(s) == {"name", "source", "kind"})
        text(s["name"], 80)
        studio._strategy(s)
        if TASKS[cid]["domain"] == "selector":
            require(s["kind"] == "python")
            selector.parse(s["source"])
        elif s["kind"] == "python":
            plugins.parse(s["source"])
    elif kind == "review":
        fields.add("ref")
        require(root and root["author"].casefold() != item["author"].casefold())
    elif kind == "example":
        fields.update(("ref", "evidence"))
        e = item["evidence"]
        require(isinstance(e, dict) and type(e["loss"]) is int and 0 < e["loss"] <= 10**9)
        text(e["key"], 100)
        if TASKS[cid]["domain"] == "selector":
            require(set(e) == {"key", "slot", "against", "actual", "better", "loss"})
            require(e["against"] in ("diverse", "largest") and e["loss"] == 1
                    and all(type(e[k]) is int and 0 <= e[k] < 10000 for k in ("slot","actual","better")))
        else:
            require(root and set(e) == {"key", "against", "actual", "better", "loss"}
                    and e["against"] in ("full/free", "silent"))
            text(e["actual"], 80)
            text(e["better"], 80)
        if root is None:
            require(item["ref"] == "" and e == library_evidence(e["key"], e["slot"]), "反例与本机封存记录不符。")
            require(cid == ("002" if e["key"] in challenges.catalogue()["reversals"] else "001"))
    else:
        raise ValueError("未知的贡献类型。")
    require(set(item) == fields and item["id"] == digest({k:v for k,v in item.items() if k != "id"}),
            "贡献字段或摘要校验失败。")


def receive(state, package):
    require(isinstance(package, dict) and set(package) == {"format", "items", "checksum"} and package["format"] == FORMAT)
    items = package["items"]
    require(isinstance(items, list) and items and digest(items) == package["checksum"] and redact(items) == items,
            "贡献包内容校验失败，请重新导出。")
    for i, item in enumerate(items):
        validate(item, items[0] if i else None)
    require(len({item["id"] for item in items}) == len(items))
    store(state, items)
    return items[0]
