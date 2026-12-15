"""Read-only adapters: preserve original metrics, explain observed differences."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import shutil
import tempfile

ID = re.compile(r"^[a-zA-Z0-9_-]{1,120}$")
PRIVATE_KEYS = {"api_key", "authorization", "password", "secret", "access_token", "reasoning_content"}
INTERFACE_REPLAY = "v4-interface-replay-1"


def replay_arm(record):
    # Repetitions belong to the same arm. Keep the full trajectory_key for lookup.
    return f"{record['policy']}/{record['interface']}"


def handoff_group(g, replay):
    arm = replay_arm(g) if replay else g["arm"]
    policy, _, variant = arm.partition("/")
    policy = {"free": "高质量自由摘要", "boundary": "条件边界摘要"}.get(policy, policy)
    variant = {"original": "原接口", "explained": "补充接口说明", "full": "完整证据",
               "no_conditions": "去掉条件", "no_alternative_yield": "去掉备选收益"}.get(variant, variant)
    tokens = (g["api_prompt_tokens"] + g["api_completion_tokens"] if replay
              else g.get("api_tokens", g.get("total_api_tokens")))
    return {"arm": arm, "name": f"{policy} · {variant}", "assigned": g["assigned"], "success": g["success"],
            "waste": g["unproductive_trials"], "missed": g["not_found_itt"],
            "opportunities": g.get("known_opportunities", g.get("opportunities")), "incomplete": g["incomplete"],
            "cost": g.get("ledger_cny", g.get("accounted_cny")), "calls": g.get("calls", g.get("requests")),
            "tokens": tokens}


def redact(value):
    if isinstance(value, dict):
        return {k: ("[REDACTED]" if k.lower() in PRIVATE_KEYS else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return re.sub(r"\bsk-[A-Za-z0-9_-]{12,}\b", "[REDACTED]", value)
    return value


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class Catalog:
    def __init__(self, root):
        self.root = Path(root).resolve()

    def path(self, run):
        if not ID.fullmatch(run) or any(t in run.lower() for t in ("formal", "heldout", "held-out")):
            raise ValueError("Development run ID required")
        path = (self.root / "runs" / run).resolve()
        if path.parent != (self.root / "runs").resolve():
            raise ValueError("Run outside workspace")
        return path

    def manifest(self, run):
        m = read_json(self.path(run) / "manifest.json")
        if m.get("config", {}).get("lab", {}).get("split") != "dev":
            raise ValueError("Only development records are available here")
        return m

    @contextmanager
    def db(self, run):
        path = self.path(run)
        if not (path / "summary.json").exists():
            raise ValueError("Detailed historical analysis requires a sealed run")
        # Read a private copy: SQLite may need WAL recovery even after a report
        # was written. immutable=1 alone would silently omit committed WAL data.
        with tempfile.TemporaryDirectory(prefix="coop-read-") as temp:
            target = Path(temp) / "run.sqlite"
            for suffix in ("", "-wal"):
                source = path / ("run.sqlite" + suffix)
                if source.exists():
                    shutil.copyfile(source, str(target) + suffix)
            db = sqlite3.connect(target)
            db.row_factory = sqlite3.Row
            try:
                yield db
            finally:
                db.close()

    def record(self, run, kind, key):
        with self.db(run) as db:
            row = db.execute("SELECT body FROM records WHERE kind=? AND key=?", (kind, key)).fetchone()
        return json.loads(row[0]) if row else None

    def runs(self):
        result = []
        for p in sorted((self.root / "runs").glob("*/manifest.json"), reverse=True):
            try:
                m = self.manifest(p.parent.name)
                s = read_json(p.parent / "summary.json") if (p.parent / "summary.json").exists() else {}
                result.append({"id": p.parent.name, "version": m.get("version"), "mode": m.get("mode"),
                               "native": m.get("native"), "complete": bool(s),
                               "supported": bool(s.get("metrics") or s.get("groups")),
                               "rows": len(s.get("rows", [])), "cost": s.get("real_api_cny"),
                               "split": "dev"})
            except (ValueError, OSError, KeyError):
                # One unknown/corrupt version must not take down the catalog.
                continue
        return result

    def report(self, run):
        m = self.manifest(run)
        p = self.path(run) / "summary.json"
        if not p.exists():
            return {"pending": True, "id": run}
        s = read_json(p)
        rows = s.get("rows", [])
        groups = []
        pairs = s.get("pairs", [])
        issues = []
        if m.get("version") in ("checked-handoff-v3", "scoped-handoff-v4", INTERFACE_REPLAY):
            replay = m["version"] == INTERFACE_REPLAY
            if replay:
                rows = [{**r, "arm": replay_arm(r)} for r in rows]
                issues.append("复用封存的交接消息，费用只计本轮接收者调用。")
            groups = [handoff_group(g, replay) for g in s.get("metrics", [])]
            pairs = [{**pair, "complete": pair["censored"] is False}
                     for comparison in s.get("comparisons", []) for pair in comparison["pairs"]]
            issues.append("遗漏按所有已知机会中未成功的次数统计，包含未完成轨迹，不能全部归为错误停止。")
        elif isinstance(s.get("groups"), dict):
            for arm, g in s["groups"].items():
                arm_rows = [r for r in rows if r.get("arm") == arm]
                groups.append({"arm": arm, "name": arm, "assigned": g.get("assigned"),
                    "success": g.get("success"), "waste": g.get("unproductive_trials"),
                    "missed": g.get("missed_opportunity"), "opportunities": sum(r.get("known_opportunity") is True for r in arm_rows),
                    "incomplete": g.get("incomplete"), "cost": g.get("ledger_cny"), "calls": g.get("calls"),
                    "tokens": sum(g.get(k, 0) for k in ("prompt_tokens", "completion_tokens"))})
        elif isinstance(s.get("metrics"), list):
            for g in s["metrics"]:
                rs = [r for r in rows if r.get("arm") == g["arm"]]
                groups.append({"arm": g["arm"], "name": g.get("name", g["arm"]), "assigned": g.get("cases"),
                    "success": sum(r.get("success") is True for r in rs),
                    "waste": sum(r.get("unproductive_trials", 0) for r in rs),
                    "missed": sum(r.get("missed_opportunity") is True for r in rs),
                    "opportunities": sum(r.get("audited_opportunity") is True for r in rs),
                    "incomplete": g.get("incomplete_or_invalid"), "cost": g.get("accounted_cny"), "calls": g.get("calls"), "tokens": g.get("reported_tokens")})
        for g in groups:
            if g["opportunities"] and g["success"] == g["opportunities"]:
                issues.append(f"{g['arm']} 已确认机会均找到：避免遗漏指标可能接近天花板。")
        if any(g.get("incomplete") for g in groups):
            issues.append("存在不完整／无效轨迹；同时查看全部分配与共同完成结果。")
        issues.append("独立重复和同根变体不是新增独立任务。诊断标签不是因果证明。")
        return redact({"id": run, "version": m.get("version"), "mode": m.get("mode"), "native": m.get("native"),
            "groups": groups, "rows": rows, "pairs": pairs, "raw": s, "issues": issues,
            "source_hash": sha(p), "complete_pairs": sum(p.get("complete") is True for p in pairs),
            "config": m.get("config"), "supported": bool(groups)})

    def trace(self, run, key):
        m = self.manifest(run)
        trace = self.record(run, "trajectories", key)
        if trace is None:
            raise ValueError("Trajectory not found")
        case = trace["case_id"]
        if m.get("version") == INTERFACE_REPLAY:
            arm = replay_arm(trace)
            source = self.record(run, "source_inputs", case + "/" + trace["policy"]) or {}
            view = source.get("view", {})
            # A frozen source draft may have failed delivery. Show only the actual input below.
            message = None
        else:
            arm = trace["arm"]
            view = self.record(run, "views", case) or self.record(run, "packets", case) or {}
            message = self.record(run, "messages", key)
            if message is None and "/r" in key:
                message = self.record(run, "messages", key.rsplit("/r", 1)[0])
        if message is None and trace.get("steps"):
            delivered = trace["steps"][0].get("visible", {}).get("handoff")
            if delivered is not None:
                message = {"text": delivered.get("text", "") if isinstance(delivered, dict) else delivered,
                           "delivery": delivered, "source": "actual receiver input"}
        steps = []
        for i, st in enumerate(trace.get("steps", [])):
            decision = st.get("decision") or {}
            proposal = (st.get("proposal") or {}).get("value") or {}
            ids = set(decision.get("evidence_ids", []))
            for assessment in decision.get("assessment", []):
                ids.update(assessment.get("evidence_ids", []))
            labels = []
            check = st.get("check") or {}
            if check.get("errors") or st.get("validation_errors"):
                labels.append({"level": "fact", "label": "契约校验失败"})
            r = st.get("result") or {}
            if r.get("uncertain") or (r and r.get("effective") is None):
                labels.append({"level": "fact", "label": "执行收益不确定"})
            if proposal and proposal.get("action") != decision.get("action"):
                labels.append({"level": "fact", "label": "复核改变初选"})
            steps.append({"index": i, "proposal_action": proposal.get("action"), "action": decision.get("action"),
                "reason": decision.get("reason"), "citations": sorted(ids), "labels": labels,
                "visible": st.get("visible"), "decision": decision, "result": st.get("result"),
                "request_key": st.get("request_key"), "proposal_request_key": (st.get("proposal") or {}).get("request_key"),
                "validation": check or st.get("validation_errors")})
        return redact({"key": key, "case_id": case, "arm": arm, "status": trace.get("status"),
                       "view": view, "message": message, "steps": steps,
                       "audit": self.record(run, "audit", case), "audit_label": "决策封存后的评分；不是当时可见输入"})

    def call(self, run, key):
        self.manifest(run)
        with self.db(run) as db:
            rows = db.execute("SELECT id,request_key,stage,role,request,status,charge,reserved,response,error,usage_known FROM calls WHERE request_key=? ORDER BY id", (key,)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            for field in ("request", "response"):
                if item[field]:
                    item[field] = json.loads(item[field])
            result.append(redact(item))
        return result

    def compare(self, run, left, right):
        a, b = self.trace(run, left), self.trace(run, right)
        if a["case_id"] != b["case_id"]:
            raise ValueError("Paired comparison requires the same case")
        if left.rsplit("/r", 1)[-1] != right.rsplit("/r", 1)[-1] and "/r" in left and "/r" in right:
            raise ValueError("Paired comparison requires the same repetition")
        difference = None
        for i in range(max(len(a["steps"]), len(b["steps"]))):
            sa = a["steps"][i] if i < len(a["steps"]) else {}
            sb = b["steps"][i] if i < len(b["steps"]) else {}
            if sa.get("action") != sb.get("action"):
                difference = {"step": i + 1, "left": sa.get("action"), "right": sb.get("action"),
                    "stage": "初选已不同" if sa.get("proposal_action") != sb.get("proposal_action") else "复核或后续路径不同"}
                break
        return {"left": a, "right": b, "first_difference": difference,
                "interpretation": "配对观察；共同起点后的路径可分叉。因果解释需要额外干预证据。"}

    def mine(self, run, baseline, candidate):
        report = self.report(run)
        rows = {(r["case_id"], r.get("repetition", 1), r["arm"]): r for r in report.get("rows", [])}
        items = []
        for (case, rep, arm), a in rows.items():
            b = rows.get((case, rep, candidate))
            if arm != baseline or b is None:
                continue
            tags = []
            if a.get("incomplete") or b.get("incomplete"):
                tags.append("接口／不完整案例")
            elif a.get("success") is True and b.get("success") is False:
                tags.append("潜在负迁移")
            elif a.get("success") is False and b.get("success") is True:
                tags.append("潜在改善案例")
            if a.get("unproductive_trials") != b.get("unproductive_trials"):
                tags.append("试错次数不同")
            if tags:
                items.append({"case_id": case, "repetition": rep, "tags": tags, "baseline": a, "candidate": b})
        return {"run": run, "baseline": baseline, "candidate": candidate, "source_hash": report["source_hash"],
                "rule_version": "development-miner-1", "total_pairs": sum(k[2] == baseline and (k[0], k[1], candidate) in rows for k in rows),
                "purpose": "开发探索池；保留全部来源，不作为独立验证效果估计", "items": items}
