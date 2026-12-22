"""JSON CLI for an agent using the same offline experiments as the local workbench."""
import argparse
import json
from pathlib import Path
from statistics import fmean
import subprocess
import sys

from . import __version__, exchange, submission
from .workbench import community as c, selector, studio
from .workbench.state import State
from .workbench.worker import run_worker


def describe(cid):
    task = c.TASKS[cid]
    domain = task["domain"]
    code = domain == "selector"
    return dict(**task, cases=c.COUNTS[domain], example=selector.EXAMPLE if code else studio.EXAMPLES[domain],
                contract=("select_test(inputs) 只读 id、size、visible、disagreement，返回一个输入编号。"
                          if code else "organize(packet) 返回 instruction 和 evidence_ids，兼容缺失的条件和结果。"),
                baseline="diverse" if code else "full/free", direction="min" if domain == "shop" else "max",
                cost_unit="seconds" if code else "bytes", offline=True, docs="docs/agent.zh-CN.md")


def version_body(args):
    task = c.TASKS[args.challenge]
    domain, sample = task["domain"], task["examples"][0]
    data = exchange.read_file(args.strategy)
    c.require(len(data) <= 16000, "策略超过 16,000 字节。")
    return dict(challenge=args.challenge, domain=domain, name=args.name or Path(args.strategy).stem,
                kind=args.kind, source=data.decode("utf-8-sig"), note=args.note,
                **(sample if domain == "selector" else dict(sample=sample)))


def execute(state, job):
    c.require(job["spec"]["live"] is False)
    state.control(job["id"], "start")
    run_worker(state.root, once=True, target=job["id"])
    done = state.job(job["id"])
    c.require(c.eligible(done), f"任务 {job['id']} 未完成标准评测，请检查本机任务队列。")
    return done


def evidence(state, key):
    job = state.job(key)
    spec = job["spec"]
    summary = c.summary(state, job)
    report = c.report_for(state, job)
    if spec["domain"] == "selector":
        rows = {r["key"]: (100*r["rates"]["custom"], 100*r["rates"]["diverse"]) for r in report["cases"]}
    else:
        sign = -1 if spec["domain"] == "shop" else 1
        rows = {r["case"]: tuple(sign*r["arms"]["full/"+a]["score"] for a in ("plugin", "free"))
                for r in report["rows"]}
    return spec["revision"]["receipt"]["challenge"], spec["version"], summary, rows


def analyze(state, key, against=None):
    cid, version, score, rows = evidence(state, key)
    task = describe(cid)
    other_cost = None
    if against:
        cid2, _, prev, other = evidence(state, against)
        c.require(cid == cid2 and score["design"] == prev["design"] and rows.keys() == other.keys(),
                  "仅可比较同一挑战、同一评测条件下的完整结果。")
        other_cost = float(prev["cost"])
    direction = -1 if task["direction"] == "min" else 1
    pairs = []
    for case, (actual, base) in rows.items():
        ref = other[case][0] if against else base
        pairs.append(dict(case=case, score=actual, reference=ref, gain=round(direction*(actual-ref), 9)))
    pairs.sort(key=lambda v: v["gain"])
    return dict(job=key, version=version, challenge=cid, result=score, api_cny=0,
                comparison=dict(against=against or task["baseline"], gain=round(fmean(p["gain"] for p in pairs), 6),
                                unit="工期节省" if direction < 0 else "百分点", cost_unit=task["cost_unit"],
                                cost_change=round(float(score["cost"])-other_cost, 6) if against else None,
                                better=sum(p["gain"] > 0 for p in pairs), worse=sum(p["gain"] < 0 for p in pairs),
                                tied=sum(p["gain"] == 0 for p in pairs),
                                losses=[p for p in pairs if p["gain"] < 0][:5],
                                wins=[p for p in reversed(pairs) if p["gain"] > 0][:5]),
                report=str(state.directory / "jobs" / key / "report.json"))


def write_once(path, data):
    p = Path(path)
    p.parent.mkdir(exist_ok=True, parents=True)
    if p.exists():
        c.require(p.read_bytes() == data, "文件已存在且内容不同，请另选输出路径。")
    else:
        with p.open("xb") as f:
            f.write(data)
    return str(p.resolve())


def dispatch(args):
    cmd = args.action
    if cmd == "list":
        return list(c.TASKS.values())
    if cmd == "show":
        return describe(args.challenge)
    if cmd == "preview":
        return studio.preview(version_body(args))
    state = State(args.root)
    if cmd == "run":
        body = version_body(args)
        if args.parent:
            cid, version, _, _ = evidence(state, args.parent)
            c.require(cid == args.challenge, "父实验属于另一项挑战。")
            body["parent"] = version
        v = studio.save_version(state, body)
        done = execute(state, c.prepare(state, dict(version=v["id"])))
        return analyze(state, done["id"], args.parent)
    if cmd == "analyze":
        return analyze(state, args.job, args.against)
    if cmd == "history":
        return [dict(job=j["id"], version=j["spec"]["version"], name=j["spec"]["sender"]["name"],
                     parent=j["spec"]["revision"].get("parent"), quality=j["quality_status"])
                for j in state.jobs() if c.eligible(j) and j["spec"]["revision"]["receipt"]["challenge"] == args.challenge]
    if cmd == "sync":
        return exchange.sync(state, args.from_dir, gh=submission.github if args.gh else None)
    if cmd == "leaderboard":
        return exchange.leaderboard(state, args.challenge)
    if cmd == "export":
        item = c.submit(state, dict(job=args.job, author=args.author, note=args.note))
        plan = submission.plan(state, item)
        out = write_once(args.out or state.root / "outbox" / plan["path"], exchange.encode(item))
        return dict(id=item["id"], file=out, plan=plan)
    if args.file and cmd == "verify":
        with Path(args.file).open("rb") as f:
            data = f.read(1_950_001)
        c.require(len(data) <= 1_950_000, "贡献包超出导入上限。")
        package = json.loads(data)
        c.require(isinstance(package, dict) and isinstance(package.get("items"), list)
                  and package["items"] and package["items"][0]["kind"] == "strategy", "复验需要策略贡献包。")
        item = c.receive(state, package)
    elif args.file:
        item = exchange.decode(exchange.read_file(args.file))
    elif cmd == "verify":
        item = exchange.select(state, args.id)
    else:
        item = c.lookup(state, args.id)["item"]
    if cmd == "submit":
        result = submission.submit(state, item, publish=args.publish, create_fork=args.create_fork)
        if result["published"]:
            state.event(c.lookup(state, item["id"])["job"], "github-pr", result)
        return result
    if not args.file:
        c.receive(state, exchange.packet(item))
    job = execute(state, c.prepare(state, dict(ref=item["id"], author=args.author)))
    result = analyze(state, job["id"])
    result["verdict"] = c.verdict(item["result"], result["result"])
    if args.out:
        pack = c.export(state, item["id"])
        result["receipt"] = write_once(args.out, (json.dumps(pack, ensure_ascii=False) + "\n").encode())
    return result


def parser():
    p = argparse.ArgumentParser(description="Coop Lab · 标准离线挑战，默认 JSON 输出")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--root", default="outputs/coop-lab", help="与工作台共享的数据根目录")
    top = p.add_subparsers(dest="action", required=True)
    tasks = top.add_parser("challenges").add_subparsers(dest="action", required=True)
    tasks.add_parser("list")
    tasks.add_parser("show").add_argument("challenge", choices=c.TASKS)
    experiments = top.add_parser("experiment").add_subparsers(dest="action", required=True)
    for name in ("preview", "run"):
        sub = experiments.add_parser(name)
        sub.add_argument("--challenge", choices=c.TASKS, required=True)
        sub.add_argument("--strategy", required=True)
        sub.add_argument("--kind", choices=("python", "prompt"), default="python")
        sub.add_argument("--name")
        sub.add_argument("--note", default="")
        if name == "run":
            sub.add_argument("--parent", help="同一挑战上一轮 job ID，自动进行配对比较")
    experiments.add_parser("history").add_argument("challenge", choices=c.TASKS)
    review = experiments.add_parser("analyze")
    review.add_argument("--job", required=True)
    review.add_argument("--against")
    contribute = top.add_parser("contribution").add_subparsers(dest="action", required=True)
    export = contribute.add_parser("export")
    for key in ("job", "author", "note"):
        export.add_argument("--"+key, required=True)
    export.add_argument("--out")
    for name in ("verify", "submit"):
        sub = contribute.add_parser(name)
        src = sub.add_mutually_exclusive_group(required=True)
        src.add_argument("--file")
        src.add_argument("--id")
        if name == "verify":
            sub.add_argument("--author", required=True)
            sub.add_argument("--out", help="含本机复验回执的协作包")
        else:
            sub.add_argument("--publish", action="store_true", help="以当前 gh 身份实际创建投稿 PR")
            sub.add_argument("--create-fork", action="store_true", help="允许在个人账号创建缺少的 Fork")
    top.add_parser("leaderboard").add_argument("challenge", nargs="?", choices=c.TASKS)
    sync = top.add_parser("sync").add_mutually_exclusive_group()
    sync.add_argument("--from-dir", help="离线读取 contributions 目录，省略时访问 GitHub")
    sync.add_argument("--gh", action="store_true", help="通过已登录的 gh 读取主分支提交及目录，适合匿名限流时使用")
    return p


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = parser().parse_args()
    try:
        result = dispatch(args)
    except (ValueError, OSError, KeyError, TypeError, RecursionError, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(ok=False, error=str(exc)[:400]), ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 2 if args.action == "verify" and result["verdict"] != "matched" else 0


if __name__ == "__main__":
    sys.exit(main())
