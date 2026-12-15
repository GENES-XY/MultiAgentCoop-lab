"""Matched one-step RTS handoff tests. Never feed a later outcome to a model."""
import json
import time
import uuid

from cli_handoff.caller import Caller, TokenCounter
from cli_handoff.protocol import load_config
from coop_lab import plugins, protocol
from coop_lab.runner import save_json
from pilot.config import canonical, digest
from pilot.store import Store
from . import rts_agent as agent, scenarios
from .state import workbench_hash

MASKS = ("full", "no_result", "no_condition")
CAP = 256


def freeze(state, body):
    parent = body["parent"]
    spec, report = agent.source_report(state, parent)
    arm = body["branch"]
    if arm not in report["branches"] or body["receiver"] not in ("fixture", "live"):
        raise ValueError("请选择有效轨迹与接收者")
    live = body["receiver"] == "live"
    cfg = load_config(state.directory/"rts-live.yaml") if live else protocol.default_config()
    if live and (not cfg["pricing_verified"] or not cfg["tokenizer"]["path"]):
        raise ValueError("需核价并配置接收模型分词器")
    repeats = scenarios.integer(body,"repeats",2,1,3)
    count = (spec["rounds"]-1)*repeats
    with TokenCounter(cfg["tokenizer"],live=live) as counter:
        identity = counter.identity
    frozen = dict(scenario="rts-batch", suite="native", units=[], live=live, config=cfg,
                  parent=parent, source_job=spec.get("fork",{}).get("source_job",parent),
                  source_hash=digest(report), branch=arm, repeats=repeats, sender=spec["sender"],
                  code=workbench_hash(), plugin=agent.sha_plugin(), counter=identity, cap=CAP,
                  estimate=dict(episodes=count*7,logical_calls_max=count*13,api_cny=None if live else 0,
                                hard_cap_cny=cfg["budget"]["hard_cny"]))
    return state.save_spec("wb-batch-"+uuid.uuid4().hex[:16],frozen)


def fixture(payload, context):
    packet=json.loads(payload["messages"][1]["content"])
    if "evidence" in packet:
        ids=packet.get("preference",{}).get("evidence_ids",[])
        peers=packet["evidence"]
        pick=next((p for p in peers if p["id"] in ids), max(peers,key=lambda p:bool(p["won"])))
        answer={"text":canonical(pick)}
    else:
        peer=json.loads(packet["message"]) if packet["message"] else {}
        use=peer.get("won") and peer.get("base")==packet["next"]["base"]
        answer=dict(route=peer["route"] if use else packet["current"],
                    reason="同开局胜例" if use else "没有同开局胜例，沿用当前路线")
    return {"choices":[{"message":{"content":canonical(answer)},"finish_reason":"stop"}],
            "usage":{"prompt_tokens":len(canonical(payload).encode())//3+1,"completion_tokens":40}}


def trial(caller,counter,spec,row,n,rep,mask,arm,boundary):
    logical=dict(round=n,replicate=rep,mask=mask,arm=arm)
    public={k:row["input"][k] for k in ("current","own","next")}
    public["memory"]=row["before"]
    msg=""
    audit=dict(**logical,delivery_valid=True,raw_summary=None)
    if arm!="silent":
        peers=[dict(p) for p in row["peers"]]
        for p in peers:
            if mask=="no_result":
                p.update(won=None,timeout=None)
            if mask=="no_condition":
                p.update(base=None,rotation=None)
        packet=dict(public,evidence=peers)
        audit["facts_hash"]=digest(packet)
        if arm=="plugin":
            preference=plugins.run_plugin(spec["sender"]["source"],packet)
            packet["preference"]={k:preference[k] for k in ("instruction","evidence_ids")}
        prompt=("为下一轮独立决策写高质量交接摘要。自由选择结构、比较、建议、反例和适用条件，"
                "优先补充对方未知且能改变选择的证据，说明不确定性。只用所给事实，空值未知。"
                "若有 preference，作为组织建议，不得虚构事实。只返回 JSON，text 为摘要，最多 256 "
                +("个接收模型词元。" if spec["live"] else "个 UTF-8 字节。"))
        boundary("summarize")
        ans=caller.ask(dict(logical,role="send"),"summarizer",
                       [dict(role="system",content=prompt),dict(role="user",content=canonical(packet))],
                       "summarize","summarize")
        raw=ans["value"].get("text")
        valid=isinstance(raw,str) and bool(raw.strip()) and counter.count(raw)<=CAP
        msg=raw if valid else ""
        audit.update(sender_receipt=ans["request_key"],raw_summary=raw,delivery_valid=valid)
    public["message"]=msg
    boundary("decide")
    ans=caller.ask(dict(logical,role="receive"),"receiver",[
        dict(role="system",content="自主决定下局打法。消息仅供参考，可拒绝。只返回 JSON，route 为 generic、hover 或 turtle，reason 为简短公开依据。"),
        dict(role="user",content=canonical(public))],"decide","receive")
    val=ans["value"]
    valid=val.get("route") in scenarios.RTS_ROUTES and isinstance(val.get("reason"),str) and bool(val["reason"].strip())
    return dict(audit,receiver_input=public,message_units=counter.count(msg),receiver_receipt=ans["request_key"],
                decision_valid=valid,route=val["route"] if valid else public["current"],
                reason=val["reason"] if valid else "输出异常，保留原路线")


def comparisons(rows):
    pairs=[]
    for treatment,reference in [("full/plugin","full/free"),("full/free","silent"),("full/plugin","silent")]+[
        ("full/"+arm,mask+"/"+arm) for arm in ("free","plugin") for mask in MASKS[1:]]:
        changes=[]
        for row in rows:
            a,b=(row["arms"][k] for k in (treatment,reference))
            changes.append(dict(round=row["round"],replicate=row["replicate"],
                same_input=a["receiver_input"]==b["receiver_input"],
                changed=a["route"]!=b["route"],gain=int(a["won"])-int(b["won"]),
                timeout=a["timeout"] or b["timeout"],
                invalid=not all(x["delivery_valid"] and x["decision_valid"] for x in (a,b))))
        pairs.append(dict(treatment=treatment,reference=reference,changes=changes,
                          gains=sum(x["gain"]>0 for x in changes),losses=sum(x["gain"]<0 for x in changes),
                          changed=sum(x["changed"] for x in changes),timeouts=sum(x["timeout"] for x in changes),
                          invalid=sum(x["invalid"] for x in changes),
                          unstable=sum(x["same_input"] and x["changed"] for x in changes),
                          clean_delta=sum(x["gain"] for x in changes if not x["invalid"] and not x["timeout"]),
                          clean_count=sum(not x["invalid"] and not x["timeout"] for x in changes)))
    return pairs


def evaluate(spec,source,store,caller,counter,boundary):
    rows=[]
    for n,row in enumerate(source["branches"][spec["branch"]][:-1],1):
        for rep in range(1,spec["repeats"]+1):
            key=f"{n}-{rep}"
            arms=store.get("locked",key)
            if arms is None:
                arms={}
                order=("free","plugin") if (n+rep)%2 else ("plugin","free")
                for mask in MASKS:
                    for arm in order:
                        arms[mask+"/"+arm]=trial(caller,counter,spec,row,n,rep,mask,arm,boundary)
                arms["silent"]=trial(caller,counter,spec,row,n,rep,"silent","silent",boundary)
                store.put_once("locked",key,arms)
            scored={}
            for label,a in arms.items():
                game=f"{n+1}-{a['route']}"
                g=source["games"][game]
                scored[label]=dict(a,game=game,won=g["winner"]==1,timeout=g["timeout"])
            record=dict(round=n,replicate=rep,arms=scored)
            store.put_once("pairs",key,record)
            rows.append(record)
    totals,calls=accounting(rows,store)
    return dict(totals=totals,rows=rows,comparisons=comparisons(rows),calls=calls,live=spec["live"],
                parent=spec["parent"],branch=spec["branch"],repeats=spec["repeats"],cap=CAP,
                api_cny=sum(c["charge"] for c in calls) if spec["live"] else 0)


def accounting(rows,store):
    calls=[]
    owners={a.get(k):label for r in rows for label,a in r["arms"].items()
            for k in ("sender_receipt","receiver_receipt") if a.get(k)}
    for c in store.calls():
        usage=json.loads(c["response"]).get("usage") if c["response"] else None
        calls.append(dict(arm=owners[c["request_key"]],usage=usage,
                          **{k:c[k] for k in ("request_key","stage","charge","status","usage_known")}))
    totals={}
    for label in rows[0]["arms"]:
        group=[c for c in calls if c["arm"]==label]
        totals[label]=dict(attempts=len(group),unknown=sum(not c["usage_known"] for c in group),
            charge=sum(c["charge"] for c in group),units=sum(row["arms"][label]["message_units"] for row in rows),
            tokens=sum((c["usage"] or {}).get(k,0) for c in group for k in ("prompt_tokens","completion_tokens")))
    return totals,calls


def execute(state,job,boundary,owned):
    spec=job["spec"]
    _,source=agent.source_report(state,spec["parent"])
    if spec["code"]!=workbench_hash() or spec["plugin"]!=agent.sha_plugin() or digest(source)!=spec["source_hash"]:
        raise ValueError("冻结版本或原记录已变化")
    for key in source["games"]:
        n,route=key.split("-")
        for kind in ("wzrp","log"):
            agent.artifact(state,spec["source_job"],int(n),route,kind)
    root=state.directory/"jobs"/job["id"]
    store=Store(root/"run.sqlite",spec["config"]["budget"])
    store.put_once("meta","spec",spec)
    store.recover_pending()
    with TokenCounter(spec["config"]["tokenizer"],live=spec["live"]) as counter:
        if counter.identity!=spec["counter"]:
            raise ValueError("词元计数器版本变化")
        caller=Caller(spec["config"],store,live=spec["live"],transport=None if spec["live"] else fixture)
        result=evaluate(spec,source,store,caller,counter,boundary)
    save_json(root/"report.json",result)
    owned(execution_status="succeeded",phase="report",coverage="complete",
          quality_status="needs_review" if any(c["invalid"] for c in result["comparisons"]) else "pass",
          lease_until=time.time())
