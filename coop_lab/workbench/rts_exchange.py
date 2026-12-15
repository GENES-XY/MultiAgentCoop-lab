"""Verified historical RTS panel. No game or model calls while replaying."""
import csv
import json
import shutil
import time
import uuid
from itertools import groupby
from pathlib import Path

from coop_lab import plugins
from coop_lab.runner import save_json
from pilot.config import canonical, digest
from .catalog import sha
from .scenarios import RTS_ROUTES, DEV_MAPS, integer, replay_seed
from .shop_exchange import registered
from .state import workbench_hash

TIMINGS = ("always", "loss", "periodic", "silent")
EXAMPLE = '''def organize(packet):
    ids = []
    for item in packet["evidence"]:
        if item["won"]:
            ids.append(item["id"])
    return {"instruction": "", "evidence_ids": ids}
'''


def import_panel(root, source):
    from rts_lab.warzone import native
    source = Path(source).resolve()
    folder = Path(root) / "workbench" / "rts-panels"
    folder.mkdir(parents=True, exist_ok=True)
    cases = {c["id"]: c for c in json.loads((source/"protocol.json").read_text("utf8"))["cases"]}
    rows = []
    with (source/"games.csv").open(encoding="utf-8-sig") as stream:
        for entry in csv.DictReader(stream):
            c = cases[entry["game"]]
            route = c["routes"][0]
            if (c["map"] not in DEV_MAPS or route not in RTS_ROUTES or
                    c["routes"][1:] != ["hover", "turtle"] or
                    any(p["low"] != "keep" or p["high"] != "keep" for p in c["policies"])):
                raise ValueError("非固定路线开发对局")
            files = {}
            for kind, field in (("log", "terminal_log"), ("wzrp", "replay")):
                path = (source / entry[field]).resolve(strict=True)
                if not path.is_relative_to(source) or path.suffix != "." + kind or sha(path) != entry[("replay" if kind=="wzrp" else kind)+"_sha256"]:
                    raise ValueError("原始记录校验失败")
                dest = folder / (sha(path)+"."+kind)
                if not dest.exists():
                    shutil.copyfile(path, dest)
                if sha(dest) != dest.stem:
                    raise ValueError("归档内容已变化")
                files[kind] = dest.name
            result = native.parse_log(folder/files["log"], c)
            seed = replay_seed(folder/files["wzrp"])
            if seed != int(entry["seed"]) or (result["winner"] == 1) != bool(int(entry["focal_win"])):
                raise ValueError("对局回执不一致")
            rows.append(dict(game=c["id"], map=c["map"], base=c["base"], rotation=c["rotation"],
                             rep=c["replicate"], route=route, minutes=c["limit_minutes"], seed=seed,
                             winner=result["winner"], timeout=result["timeout"], files=files))
    if len({(r["map"], r["minutes"]) for r in rows}) != 1 or len({r["files"]["log"] for r in rows}) != len(rows):
        raise ValueError("需要同地图、同上限且不重复的对局")
    def order(r):
        return r["rep"], r["rotation"], r["base"]
    rounds = []
    for _, group in groupby(sorted(rows, key=order), order):
        games = list(group)
        if len(games) != 3 or {r["route"] for r in games} != set(RTS_ROUTES):
            raise ValueError("每个条件需要三条路线")
        rounds.append({r["route"]: r for r in games})
    if len(rounds) < 2:
        raise ValueError("至少需要两轮")
    save_json(folder / (digest(rounds)+".json"), rounds)
    return digest(rounds)


def panels(state):
    for path in sorted((state.directory/"rts-panels").glob("*.json")):
        data = json.loads(path.read_text("utf8"))
        yield dict(id=path.stem, rounds=len(data), map=data[0]["generic"]["map"])


def read_panel(state, key):
    if not isinstance(key, str) or len(key)!=64 or not all(c in "0123456789abcdef" for c in key):
        raise ValueError("请选择已导入的对局")
    data = json.loads((state.directory/"rts-panels"/(key+".json")).read_text("utf8"))
    if digest(data) != key:
        raise ValueError("对局面板已变化")
    return data


def artifact(state, job, number, route, kind):
    spec = state.job(job)["spec"]
    if spec["scenario"] not in ("rts-exchange","rts-agent") or kind not in ("wzrp","log") or not 1 <= number <= spec["rounds"]:
        raise ValueError("无效回放")
    name = read_panel(state,spec["panel"])[number-1][route]["files"][kind]
    folder = (state.directory/"rts-panels").resolve()
    path = (folder/name).resolve(strict=True)
    if path.parent != folder or sha(path)+"."+kind != name:
        raise ValueError("回放文件校验失败")
    return path


def freeze(state, body):
    data = read_panel(state, body["panel"])
    n = integer(body, "rounds", len(data), 2, len(data))
    timing, start = body["timing"], body["start"]
    if timing not in TIMINGS[:-1] or start not in RTS_ROUTES:
        raise ValueError("请选择有效时机与路线")
    spec = dict(scenario="rts-exchange", suite="native", live=False, panel=body["panel"],
                rounds=n, timing=timing, start=start, memory=integer(body,"memory",4,1,16),
                strategies=registered(state.root,body["strategy"]), workbench_hash=workbench_hash(),
                units=[], estimate=dict(episodes=n*4, api_cny=0))
    return state.save_spec("wb-rts-"+uuid.uuid4().hex[:16],spec)


def replay(rounds, spec, boundary):
    groups = {}
    for arm, timing in (("silent","silent"), ("always","always"), ("custom",spec["timing"]), ("best","always")):
        history, memory, trace = [], [], []
        route = spec["start"]
        for i, games in enumerate(rounds):
            boundary("execute")
            current = games[route]
            won = current["winner"] == 1
            own = dict(round=i+1, route=route, base=current["base"], rotation=current["rotation"],
                       won=won, timeout=current["timeout"])
            history.append(own)
            peers = [dict(own, id=f"{i+1}-{r}", route=r, won=g["winner"]==1, timeout=g["timeout"])
                     for r,g in games.items() if r != route]
            last = i+1 == len(rounds)
            send = not last and (timing=="always" or timing=="loss" and not won and not current["timeout"]
                                 or timing=="periodic" and (i+1)%2==0)
            message = []
            next_route = route
            reason = "末轮结束" if last else "没有匹配的获胜记录，沿用当前路线"
            memory = [x for x in memory if i+1-x["round"] < spec["memory"]]
            if not last:
                target = rounds[i+1]["generic"]
                context = {k:target[k] for k in ("map","base","rotation")}
                if send:
                    if arm=="best":
                        message = sorted(peers,key=lambda x:not x["won"])[:1]
                    else:
                        packet = dict(evidence=peers, own=history[-spec["memory"]:], memory=memory, next=context)
                        ids = plugins.run_plugin(spec["strategies"]["source"],packet)["evidence_ids"]
                        message = [x for x in peers if x["id"] in ids[:1]]
                memory.extend(message)
                # The receiver sees only its own outcomes and actually delivered records.
                records = history[-spec["memory"]:]+memory
                matching = [x for x in records if x["base"]==context["base"] and not x["timeout"]]
                latest = {x["route"]: x for x in sorted(matching,key=lambda x:x["round"])}
                wins = [x for x in latest.values() if x["won"]]
                if wins:
                    chosen = max(wins,key=lambda x:(x["round"],x["route"]==route))
                    next_route = chosen["route"]
                    reason = f"同类开局下，第{chosen['round']}轮的"+("同伴" if "id" in chosen else "自身")+"获胜记录优先"
            trace.append(dict(**own, game=current["game"], seed=current["seed"], winner=current["winner"],
                              peers=peers, trigger=send, message=message, memory=list(memory), next=None if last else next_route,
                              reason=reason, bytes=len(canonical(message).encode()) if message else 0))
            route = next_route
        groups[arm] = dict(trace=trace, wins=sum(x["won"] for x in trace), timeouts=sum(x["timeout"] for x in trace),
                           sends=sum(bool(x["message"]) for x in trace), bytes=sum(x["bytes"] for x in trace))
    return dict(groups=groups, api_cny=0, panel=spec["panel"], strategy=spec["strategies"]["name"],
                timing=spec["timing"], memory=spec["memory"], rounds=len(rounds))


def execute(state, job, boundary, owned):
    spec = job["spec"]
    if spec["live"] or spec["workbench_hash"] != workbench_hash():
        raise ValueError("请重新冻结离线实验")
    data = read_panel(state,spec["panel"])[:spec["rounds"]]
    for number, games in enumerate(data, 1):
        boundary("precheck")
        for route in games:
            for kind in ("log", "wzrp"):
                artifact(state,job["id"],number,route,kind)
    report = replay(data,spec,boundary)
    save_json(state.directory/"jobs"/job["id"]/"report.json", report)
    owned(execution_status="succeeded",phase="report",coverage="complete",quality_status="pass",lease_until=time.time())


if __name__ == "__main__":
    import sys
    print(import_panel(sys.argv[1], sys.argv[2]))
