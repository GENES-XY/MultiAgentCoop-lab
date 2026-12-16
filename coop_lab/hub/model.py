"""Accounts and the publication boundary for the shared, offline challenge board."""
from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import re
import secrets
import sqlite3
import time

from coop_lab import plugins
from coop_lab.workbench import community as c, selector, studio
from pilot.config import canonical, digest


DAILY_POSTS, DAILY_RUNS, ACTIVE, QUEUE = 20, 6, 2, 12


class LimitExceeded(ValueError):
    def __init__(self, message, retry=60):
        super().__init__(message)
        self.retry = retry


def quota(db, name):
    since = time.time()-86400
    posts, active = db.execute("""SELECT count(*) FILTER (WHERE created>?),
                                 count(*) FILTER (WHERE status IN ('queued','running'))
                                 FROM posts WHERE owner=?""", (since, name)).fetchone()
    runs = db.execute("""SELECT count(*) FROM posts p JOIN history h ON p.id=h.post
                         WHERE p.owner=? AND h.status='queued' AND h.created>?""", (name, since)).fetchone()[0]
    return dict(posts=posts, post_limit=DAILY_POSTS, runs=runs, run_limit=DAILY_RUNS,
                active=active, active_limit=ACTIVE)


def reserve(db, name):
    # The queued history row is the charge, including failed runs. Always inside BEGIN IMMEDIATE.
    q = quota(db, name)
    if q["runs"] >= DAILY_RUNS:
        raise LimitExceeded("该投稿人或复验人的 24 小时评测额度已用完。")
    if q["active"] >= ACTIVE:
        raise LimitExceeded("该账号的排队和运行名额已满，请等待已有任务结束。")
    if db.execute("SELECT count(*) FROM posts WHERE status IN ('queued','running')").fetchone()[0] >= QUEUE:
        raise LimitExceeded("评测队列已满，请稍后重试。")
    if db.execute("SELECT 1 FROM deployment WHERE secure AND worker_until<=?", (time.time(),)).fetchone():
        raise ConnectionError("独立评测服务尚未就绪，请稍后重试。")


def check_secrets(value):
    sensitive = r"(?:gh[opurs]_|github_pat_)[A-Za-z0-9_]{16,}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    c.require(c.redact(value) == value and not re.search(sensitive, value), "请先移除疑似密钥。")


def public_text(value, limit=500):
    value = c.text(value, limit)
    check_secrets(value)
    return value


def password_hash(value, salt):
    return hashlib.scrypt(value.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=67108864)


def require_role(condition):
    if not condition:
        raise PermissionError("请使用有权限的账号操作。")


def event(db, key, actor, status, reason=""):
    db.execute("INSERT INTO history VALUES (?,?,?,?,?)", (key, actor, status, reason, time.time()))
    db.execute("UPDATE posts SET status=? WHERE id=?", (status, key))


def fetch(db, key):
    row = db.execute("SELECT * FROM posts WHERE id=?", (key,)).fetchone()
    c.require(row, "找不到对应记录。")
    return dict(row, data=json.loads(row["data"]))


class Hub:
    def __init__(self, root, *, secure=None):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS accounts(
                    name TEXT PRIMARY KEY, folded TEXT UNIQUE, salt BLOB, verifier BLOB, reviewer INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, name TEXT, expires REAL);
                CREATE TABLE IF NOT EXISTS posts(
                    id INTEGER PRIMARY KEY, cid TEXT, kind TEXT, owner TEXT, parent INTEGER,
                    prior INTEGER, status TEXT, data TEXT, created REAL);
                CREATE TABLE IF NOT EXISTS history(post INTEGER, actor TEXT, status TEXT, reason TEXT, created REAL);
                CREATE INDEX IF NOT EXISTS owner_posts ON posts(owner,created);
                CREATE INDEX IF NOT EXISTS queued_events ON history(status,created);
                CREATE TABLE IF NOT EXISTS deployment(
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1), secure INTEGER, worker_until REAL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS oauth(state TEXT PRIMARY KEY, browser TEXT, expires REAL);
                CREATE TABLE IF NOT EXISTS github(name TEXT PRIMARY KEY, login TEXT);
            """)
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone()
            db.execute("INSERT OR IGNORE INTO deployment(singleton,secure) VALUES(1,?)",
                       (int(bool(secure) and not existing),))
            self.secure = bool(db.execute("SELECT secure FROM deployment").fetchone()[0])
            c.require(secure is None or self.secure == secure, "本机预览和对外服务必须使用不同的数据目录。")

    @contextmanager
    def db(self, write=False):
        with closing(sqlite3.connect(self.root / "hub.sqlite", timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def login(self, name, password, register=False):
        require_role(not self.secure)
        name = c.author(public_text(name, 32))
        c.require(isinstance(password, str) and 10 <= len(password) <= 128, "密码长度为 10 至 128 位。")
        with self.db() as db:
            account = db.execute("SELECT * FROM accounts WHERE folded=?", (name.casefold(),)).fetchone()
        salt = account["salt"] if account else secrets.token_bytes(16)
        key = password_hash(password, salt)
        with self.db(write=True) as db:
            if register:
                added = db.execute("INSERT OR IGNORE INTO accounts(name,folded,salt,verifier) VALUES (?,?,?,?)",
                                   (name, name.casefold(), salt, key))
                c.require(added.rowcount, "账号已被使用。")
            else:
                if not account or not secrets.compare_digest(key, account["verifier"]):
                    raise PermissionError("账号或密码错误。")
                name = account["name"]
            return self.session(db, name)

    @staticmethod
    def session(db, name):
        token = secrets.token_urlsafe(32)
        db.execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
        db.execute("INSERT INTO sessions VALUES (?,?,?)", (digest(token), name, time.time()+43200))
        return token

    def set_reviewer(self, name, enabled):
        """Operator command only. Never exposed to web clients."""
        with self.db(write=True) as db:
            changed = db.execute("UPDATE accounts SET reviewer=? WHERE name=?", (int(enabled), name))
            c.require(changed.rowcount, "请先注册并核对账号。")
            db.execute("DELETE FROM sessions WHERE name=?", (name,))

    def logout(self, token):
        with self.db(write=True) as db:
            db.execute("DELETE FROM sessions WHERE token=?", (digest(token),))

    @staticmethod
    def user(db, token):
        row = db.execute("""SELECT a.name, a.reviewer, g.login FROM sessions s JOIN accounts a ON s.name=a.name
                            LEFT JOIN github g ON g.name=a.name
                            WHERE s.token=? AND s.expires>?""", (digest(token), time.time())).fetchone()
        return dict(row) if row else None

    def view(self, token):
        with self.db() as db:
            db.execute("BEGIN")
            me = self.user(db, token)
            usage = quota(db, me["name"]) if me else None
            ready = not self.secure or db.execute("SELECT worker_until FROM deployment").fetchone()[0] > time.time()
            has_reviewer = bool(db.execute("SELECT 1 FROM accounts WHERE reviewer=1 LIMIT 1").fetchone())
            records = {}
            for row in db.execute("""SELECT * FROM posts WHERE status='public' OR owner=? OR ?
                                     ORDER BY id DESC""", (me and me["name"], bool(me and me["reviewer"]))):
                post = dict(row, data=json.loads(row["data"]), history=[])
                records[row["id"]] = post
            for record in records.values():
                if record["prior"] not in records:
                    record["prior"] = None
            for row in db.execute("SELECT * FROM history ORDER BY rowid"):
                if row["post"] in records:
                    records[row["post"]]["history"].append(dict(row))
        progress = {}
        for cid in c.TASKS:
            visible = [r for r in records.values() if r["cid"] == cid and r["status"] == "public"]
            reviews = [r for r in visible if r["kind"] == "review"]
            matches = {r["parent"] for r in reviews if r["data"]["verdict"] == "matched"}
            flags = {r["parent"] for r in reviews if r["data"]["verdict"] != "matched"}
            progress[cid] = dict(authors=len({r["owner"] for r in visible}), reviews=len(reviews),
                                 strategies=sum(r["kind"] == "strategy" for r in visible),
                                 reproduced=len(matches - flags), disputed=len(flags),
                                 examples=len({(r["parent"], digest(r["data"]["evidence"])) for r in visible
                                               if r["kind"] == "example"}))
        return dict(me=me, records=list(records.values()), progress=progress, has_reviewer=has_reviewer,
                    quota=usage, github=self.secure, worker_ready=ready)

    def submit(self, token, body):
        cid, kind = body["cid"], body["kind"]
        parent, prior = body.get("parent"), body.get("prior")
        c.require(cid in c.TASKS and kind in ("strategy", "review", "example"))
        with self.db(write=True) as db:
            who = self.user(db, token)
            require_role(who)
            name = who["name"]
            if quota(db, name)["posts"] >= DAILY_POSTS:
                raise LimitExceeded("过去 24 小时的贡献次数已用完，请稍后再提交。")
            c.require(body.get("as_user", name) == name, "当前账号已切换，请刷新后重试。")
            data = {"note": public_text(body["note"])}
            if prior is not None:
                c.require(type(prior) is int)
                old = fetch(db, prior)
                c.require(old["cid"] == cid and old["kind"] == kind and old["parent"] == parent and
                          ((old["owner"] == name and old["status"] in ("returned", "failed"))
                           or (kind == "strategy" and old["status"] == "public")), "无法关联此版本。")
            if kind == "strategy":
                c.require(parent is None)
                strategy = dict(studio._strategy(dict(kind=body["language"], source=body["source"])),
                                name=public_text(body["name"], 80))
                check_secrets(strategy["source"])
                if c.TASKS[cid]["domain"] == "selector":
                    c.require(strategy["kind"] == "python", "代码核验只支持受限 Python。")
                    selector.parse(strategy["source"])
                elif strategy["kind"] == "python":
                    plugins.parse(strategy["source"])
                data["strategy"] = strategy
            else:
                c.require(type(parent) is int)
                origin = fetch(db, parent)
                c.require(origin["kind"] == "strategy" and origin["status"] == "public" and
                          origin["cid"] == cid, "需要同一挑战下已公开的策略。")
                if kind == "review":
                    c.require(origin["owner"] != name, "不能独立复验自己的投稿。")
                    duplicate = db.execute("""SELECT id FROM posts WHERE kind='review' AND owner=? AND parent=?
                                           AND status NOT IN ('returned','failed')""", (name, parent)).fetchone()
                    c.require(not duplicate, "你已发起过这条策略的复验。")
                else:
                    e = next((x for x in origin["data"]["losses"] if digest(x) == body["evidence"]), None)
                    c.require(e, "原始对照无法支持这个反例。")
                    data["evidence"] = e
            duplicate = db.execute("""SELECT id FROM posts WHERE owner=? AND cid=? AND parent IS ?
                                   AND kind=? AND data=? AND status IN ('pending','queued','running')""",
                                   (name, cid, parent, kind, canonical(data))).fetchone()
            c.require(not duplicate, "这条记录已在等待审核。")
            if kind == "review":
                reserve(db, name)
            key = db.execute("""INSERT INTO posts(cid,kind,owner,parent,prior,data,created)
                                VALUES (?,?,?,?,?,?,?)""",
                             (cid, kind, name, parent, prior, canonical(data), time.time())).lastrowid
            event(db, key, name, "queued" if kind == "review" else "pending")
            return key

    def moderate(self, token, key, decision, reason, as_user=None):
        c.require(type(key) is int and decision in ("approve", "return"))
        reason = public_text(reason)
        with self.db(write=True) as db:
            me = self.user(db, token)
            require_role(me and me["reviewer"])
            c.require(as_user is None or as_user == me["name"], "当前账号已切换，请刷新后重试。")
            row = fetch(db, key)
            require_role(row["owner"] != me["name"])
            if row["parent"]:
                require_role(fetch(db, row["parent"])["owner"] != me["name"])
            c.require(row["status"] == "pending", "状态已更新，请刷新列表。")
            status = "queued" if row["kind"] == "strategy" else "public"
            if status == "queued" and decision == "approve":
                reserve(db, row["owner"])
            event(db, key, me["name"], status if decision == "approve" else "returned", reason)
            return status == "queued" and decision == "approve"

    def package(self, key):
        with self.db() as db:
            record = fetch(db, key)
            c.require(record["status"] == "public" and record["kind"] == "strategy")
            rows = db.execute("SELECT * FROM posts WHERE parent=? AND status='public' ORDER BY id", (key,))
            items = [record["data"]["item"]]
            for row in rows:
                data = json.loads(row["data"])
                if row["kind"] == "review":
                    item = data["item"]
                else:
                    item = c.entry("example", row["owner"], row["cid"], ref=items[0]["id"],
                                   note=data["note"], evidence=data["evidence"])
                if item not in items:
                    items.append(item)
        bundle = dict(format=c.FORMAT, items=items, checksum=digest(items))
        c.require(len(canonical(bundle).encode()) <= 1950000, "贡献包超出本机导入上限。")
        return bundle
