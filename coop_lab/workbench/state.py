"""Persistent jobs and research assets; immutable specs, mutable control state."""
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import time
import uuid

from pilot.config import canonical, digest
from coop_lab import protocol
from coop_lab.runner import strategy_specs


def workbench_hash():
    return digest({p.name: p.read_text(encoding="utf-8") for p in sorted(Path(__file__).parent.glob("*.py"))})


def request_identity(unit, snapshot, model, tools, code_hash):
    required = {"protocol", "bundle", "case", "strategy", "role", "stage", "round", "step", "replicate"}
    if set(unit) != required:
        raise ValueError("Exact immutable logical-unit fields required")
    # Preserve message and action display order; unlike canonical(), do not sort input maps.
    ordered = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return digest({"unit": unit, "ordered_request": ordered, "model": model, "tools": tools, "code": code_hash})


class State:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.directory = self.root / "workbench"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "control.sqlite"
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, spec TEXT NOT NULL, spec_hash TEXT NOT NULL,
                  execution_status TEXT NOT NULL, phase TEXT NOT NULL, coverage TEXT NOT NULL,
                  quality_status TEXT NOT NULL, stop_reason TEXT, owner TEXT, generation INTEGER DEFAULT 0,
                  lease_until REAL DEFAULT 0, created REAL NOT NULL, updated REAL NOT NULL, error TEXT);
                CREATE TABLE IF NOT EXISTS assets(id TEXT PRIMARY KEY, kind TEXT NOT NULL, body TEXT NOT NULL,
                  created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, job TEXT, kind TEXT, body TEXT, created REAL);
            """)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    def event(self, job, kind, body):
        with self.db() as db:
            db.execute("INSERT INTO events(job,kind,body,created) VALUES (?,?,?,?)", (job, kind, canonical(body), time.time()))

    def assets(self, kind):
        with self.db() as db:
            return [dict(id=r["id"], **json.loads(r["body"])) for r in db.execute("SELECT * FROM assets WHERE kind=? ORDER BY created", (kind,))]

    def asset(self, kind, body):
        if kind not in {"hypothesis", "lineage", "pool", "archive", "version"}:
            raise ValueError("Unknown asset type")
        if len(canonical(body).encode()) > 1_500_000:
            raise ValueError("Asset too large")
        if kind == "hypothesis":
            allowed = {"title", "claim", "primary", "stop_rule", "run_ids", "assessment"}
            if set(body) - allowed or not all(isinstance(body.get(k), str) and body[k].strip() for k in ("title", "claim", "primary", "stop_rule")):
                raise ValueError("Hypothesis requires title, claim, primary, stop_rule")
            if body.get("assessment", "unresolved") not in {"unresolved", "supported", "contradicted", "inconclusive"}:
                raise ValueError("Unknown evidence assessment")
        if kind == "lineage":
            if set(body) != {"strategy", "parents", "hypothesis", "note"} or not isinstance(body["parents"], list):
                raise ValueError("Lineage requires strategy, parents, hypothesis, note")
            ids = [body["strategy"], *body["parents"]]
            if len(set(ids)) != len(ids):
                raise ValueError("Distinct strategy versions required")
            strategy_specs(ids, self.root / "strategies")
            edges = {x["strategy"]: x["parents"] for x in self.assets("lineage")}
            if body["strategy"] in edges:
                raise ValueError("Lineage already registered for this version")
            def ancestors(node, seen):
                if node == body["strategy"]:
                    raise ValueError("Cyclic lineage")
                if node not in seen:
                    seen.add(node)
                    for parent in edges.get(node, []):
                        ancestors(parent, seen)
            for parent in body["parents"]:
                ancestors(parent, set())
        key = kind + "-" + digest(body)[:20]
        with self.db() as db:
            db.execute("INSERT OR IGNORE INTO assets VALUES (?,?,?,?)", (key, kind, canonical(body), time.time()))
        return {"id": key, **body}

    def preview(self, body):
        allowed = {"arms", "roots", "message_tokens", "native", "repetitions", "suite", "hypothesis", "budgets", "idempotency_key"}
        if set(body) - allowed:
            raise ValueError("Unexpected configuration field; paid runs are not enabled here")
        arms = body.get("arms", ["free", "boundary", "self"])
        if not isinstance(arms, list) or not 2 <= len(arms) <= 8 or len(set(arms)) != len(arms):
            raise ValueError("Choose 2..8 distinct strategies")
        specs = strategy_specs(arms, self.root / "strategies")
        roots, reps, cap = body.get("roots", 1), body.get("repetitions", 1), body.get("message_tokens", 700)
        if any(type(x) is not int for x in (roots, reps, cap)) or not 1 <= roots <= 3 or not 1 <= reps <= 3 or not 128 <= cap <= 4096:
            raise ValueError("Roots/repetitions 1..3, message units 128..4096")
        native = body.get("native", False)
        if type(native) is not bool:
            raise ValueError("native must be boolean")
        suite = body.get("suite", "L2")
        if suite not in {"L1", "L2", "L3", "L4"}:
            raise ValueError("Choose L1..L4")
        if suite == "L4" and not native:
            raise ValueError("L4 requires real CPU execution")
        budgets = body.get("budgets", [256, 700, 1400]) if suite == "L3" else [cap]
        if not isinstance(budgets, list) or not 1 <= len(budgets) <= 4 or any(type(c) is not int or not 128 <= c <= 4096 for c in budgets) or len(set(budgets)) != len(budgets):
            raise ValueError("Choose 1..4 distinct byte budgets, each 128..4096")
        if body.get("hypothesis") and body["hypothesis"] not in {x["id"] for x in self.assets("hypothesis")}:
            raise ValueError("Unknown hypothesis")
        config = protocol.default_config()
        config["lab"].update(arms=arms, roots=roots, split="dev", model_concurrency=1)
        return {"version": "workbench-offline-1", "suite": suite, "native": native, "config": config,
                "strategies": specs, "budgets": budgets, "repetitions": reps,
                "hypothesis": body.get("hypothesis"), "runner_hash": protocol.code_hash(), "workbench_hash": workbench_hash(),
                "estimate": {"episodes": roots * 3 * len(arms) * reps * len(budgets), "api_cny": 0,
                             "model": "scripted fixture", "message_unit": "UTF-8 bytes", "research_claim": False},
                "fairness": {"same_evidence": True, "same_revision_opportunities": True,
                             "actual_cost_matched": False, "frozen_strategies": True}}

    def freeze(self, body, live_config=None):
        spec = self.preview(body)
        spec["live"] = live_config is not None
        if live_config is not None:
            if not live_config.get("pricing_verified") or not live_config.get("tokenizer", {}).get("path"):
                raise ValueError("Live requires verified prices and local tokenizer")
            if live_config["lab"]["split"] != "dev" or not body.get("native"):
                raise ValueError("Live requires dev and native execution")
            cfg = deepcopy(live_config)
            cfg["lab"].update(spec["config"]["lab"])
            spec["config"] = cfg
            spec["estimate"].update(api_cny=None, hard_cap_cny=cfg["budget"]["hard_cny"],
                operating_cap_cny=cfg["budget"]["operating_cny"], model=cfg["models"]["receiver"]["name"], message_unit="model tokens")
        token = body.get("idempotency_key") or uuid.uuid4().hex
        if not isinstance(token, str) or not 1 <= len(token) <= 100:
            raise ValueError("Invalid idempotency key")
        key = "wb-" + digest(token)[:20]
        units = []
        for cap in spec["budgets"]:
            for rep in range(1, spec["repetitions"] + 1):
                cfg = deepcopy(spec["config"])
                run_id = f"{key}-c{cap}-r{rep}"
                cfg["lab"]["replicate_id"] = run_id
                cfg["protocol"]["message_tokens"] = cap
                units.append({"id": run_id, "config": cfg, "cap": cap, "replicate": rep})
        spec["units"] = units
        return self.save_spec(key, spec)

    def save_spec(self, key, spec):
        now = time.time()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT spec_hash FROM jobs WHERE id=?", (key,)).fetchone()
            if old and old[0] != digest(spec):
                raise ValueError("Idempotency key reused with different config")
            db.execute("INSERT OR IGNORE INTO jobs(id,spec,spec_hash,execution_status,phase,coverage,quality_status,created,updated) VALUES (?,?,?,'idle','frozen','none','pending',?,?)", (key, canonical(spec), digest(spec), now, now))
            db.commit()
        return self.job(key)

    def job(self, key):
        with self.db() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
        if not row:
            raise ValueError("Job not found")
        result = dict(row)
        result["spec"] = json.loads(result["spec"])
        if digest(result["spec"]) != result["spec_hash"]:
            raise ValueError("Frozen job hash mismatch")
        return result

    def jobs(self):
        with self.db() as db:
            ids = [r[0] for r in db.execute("SELECT id FROM jobs ORDER BY created DESC")]
        return [self.job(key) for key in ids]

    def control(self, key, action):
        now = time.time()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
            if row is None:
                raise ValueError("Job not found")
            old = row["execution_status"]
            if action in {"start", "resume"} and old in {"idle", "paused", "failed"}:
                if row["lease_until"] > now:
                    raise ValueError("Worker still owns this job")
                new = "queued"
            elif action == "pause" and old in {"running", "queued"}:
                new = "pausing" if old == "running" else "paused"
            elif action == "cancel" and old in {"idle", "queued", "running", "pausing", "paused", "failed"}:
                new = "cancelling" if old in {"running", "pausing"} else "cancelled"
            else:
                raise ValueError(f"Cannot {action} a {old} job")
            db.execute("UPDATE jobs SET execution_status=?,stop_reason=?,updated=? WHERE id=?", (new, "user" if action in {"pause", "cancel"} else None, now, key))
            db.commit()
        self.event(key, "control", {"action": action, "from": old, "to": new})
        return self.job(key)

    def claim(self, owner, lease=30, live_authorized=False, target=None):
        now = time.time()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            # Expired jobs need explicit recovery; never automatically duplicate a remote request.
            db.execute("UPDATE jobs SET execution_status='failed',stop_reason='worker_lost',error='Lease expired; inspect then resume',owner=NULL WHERE execution_status IN ('running','pausing','cancelling') AND lease_until<?", (now,))
            if db.execute("SELECT 1 FROM jobs WHERE execution_status IN ('running','pausing','cancelling') AND lease_until>?", (now,)).fetchone():
                db.commit()
                return None
            candidates = db.execute("SELECT id,spec FROM jobs WHERE execution_status='queued' ORDER BY created").fetchall()
            row = next((r for r in candidates if (target is None or r["id"] == target)
                        and (not json.loads(r["spec"]).get("live") or live_authorized)), None)
            if row:
                db.execute("UPDATE jobs SET execution_status='running',owner=?,generation=generation+1,lease_until=?,updated=?,error=NULL WHERE id=?", (owner, now + lease, now, row[0]))
            db.commit()
        return self.job(row[0]) if row else None

    def update_owned(self, key, owner, generation, **fields):
        allowed = {"phase", "coverage", "quality_status", "execution_status", "stop_reason", "error", "lease_until"}
        if not fields or set(fields) - allowed:
            raise ValueError("Invalid worker update")
        fields["updated"] = time.time()
        with self.db() as db:
            sql = ",".join(f"{k}=?" for k in fields)
            changed = db.execute(f"UPDATE jobs SET {sql} WHERE id=? AND owner=? AND generation=? AND lease_until>?", (*fields.values(), key, owner, generation, time.time())).rowcount
        if changed != 1:
            raise ValueError("Worker lease no longer valid")

    def events(self, key):
        self.job(key)
        with self.db() as db:
            return [{**dict(r), "body": json.loads(r["body"])} for r in db.execute("SELECT * FROM events WHERE job=? ORDER BY id", (key,))]
