"""Post-match decisions over historical or newly executed three-route panels."""
import json
import sqlite3
import time
import uuid
from pathlib import Path

from cli_handoff.caller import Caller
from cli_handoff.protocol import load_config
from coop_lab import plugins, protocol
from coop_lab.runner import save_json
from pilot.config import canonical, digest
from pilot.store import Store
from . import scenarios, rts_exchange
from .shop_exchange import registered
from .state import workbench_hash

MEMORY = '''def organize(packet):
    ids = []
    for record in packet["evidence"]:
        if record["won"]:
            ids.append(record["id"])
    return {"instruction": "", "evidence_ids": ids}
'''


def freeze(state, body):
    mode = body["mode"]
    live = body.get("receiver") == "live"
    if mode not in ("history", "dynamic") or body.get("receiver") not in ("live", "fixture"):
        raise ValueError("请选择对局来源与接收者")
    config = protocol.default_config()
    if live:
        path = state.directory/"rts-live.yaml"
        if not path.is_file():
            raise ValueError("请管理员先配置 workbench/rts-live.yaml，网页只冻结，不会付费启动")
        config = load_config(path)
        if not config["pricing_verified"]:
            raise ValueError("模型价格未核验")
    panel = body.get("panel") if mode=="history" else None
    limit = len(rts_exchange.read_panel(state,panel)) if panel else 8
    n = scenarios.integer(body,"rounds",2,2,limit)
    settings = None
    if mode=="dynamic":
        settings = scenarios.preview(dict(scenario="rts",exe=body["exe"],mp=body["mp"],
                                          map=body["map"],bases=[body["base"]],minutes=body["minutes"]))["settings"]
    elif not panel:
        raise ValueError("请选择历史对局")
    if body["start"] not in scenarios.RTS_ROUTES or body["timing"] not in rts_exchange.TIMINGS[:-1]:
        raise ValueError("初始路线或时机无效")
    spec = dict(scenario="rts-agent", suite="native", live=live, config=config, settings=settings,
                panel=panel, rounds=n, start=body["start"],timing=body["timing"],
                memory=scenarios.integer(body,"memory",4,1,16),
                intervention=scenarios.integer(body,"intervention",1,1,n-1),
                sender=registered(state.root,body["strategy"]),
                updater=registered(state.root,body["updater"]) if body.get("updater") else None,
                code=workbench_hash(),adapter=scenarios.adapter_hash("rts"),plugin=sha_plugin(),
                units=[],estimate=dict(episodes=3*n, native_games=3*n if settings else 0,
                    logical_calls_max=3*(n-1),api_cny=None if live else 0,hard_cap_cny=config["budget"]["hard_cny"]))
    return state.save_spec("wb-agent-"+uuid.uuid4().hex[:16],spec)


def sha_plugin():
    return digest(Path(plugins.__file__).read_text(encoding="utf8"))


def fixture(payload, context):
    packet=json.loads(payload["messages"][1]["content"])
    wins=[x for x in packet["own"]+packet["memory"] if x["won"] and x["base"]==packet["next"]["base"]]
    chosen=max(wins,key=lambda x:x["round"]) if wins else None
    value=dict(route=chosen["route"] if chosen else packet["current"],
               reason=f"采用第{chosen['round']}轮同类开局的获胜记录" if chosen else "缺少同类开局胜例，保持原路线")
    return {"choices":[{"message":{"content":canonical(value)},"finish_reason":"stop"}],
            "usage":{"prompt_tokens":len(canonical(payload).encode())//3+1,"completion_tokens":40}}


def update(strategy, records, own, target):
    if not strategy:
        return records
    ids=plugins.run_plugin(strategy["source"],dict(evidence=records,own=own,next=target))["evidence_ids"]
    by_id={x["id"]:x for x in records}
    return [by_id[key] for key in dict.fromkeys(ids)]


def context(spec, panel, i):
    if panel:
        game=panel[i]["generic"]
        return {k:game[k] for k in ("map","base","rotation")}
    settings=spec["settings"]
    return dict(map=settings["map"],base=settings["bases"][0],rotation=i%4)


def source_report(state, key):
    job=state.job(key)
    spec=job["spec"]
    if spec.get("scenario")!="rts-agent" or job["execution_status"]!="succeeded":
        raise ValueError("仅支持已完成的自主决策作业")
    root=state.directory/"jobs"/key
    report=json.loads((root/"report.json").read_text("utf8"))
    with sqlite3.connect((root/"run.sqlite").as_uri()+"?mode=ro",uri=True) as db:
        def records(kind):
            return {k:json.loads(v) for k,v in db.execute("SELECT key,body FROM records WHERE kind=?",(kind,))}
        if records("meta").get("spec")!=spec or records("games")!=report["games"]:
            raise ValueError("原作业配置或对局记录不一致")
        trace=records("trace")
        for arm,rows in report["branches"].items():
            if len(rows)!=spec["rounds"] or any(trace.get(f"{arm}-{i}")!=row for i,row in enumerate(rows,1)):
                raise ValueError("轨迹与原始记录不一致")
    return spec,report


def fork(state,body):
    parent=body["parent"]
    spec,report=source_report(state,parent)
    arm=body["branch"]
    cut=scenarios.integer(body,"round",0,1,spec["rounds"]-1)
    if arm not in report["branches"] or arm=="reference":
        raise ValueError("请选择原始作业中的轨迹或重跑分支")
    checkpoint=report["branches"][arm][cut-1]
    replacement=body["replacement"]
    if replacement not in ["none","same",*[x["id"] for x in checkpoint["peers"]]]:
        raise ValueError("只能使用该轮真实可见的同伴记录")
    overrides=dict(spec.get("fork",{}).get("overrides",{}))
    if replacement!="same":
        overrides[str(cut)]=replacement
    if spec["plugin"]!=sha_plugin() or spec["adapter"]!=scenarios.adapter_hash("rts"):
        raise ValueError("执行器版本已变化")
    spec=dict(spec,code=workbench_hash(),fork=dict(parent=parent,branch=arm,cut=cut,overrides=overrides,
              replacement=replacement,source_hash=digest(report),source_job=spec.get("fork",{}).get("source_job",parent),
              policy=spec.get("fork",{}).get("policy",arm),checkpoint_hash=digest(checkpoint)),
              estimate=dict(episodes=spec["rounds"]-cut,native_games=0,api_cny=0))
    mode=body.get("receiver","fixture")
    if mode not in ("live","fixture") or (spec["live"] and mode!="live"):
        raise ValueError("真实模型来源须选择真实模型重新冻结")
    if mode=="live":
        cfg=load_config(state.directory/"rts-live.yaml")
        if not cfg["pricing_verified"] or (spec["live"] and cfg!=spec["config"]):
            raise ValueError("请核验价格并保持原模型配置")
        spec.update(live=True,config=cfg)
        spec["estimate"].update(api_cny=None,hard_cap_cny=cfg["budget"]["hard_cny"],logical_calls_max=2*(spec["rounds"]-cut))
    return state.save_spec("wb-agent-"+uuid.uuid4().hex[:16],spec)


def compare(old,new,cut):
    changes=[]
    for a,b in zip(old[cut-1:],new[cut-1:]):
        changes.append(dict(round=a["own"]["round"],message=a["message"]!=b["message"],
                            memory=a["memory"]!=b["memory"],decision=a["next"]!=b["next"],
                            route=a["own"]["route"]!=b["own"]["route"],
                            wins=int(b["own"]["won"])-int(a["own"]["won"]),
                            bytes=b["bytes"]-a["bytes"]))
    return dict(changes=changes,first_route=next((x["round"] for x in changes if x["route"]),None),
                wins=sum(x["wins"] for x in changes),bytes=sum(x["bytes"] for x in changes))


def run(spec, store, caller, panel, play, boundary, reference=None):
    forked=spec.get("fork")
    branches={"reference":[], "fork":[]} if forked else {"original":[], "silent":[], "remove":[]}
    for i in range(spec["rounds"]):
        n=i+1
        ctx=context(spec,panel,i)
        choices={k:rows[-1]["next"] if rows else spec["start"] for k,rows in branches.items()}
        store.put_once("locked",str(n),choices)
        games={}
        for route in dict.fromkeys([*choices.values(),*scenarios.RTS_ROUTES]):
            boundary("execute")
            key=f"{n}-{route}"
            g=store.get("games",key)
            if g is None:
                g=panel[i][route] if panel else play(key,ctx,route)
                store.put_once("games",key,g)
            games[route]=g
        def record(route):
            g=games[route]
            return dict(ctx,id=f"{n}-{route}",round=n,route=route,won=g["winner"]==1,timeout=g["timeout"])
        for arm,rows in branches.items():
            key=f"{arm}-{n}"
            cached=store.get("trace",key)
            if cached is not None:
                rows.append(cached)
                continue
            policy=forked["policy"] if forked else arm
            if forked and ((arm=="reference" and not spec.get("live")) or n<forked["cut"]):
                row=reference[i]
            elif arm=="remove" and n<spec["intervention"]:
                row=branches["original"][-1]
            else:
                route=choices[arm]
                current=record(route)
                own=([x["own"] for x in rows]+[current])[-spec["memory"]:]
                before=[x for x in (rows[-1]["memory"] if rows else []) if n-x["round"]<spec["memory"]]
                peers=[record(r) for r in scenarios.RTS_ROUTES if r!=route]
                target=context(spec,panel,i+1) if n<spec["rounds"] else None
                trigger=bool(target and policy!="silent" and (spec["timing"]=="always" or
                        spec["timing"]=="periodic" and n%2==0 or
                        spec["timing"]=="loss" and not current["won"] and not current["timeout"]))
                proposal=[]
                if trigger:
                    packet=dict(evidence=peers,own=own,memory=before,next=target)
                    ids=plugins.run_plugin(spec["sender"]["source"],packet)["evidence_ids"]
                    proposal=[x for x in peers if x["id"] in ids[:1]]
                removed=policy=="remove" and n==spec["intervention"] and bool(proposal)
                message=[] if removed else proposal
                if forked and n==forked["cut"]:
                    old=reference[i]
                    if current!=old["own"] or before!=old["before"] or peers!=old["peers"]:
                        raise ValueError("检查点恢复失败")
                    trigger,proposal=old["trigger"],old["proposal"]
                    choice="same" if arm=="reference" else forked["replacement"]
                    message=old["message"] if choice=="same" else [x for x in peers if x["id"]==choice]
                    removed=bool(old["message"] and not message)
                elif forked and str(n) in forked.get("overrides",{}):
                    choice=forked["overrides"][str(n)]
                    message=[x for x in peers if x["id"]==choice]
                    if choice!="none" and not message:
                        raise ValueError("后续干预的同伴记录已不可见，请从根作业重新分支")
                    removed=bool(proposal and not message)
                memory=update(spec["updater"],before+message,own,target) if target else before
                row=dict(own=current,peers=peers,trigger=trigger,proposal=proposal,message=message,
                         removed=removed,before=before,memory=memory,bytes=len(canonical(message).encode()) if message else 0,
                         next=None,reason="对局结束",valid=True,receipt=None)
                if target:
                    public=dict(current=route,own=own,memory=memory,next=target)
                    row["input"]=public
                    # Couple identical receiver inputs to avoid attributing sampling noise to removal.
                    original=branches["reference"][-1] if arm=="fork" else branches["original"][-1] if arm=="remove" else None
                    if original and public==original["input"]:
                        row.update({k:original[k] for k in ("valid","receipt","reason","next")})
                        row["shared_decision"]=True
                    else:
                        boundary("decide")
                        msgs=[dict(role="system",content="独立选择下一局打法。可保留原路线。只依据自身记录、保留的同伴记录和下局条件。返回 JSON，route 取 generic（通用）、hover（机动）、turtle（防守），reason 为简短公开依据。"),
                              dict(role="user",content=canonical(public))]
                        ans=caller.ask(dict(arm=arm,round=n,role="receiver"),"receiver",msgs,"decide","receive")
                        v=ans["value"]
                        valid=v.get("route") in scenarios.RTS_ROUTES and isinstance(v.get("reason"),str) and bool(v["reason"].strip())
                        row.update(next=v["route"] if valid else route,reason=v["reason"] if valid else "输出无效，保留原路线",
                                   valid=valid,receipt=ans["request_key"])
            store.put_once("trace",key,row)
            rows.append(row)
    return branches


def execute(state,job,boundary,owned):
    from rts_lab.warzone import native
    spec=job["spec"]
    if (spec["code"],spec["adapter"],spec["plugin"])!=(workbench_hash(),scenarios.adapter_hash("rts"),sha_plugin()):
        raise ValueError("冻结代码已变化")
    root=state.directory/"jobs"/job["id"]
    store=Store(root/"run.sqlite",spec["config"]["budget"])
    store.put_once("meta","spec",spec)
    store.recover_pending()
    panel=reference=None
    forked=spec.get("fork")
    if forked:
        _,source=source_report(state,forked["parent"])
        if digest(source)!=forked["source_hash"]:
            raise ValueError("原实验记录已变化")
        reference=source["branches"][forked["branch"]]
        for key,game in source["games"].items():
            number,route=key.split("-")
            for kind in ("log","wzrp"):
                artifact(state,forked["source_job"],int(number),route,kind)
            store.put_once("games",key,game)
        if spec["panel"]:
            panel=rts_exchange.read_panel(state,spec["panel"])
    elif spec["panel"]:
        panel=rts_exchange.read_panel(state,spec["panel"])
        for i, games in enumerate(panel[:spec["rounds"]],1):
            for route in games:
                for kind in ("log","wzrp"):
                    rts_exchange.artifact(state,job["id"],i,route,kind)
    else:
        engine=spec["settings"]["engine"]
        paths=engine["paths"]
        if scenarios.engine_check(paths["exe"],paths["mp"])!=engine:
            raise ValueError("原生引擎已变更")
        exe,mod,audit=native.install(paths["exe"],paths["mp"],root)
        store.put_once("engine","audit",audit)
    def play(key,ctx,route):
        if forked:
            raise ValueError("原实验对局不完整")
        case=dict(ctx,id="dynamic-"+key,routes=[route,"hover","turtle"],replicate=1,
                  limit_minutes=spec["settings"]["minutes"])
        store.put_once("cases",key,case)
        state.event(job["id"],"game_start",case)
        result=scenarios.game_trial(root,dict(case=case),(exe,mod))
        state.event(job["id"],"game_end",dict(game=key,winner=result["winner"]))
        return result
    caller=Caller(spec["config"],store,live=spec["live"],transport=None if spec["live"] else fixture)
    rows=run(spec,store,caller,panel,play,boundary,reference)
    games=store.records("games")
    if not panel and not forked:
        for key,game in games.items():
            scenarios.finish_rts(root,store.get("cases",key),game)
    calls=[]
    for c in store.calls():
        receipt={k:c[k] for k in ("request_key","charge","usage_known","status")}
        receipt["usage"]=json.loads(c["response"]).get("usage") if c["response"] else None
        calls.append(receipt)
    report=dict(branches=rows,games=games,calls=calls,live=spec["live"],dynamic=not panel,
                api_cny=sum(x["charge"] for x in calls) if spec["live"] else 0,
                intervention=spec["intervention"],sender=spec["sender"]["name"],
                updater=spec["updater"]["name"] if spec["updater"] else "滚动保留")
    if forked:
        report.update(fork=forked,comparison=compare(rows["reference"],rows["fork"],forked["cut"]))
    save_json(root/"report.json",report)
    valid=all(x["valid"] for group in rows.values() for x in group)
    owned(execution_status="succeeded",phase="report",coverage="complete",
          quality_status="pass" if valid else "needs_review",lease_until=time.time())


def artifact(state,job,number,route,kind):
    spec=state.job(job)["spec"]
    if spec["scenario"]!="rts-agent" or kind not in ("log","wzrp") or not 1<=number<=spec["rounds"] or route not in scenarios.RTS_ROUTES:
        raise ValueError("无效回放")
    if spec.get("fork"):
        return artifact(state,spec["fork"]["source_job"],number,route,kind)
    if spec["panel"]:
        return rts_exchange.artifact(state,job,number,route,kind)
    root=state.directory/"jobs"/job
    with sqlite3.connect((root/"run.sqlite").as_uri()+"?mode=ro",uri=True) as db:
        record=db.execute("SELECT body FROM records WHERE kind='games' AND key=?",(f"{number}-{route}",)).fetchone()
    g=json.loads(record[0]) if record else None
    if not g:
        raise ValueError("对局未完成")
    field="replay" if kind=="wzrp" else "log"
    path=(root/g[field]).resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or scenarios.sha(path)!=g[field+"_sha256"]:
        raise ValueError("文件校验失败")
    return path
