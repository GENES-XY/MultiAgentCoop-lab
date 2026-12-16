"""Run one approved strategy or one fresh reproduction, always with the offline protocol."""
import json
import os
import subprocess
import sys
from pathlib import Path

from coop_lab.workbench import community as c, selector, studio
from coop_lab.workbench.state import State
from coop_lab.workbench.worker import run_worker
from pilot.config import canonical, digest
from .model import event, fetch
from . import sandbox


def witnesses(state, job, losses):
    """Record the two outcomes from the same frozen case, never from the author."""
    if job["spec"]["domain"] == "selector":
        tasks = {t["key"]: t for t in selector._load()[0]["cases"]}
        rule = selector.parse(job["spec"]["sender"]["source"])
        def pair(e):
            task = tasks[e["key"]]
            visible = selector._splits(len(task["inputs"]))[e["slot"]]
            rows = selector._replay(task, e["slot"], visible, rule)["outcomes"]
            return [next(o for o in rows if o["id"] == e[k]) for k in ("actual", "better")]
    else:
        rows = {r["case"]: r["arms"] for r in c.report_for(state, job)["rows"]}
        def pair(e):
            return [{k: rows[e["key"]][arm][k] for k in ("action", "score", "message", "message_units")}
                    for arm in ("full/plugin", e["against"])]
    return {digest(e): pair(e) for e in losses}


def evaluate(root, post, original=None):
    state = State(root)
    task = c.TASKS[post["cid"]]
    if original:
        c.store(state, [original])
        job = c.prepare(state, dict(ref=original["id"], author=post["owner"]))
    else:
        sample = task["examples"][0]
        probe = sample if task["domain"] == "selector" else dict(sample=sample)
        version = studio.save_version(state, dict(post["data"]["strategy"], domain=task["domain"],
                                                  challenge=post["cid"], **probe))
        job = c.prepare(state, dict(version=version["id"]))
    c.require(job["spec"]["live"] is False)
    state.control(job["id"], "start")
    run_worker(state.root, once=True, target=job["id"])
    c.require(c.eligible(state.job(job["id"])), "离线任务未完整运行。")
    if original:
        checked = next(row for row in c.board(state)["items"] if row["job"] == job["id"])
        return dict(item=checked["item"], verdict=checked["verdict"])
    item = c.submit(state, dict(job=job["id"], author=post["owner"], note=post["data"]["note"]))
    losses = c.losses(state, item["id"])
    return dict(item=item, losses=losses, proofs=witnesses(state, state.job(job["id"]), losses))


def isolated(folder, image, post, original, log):
    raw = sandbox.invoke(image, canonical([post, original]).encode(), log)
    line, _, archive = raw.partition(b"\n")
    c.require(archive.startswith(b"PK\x03\x04") and len(line) <= 1000000)
    result = json.loads(line)
    item = result["item"]
    c.validate(item, original)
    c.require(item["author"] == post["owner"] and item["challenge"] == post["cid"]
              and item["kind"] == post["kind"])
    if original:
        result = dict(item=item, verdict=c.verdict(original["result"], item["result"]))
    else:
        c.require(item["strategy"] == post["data"]["strategy"] and item["note"] == post["data"]["note"])
        losses, proofs = result["losses"], result["proofs"]
        c.require(isinstance(losses, list) and len(losses) <= 622 and set(proofs) == {digest(e) for e in losses})
        for e in losses:
            c.validate(c.entry("example", post["owner"], post["cid"], ref=item["id"], note="核对", evidence=e), item)
            c.require(len(proofs[digest(e)]) == 2)
        result = dict(item=item, losses=losses, proofs=proofs)
    (folder/"records.zip").write_bytes(archive)
    (folder/"receipt.json").write_bytes(canonical(dict(image=image, result=result)).encode())
    return result


def execute(hub, key, *, image=None):
    c.require(hub.secure == bool(image), "执行器与数据目录的隔离模式不一致。")
    with hub.db(write=True) as db:
        post = fetch(db, key)
        if post["status"] != "queued":
            return
        original = fetch(db, post["parent"])["data"]["item"] if post["parent"] else None
        event(db, key, None, "running")
    folder = hub.root / "runs" / str(key)
    env = {k: v for k, v in os.environ.items() if k.upper() in
           {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL"}}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "run.log").open("ab") as log:
            if hub.secure:
                result = isolated(folder, image, post, original, log)
            else:
                child = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "coop_lab.hub.runner", str(folder)],
                                       cwd=Path(__file__).resolve().parents[2], env=env, timeout=240, check=True,
                                       input=canonical([post, original]).encode(), stderr=log, stdout=subprocess.PIPE)
                result = json.loads(child.stdout)
    except (OSError, ValueError, subprocess.SubprocessError, RuntimeError, TypeError, KeyError, AttributeError) as exc:
        with hub.db(write=True) as db:
            event(db, key, None, "failed", f"评测未完成（{type(exc).__name__}），维护者可查看任务日志。")
        return False
    with hub.db(write=True) as db:
        db.execute("UPDATE posts SET data=? WHERE id=?", (canonical(dict(post["data"], **result)), key))
        event(db, key, None, "pending" if original else "public")
    return True


if __name__ == "__main__":
    print(canonical(evaluate(sys.argv[1], *json.loads(sys.stdin.buffer.read()))))
