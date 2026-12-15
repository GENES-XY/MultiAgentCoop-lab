"""Shared matched-budget development protocol for RTS, scheduling and CLI."""
import json
import random
import re
import sqlite3
import time
import uuid
from pathlib import Path

from cli_handoff.caller import Caller, TokenCounter
from cli_handoff.protocol import load_config
from coop_lab import benchmark, plugins, protocol, workload
from coop_lab.runner import save_json, strategy_specs
from coop_search import shop
from pilot.config import canonical, digest
from pilot.store import Store
from . import rts_agent, rts_batch, scenarios, split_cli
from .catalog import redact
from .state import workbench_hash
from .study_stats import analyze

TASKS = {"rts":"选择下一场的打法，争取独胜。generic 通用，hover 机动，turtle 防守。",
         "shop":"选择排程规则，最小化新工单全部完工时间。short 短工序优先，long 长工序优先，work 剩余工作量，ready 就绪时间。",
         "cli":"选择一项不改变必须输出的优化，或 stop 放弃。达到节时门槛才算成功。"}
UNITS = {"rts":"独胜率百分点","shop":"节省的工期单位","cli":"有效优化率百分点"}


def code():
    return digest([workbench_hash(),rts_agent.sha_plugin(),scenarios.adapter_hash("rts"),
                   *[scenarios.sha(Path(x.__file__)) for x in (benchmark,workload,shop)]])


def freeze(state,body):
    domain=body["domain"]
    if domain not in TASKS or body["receiver"] not in ("fixture","live"):
        raise ValueError("请选择场景与运行模式")
    live=body["receiver"]=="live"
    cfg=load_config(state.directory/"rts-live.yaml") if live else protocol.default_config()
    if live and (any(v["name"].startswith("SET_") for v in cfg["models"].values()) or not cfg["pricing_verified"] or not cfg["tokenizer"]["path"]):
        raise ValueError("请核验价格并配置分词器")
    with TokenCounter(cfg["tokenizer"],live=live) as counter:
        identity=counter.identity
    roots=scenarios.integer(body,"roots",6,1,12)
    repeats=scenarios.integer(body,"repeats",1,1,3)
    count=roots*(3 if domain=="cli" else 1)
    source={}
    if domain=="cli" and body.get("native_cli"):
        import sys
        cfg["benchmark"].update(python=sys.executable,repeats=10,interleave=True,paired_gate=True,no_site=True,phase=True)
        count=4*roots
        source=dict(native_cli=True,paired=True,no_site=True,phase=True,python=sys.version,sha=scenarios.sha(Path(sys.executable)))
    if domain=="cli" and body.get("distributed"):
        if not source.get("native_cli") or body.get("exclusive"):
            raise ValueError("分散证据模式需要原生计时，不能混合旧任务")
        source.update(distributed=True, workload_scale=4)
        count=16*roots
    if domain=="cli" and body.get("exclusive"):
        if not source.get("native_cli"):
            raise ValueError("互斥任务需要原生计时")
        source["exclusive"]=True
    if domain=="rts" and body.get("sample"):
        if live or body.get("multi"):
            raise ValueError("内置历史对局只用于离线规则对照。")
        sample = json.loads(Path(__file__).with_name("rts_sample.json").read_bytes())
        source = dict(sample=sample["job"], hash=digest(sample))
        count = len(sample["cases"])
        roots = len({c["root"] for c in sample["cases"]})
    elif domain=="rts" and body.get("multi"):
        engine=scenarios.engine_check(body["exe"],body["mp"])
        source=dict(minutes=60,maps=list(scenarios.DEV_MAPS),engine=engine,rotations=scenarios.integer(body,"rotations",1,1,4))
        count=len(source["maps"])*source["rotations"]
        if body.get("matrix"):
            source.update(opponents=[["hover","turtle"],["generic","turtle"]],rotations=2)
            count=8
            if body.get("archive"):
                job=state.job(body["archive"])
                prev=job["spec"].get("source",{})
                if (job["execution_status"]!="succeeded" or job["spec"].get("domain")!="rts"
                    or prev.get("rotations")!=1 or any(prev.get(k)!=source[k] for k in ("maps","minutes","engine"))):
                    raise ValueError("需要同版 60 分钟双图单轮原生记录")
                source.update(archive=job["id"],archive_hash=job["spec_hash"])
    elif domain=="rts":
        parent=body["parent"]
        spec,report=rts_agent.source_report(state,parent)
        branch="fork" if spec.get("fork") else "original"
        count=len(report["branches"][branch])-1
        source=dict(parent=parent,branch=branch,hash=digest(report))
    strategy=body.get("strategy","boundary")
    if strategy!="boundary" and not strategy.startswith("user-"):
        raise ValueError("请选择待测策略")
    sender=strategy_specs([strategy],state.root/"strategies")[strategy]
    if strategy=="boundary":
        sender=dict(sender,source="先说明经验的适用条件，再对照动作、实际结果和反例，保留不确定性。")
    frozen=dict(scenario="study",suite="native",domain=domain,source=source,roots=roots,repeats=repeats,
                config=cfg,live=live,code=code(),counter=identity,sender=sender,units=[],cap=rts_batch.CAP,
                estimate=dict(episodes=count*repeats*7,logical_calls_max=count*repeats*13,
                              api_cny=None if live else 0,hard_cap_cny=cfg["budget"]["hard_cny"]))
    if source.get("opponents") or source.get("exclusive"):
        frozen.update(screen=dict(min_gap=10,min_positive=2))
    if body.get("version"):
        v=next((v for v in state.assets("version") if v["id"]==body["version"]),None)
        if not v or v["domain"]!=domain or v["strategy"]!=sender:
            raise ValueError("场景或策略与所选版本不一致。")
        frozen.update(version=v["id"],revision={k:v[k] for k in ("parent","hypothesis","note","receipt")})
    return state.save_spec("wb-study-"+uuid.uuid4().hex[:16],frozen)


def matrix_cases(state,spec,root,store,boundary,installed):
    src=spec["source"]
    prior=src.get("archive")
    if prior and state.job(prior)["spec_hash"]!=src["archive_hash"]:
        raise ValueError("归档配置发生变化")
    panel={}
    for index,opponents in enumerate(src["opponents"]):
        for seat in range(2):
            for i,name in enumerate(src["maps"]):
                ctx=dict(map=name,base="small",rotation=seat)
                games={}
                routes=list(scenarios.RTS_ROUTES)
                random.Random(digest([i,index,seat])).shuffle(routes)
                for route in routes:
                    boundary("execute")
                    gid=f"map{i}-s0-{seat}-{route}" if prior and not index else f"grid{i}-{index}-{seat}-{route}"
                    case=dict(ctx,id=gid,routes=[route,*opponents],replicate=1,limit_minutes=60)
                    store.put_once("cases",gid,case)
                    game=store.get("games",gid)
                    folder=root
                    if prior and not index:
                        folder=state.directory/"jobs"/prior
                        with sqlite3.connect((folder/"run.sqlite").as_uri()+"?mode=ro",uri=True) as db:
                            raw={k:json.loads(v) for k,v in db.execute("SELECT kind,body FROM records WHERE key=? AND kind IN ('cases','games')",(gid,))}
                        if raw.get("cases")!=case:
                            raise ValueError("归档场景不匹配")
                        game=raw["games"]
                    if game is None:
                        game=scenarios.game_trial(root,dict(case=case),installed)
                    games[route]=scenarios.finish_rts(folder,case,game)
                    store.put_once("games",gid,game)
                panel[i,index,seat]=(dict(ctx,opponents=opponents),games)
    for (i,index,seat),(target,games) in panel.items():
        old,previous=panel[1-i,index,seat]
        def result(a):
            g=previous[a]
            return dict(won=g["winner"]==1 and not g["timeout"],timeout=g["timeout"])
        yield dict(id=f"grid{i}-{index}-{seat}",root=target["map"],target=target,
                   memory=[],default="generic",actions=list(scenarios.RTS_ROUTES),audit=games,
                   own=[dict(action="generic",condition=old,result=result("generic"))],
                   peers=[(a,old,result(a)) for a in scenarios.RTS_ROUTES if a!="generic"])


def native_maps(spec,root,store,boundary,state=None):
    from rts_lab.warzone import native
    src=spec["source"]
    paths=src["engine"]["paths"]
    if scenarios.engine_check(paths["exe"],paths["mp"])!=src["engine"]:
        raise ValueError("引擎版本变化")
    exe,mod,receipt=native.install(paths["exe"],paths["mp"],root)
    store.put_once("engine","receipt",receipt)
    if src.get("opponents"):
        yield from matrix_cases(state,spec,root,store,boundary,(exe,mod))
        return
    for i,name in enumerate(src["maps"]):
        for rotation in range(src["rotations"]):
            key=f"map{i}-s{rotation}"
            old,target=[dict(map=name,base="small",rotation=(rotation+j)%4) for j in range(2)]
            games=[{},{}]
            for j,ctx in enumerate((old,target)):
                routes=list(scenarios.RTS_ROUTES)
                random.Random(digest([key,j])).shuffle(routes)
                for route in routes:
                    gid=f"{key}-{j}-{route}"
                    case=dict(ctx,id=gid,routes=[route,"hover","turtle"],replicate=rotation+1,limit_minutes=src["minutes"])
                    boundary("execute")
                    store.put_once("cases",gid,case)
                    game=store.get("games",gid)
                    if game is None:
                        game=scenarios.game_trial(root,dict(case=case),(exe,mod))
                        store.put_once("games",gid,game)
                    games[j][route]=scenarios.finish_rts(root,case,game)
            def outcome(g):
                return dict(won=g["winner"]==1,timeout=g["timeout"])
            yield dict(id=key,root=name,target=target,memory=[],default="generic",
                       actions=list(scenarios.RTS_ROUTES),audit=games[1],
                       own=[dict(action="generic",condition=old,result=outcome(games[0]["generic"]))],
                       peers=[(a,old,outcome(g)) for a,g in games[0].items() if a!="generic"])


def cases(state,spec,store=None):
    if spec["domain"]=="rts":
        src=spec["source"]
        if src.get("sample"):
            sample = json.loads(Path(__file__).with_name("rts_sample.json").read_bytes())
            if digest(sample) != src["hash"]:
                raise ValueError("历史对局摘要发生变化，请重新冻结。")
            yield from sample["cases"]
            return
        _,report=rts_agent.source_report(state,src["parent"])
        if digest(report)!=src["hash"]:
            raise ValueError("原始轨迹已变化")
        for key in report["games"]:
            number,route=key.split("-")
            for kind in ("wzrp","log"):
                rts_agent.artifact(state,src["parent"],int(number),route,kind)
        for n,row in enumerate(report["branches"][src["branch"]][:-1],1):
            target=row["input"]["next"]
            peers=[(p["route"],{k:p[k] for k in ("map","base","rotation")},
                    {k:p[k] for k in ("won","timeout")}) for p in row["peers"]]
            yield dict(id=str(n),root=target["map"],target=target,own=row["input"]["own"],memory=row["before"],
                       default=row["own"]["route"],actions=list(scenarios.RTS_ROUTES),peers=peers,
                       audit={r:report["games"][f"{n+1}-{r}"] for r in scenarios.RTS_ROUTES})
    elif spec["domain"]=="shop":
        for i in range(spec["roots"]):
            seed=76100+2*i
            old={"jobs":shop.instance(seed,5)}
            own=scenarios.SHOP_RULES[i%4]
            def duration(rule):
                return scenarios.schedule_trial(dict(case=old,arm=rule))["makespan"]
            peers=[(r,old,dict(makespan=duration(r))) for r in scenarios.SHOP_RULES if r!=own]
            yield dict(id=str(seed),root=str(seed),target={"jobs":shop.instance(seed+1,5)},memory=[],
                       own=[dict(action=own,result=duration(own))],default=own,
                       actions=list(scenarios.SHOP_RULES),peers=peers,audit=None)
    else:
        cfg=spec["config"]["benchmark"]
        native=spec["source"].get("native_cli",False)
        if native and scenarios.sha(Path(cfg["python"]))!=spec["source"]["sha"]:
            raise ValueError("Python 已变化")
        tasks=benchmark.cases("dev",spec["roots"])
        if native:
            # Same objective, but every shortcut now breaks a required output.
            originals=tasks[::3]
            if spec["source"].get("exclusive"):
                for i,task in enumerate(tasks):
                    task["visible_state"].update(needs_metadata=i%3!=0,needs_plugin=i%3!=1,
                                                 cached_revision=2 if i%3==2 else 1,
                                                 output_color="plain")
            for original in originals:
                blocked=dict(original["visible_state"],needs_metadata=True,needs_plugin=True,cached_revision=1)
                tasks.append(dict(original,id=original["root"]+"-3",visible_state=blocked))
            for original in originals:
                key=original["root"]
                check=store.get("placebo",key)
                if check is None:
                    # workload.py only skips work for named actions. The control runs all stages.
                    check=benchmark.compare(original["visible_state"],"noop",original["private"]["weights"],cfg,True)
                    store.put_once("placebo",key,check)
                if spec["live"] and (not check.get("valid") or check["effective"] is not False):
                    raise ValueError("A/A 计时未确认无收益，已停止派发")
            random.Random(7608).shuffle(tasks)
        for case in tasks:
            weights=case["private"]["weights"]
            peers=[]
            for s in benchmark.sources(case):
                key=case["id"]+"/"+s["id"]
                result=store.get("sources",key)
                if result is None:
                    result=benchmark.compare(s["state"],s["action"],weights,cfg,native)
                    store.put_once("sources",key,result)
                peers.append((s["action"],s["state"],{k:result[k] for k in ("valid","speedup","effective")}))
            action,condition,result=peers.pop(2*case["private"]["direction"])
            yield dict(id=case["id"],root=case["root"],target=dict(state=case["visible_state"],
                       actions=benchmark.ACTIONS,min_speedup=cfg["min_speedup"]),memory=[],
                       own=[dict(action=action,condition=condition,result=result)],default="stop",
                       actions=[*benchmark.ACTIONS,"stop"],peers=peers,audit=weights)


def audit(case,spec):
    scores={}
    for action in case["actions"]:
        if spec["domain"]=="rts":
            g=case["audit"][action]
            record=dict(won=g["winner"]==1,timeout=g["timeout"],seed=g["seed"])
            if g.get("players"):
                counts=[g["players"][str(i)]["droids"] for i in (1,2,3)]
                record.update(end_ms=g["end_ms"],winner=g["winner"],units10=counts,
                              share10=100*counts[0]/sum(counts) if None not in counts and sum(counts) else None)
            score=100*(record["won"] and not record["timeout"])
        elif spec["domain"]=="shop":
            record=scenarios.schedule_trial(dict(case=case["target"],arm=action))
            record.pop("wall_seconds")
            score=-record["makespan"]
        else:
            record=benchmark.compare(case["target"]["state"],action,case["audit"],spec["config"]["benchmark"],spec["source"].get("native_cli",False)) if action!="stop" else {"effective":False}
            score=100*bool(record["effective"])
        scores[action]=dict(score=score,record=record)
    return scores


def _accepts_record(item):
    result=item.get("result") or {}
    return result.get("won",result.get("effective","makespan" in result))


def fixture(payload,context):
    packet=json.loads(payload["messages"][1]["content"])
    if packet.get("task")==split_cli.TASK:
        if "evidence" in packet:
            mapping={x["condition"]["environment"]:benchmark.rule_action(x["result"])
                     for x in packet["evidence"] if x["condition"] and x["result"]}
            answer=dict(text=canonical(mapping))
        else:
            mapping=json.loads(packet["message"] or "{}")
            env=packet["target"]["environment"]
            answer=dict(action=mapping.get(env,"stop"),reason="按目标环境匹配检查记录" if env in mapping else "缺少对应信息，保守停止")
    elif "evidence" in packet:
        items=packet["evidence"]
        preferred=packet.get("preference",{}).get("evidence_ids",[])
        def rank(x):
            r=x["result"] or {}
            return (x["id"] in preferred,bool(r.get("won",r.get("effective",False))),-r.get("makespan",0))
        selected=dict(max(items,key=rank))
        if selected["condition"] and "jobs" in selected["condition"]:
            selected["condition"]={"jobs_count":len(selected["condition"]["jobs"])}
        answer=dict(text=canonical(selected))
    else:
        item=json.loads(packet["message"]) if packet["message"] else {}
        use=_accepts_record(item)
        answer=dict(action=item["action"] if use else packet["default"],reason="模拟采纳战绩" if use else "模拟保留默认动作")
    return dict(choices=[dict(message=dict(content=canonical(answer)),finish_reason="stop")],
                usage=dict(prompt_tokens=len(canonical(payload).encode())//3+1,completion_tokens=50))


def _receiver_state(case,spec):
    public={k:case[k] for k in ("target","own","memory","default","actions")}
    public["task"]=split_cli.TASK if spec["source"].get("distributed") else TASKS[spec["domain"]]
    return public


def sender_packet(case,spec,rep,mask="full"):
    """One shared, outcome-free sender interface for previews and trials."""
    packet=_receiver_state(case,spec)
    split=spec["source"].get("distributed")
    if split:
        packet["target"]={"environment":"未知，四个环境等概率"}
    peers=list(case["peers"])
    random.Random(digest([case["root"] if split else case["id"],rep])).shuffle(peers)
    packet["evidence"]=[dict(id=f"E{i}",action=a,condition=None if mask=="no_condition" else c,
                             result=None if mask=="no_result" else r) for i,(a,c,r) in enumerate(peers)]
    return packet


def _influence(row,spec,arm,valid):
    """Observe the fixture's exact path. A live citation cannot establish reliance."""
    if arm=="silent":
        return dict(mode="silent",delivery="silent",selected=[],adopted=None)
    evidence=row["sender_facts"]["evidence"]
    split=spec["source"].get("distributed")
    mode="live" if spec["live"] else "split_rule" if split else "rank_rule"
    trace=dict(mode=mode,selected=None,adopted=None,
               delivery="delivered" if row["delivery"] else
               "over_cap" if isinstance(row["raw"],str) and row["raw"].strip() else "empty")
    if spec["live"]:
        mentions=set(re.findall(r"(?<![A-Za-z0-9_])E\d+(?![A-Za-z0-9_])", row["message"]))
        trace["mentioned"]=[e["id"] for e in evidence if e["id"] in mentions]
        return trace
    if not row["delivery"] or not valid:
        return trace
    msg=json.loads(row["message"])
    if split:
        trace["selected"]=[e["id"] for e in evidence if e["condition"] and e["result"]]
        trace["adopted"]=row["input"]["target"]["environment"] in msg
    else:
        trace["selected"]=[msg["id"]]
        trace["adopted"]=bool(_accepts_record(msg))
    return trace


def trial(case,spec,rep,arm,mask,caller,counter,boundary):
    logical=dict(case=case["id"],replicate=rep,arm=arm,mask=mask)
    public=_receiver_state(case,spec)
    row=dict(delivery=True,message="",sender_receipt=None)
    if arm!="silent":
        packet=sender_packet(case,spec,rep,mask)
        row["sender_facts"]=dict(packet)
        row["facts_hash"]=digest(packet)
        if arm=="plugin":
            sender=spec["sender"]
            packet["preference"]=plugins.run_plugin(sender["source"],packet) if sender["kind"]=="python" else {"instruction":sender["source"]}
            row["preference"]=packet["preference"]
        system=("写高质量交接摘要，自选格式，可对比动作、结果、条件与反例。优先补充未知且影响选择的事实。"
                "只用可见信息，空值未知。preference 若存在仅是组织指引。返回 JSON，text 最多 256 "+
                ("接收模型词元" if spec["live"] else "UTF-8 字节"))
        boundary("summarize")
        ans=caller.ask(dict(logical,role="send"),"summarizer",[dict(role="system",content=system),
                       dict(role="user",content=canonical(packet))],"summarize","summarize")
        msg=ans["value"].get("text")
        ok=isinstance(msg,str) and bool(msg.strip()) and counter.count(msg)<=spec["cap"]
        row.update(delivery=ok,message=msg if ok else "",raw=msg,sender_receipt=ans["request_key"])
    public["message"]=row["message"]
    boundary("decide")
    answer=caller.ask(dict(logical,role="receive"),"receiver",[
        dict(role="system",content="独立选择 actions 中一个动作。可拒绝消息。返回 JSON，action 为动作，reason 为简短公开依据。"),
        dict(role="user",content=canonical(public))],"decide","receive")
    value=answer["value"]
    valid=value.get("action") in case["actions"] and isinstance(value.get("reason"),str) and bool(value["reason"].strip())
    row.update(input=public,receiver_receipt=answer["request_key"],message_units=counter.count(row["message"]),
               action=value["action"] if valid else case["default"],valid=valid,
               reason=value["reason"] if valid else "无效输出，回退默认动作")
    row["influence"]=_influence(row,spec,arm,valid)
    return row


def _manifest(spec,rows):
    """Bundle the actual version and public replay settings without local credentials/paths."""
    def fields(record,keys):
        return {k:record[k] for k in keys.split() if k in record}

    cfg=spec["config"]
    config=fields(cfg,"protocol_version pricing_verified")
    config["budget"]=fields(cfg["budget"],"operating_cny hard_cny max_requests max_hours stages")
    config["api"]=fields(cfg["api"],"timeout_seconds concurrency max_input_bytes max_retries")
    config["api"]["endpoint_hash"]=digest(cfg["api"].get("base_url"))
    options="name temperature max_tokens input_price output_price enable_thinking thinking reasoning_effort"
    config["models"]={k:fields(cfg["models"][k],options) for k in ("summarizer","receiver")}
    config["benchmark"]=fields(cfg["benchmark"],"repeats timeout_seconds min_speedup interleave paired_gate no_site phase")
    manifest=fields(spec,"scenario domain roots repeats live code counter cap screen estimate")
    source=dict(spec["source"])
    if "engine" in source:
        source["engine"]=fields(source["engine"],"hashes")
    manifest.update(source=source,config=config,version="study-replay-1")
    manifest["design_hash"]=digest(manifest)
    manifest["spec_hash"]=digest(spec)
    if spec.get("version"):
        manifest.update(strategy_version=spec["version"],revision=spec["revision"])
    manifest["sender"]=fields(spec["sender"],"id kind name source sha256")
    manifest["sender"].setdefault("sha256", digest(fields(spec["sender"],"name kind source")))
    manifest["evidence_hash"]=digest([[r["case"],r["rep"],r["arms"]["silent"]["input"],
                                      r["arms"]["full/free"]["facts_hash"]] for r in rows])
    manifest["scores_hash"]=digest([[r["case"],r["rep"],r["alternatives"]] for r in rows])
    return redact(manifest)


def evaluate(state,spec,store,caller,counter,boundary,root=None):
    rows=[]
    stream=native_maps(spec,root,store,boundary,state) if spec["source"].get("maps") else cases(state,spec,store)
    split=spec["source"].get("distributed")
    if split:
        stream=split_cli.cases(spec,store,boundary)
    for i,case in enumerate(stream):
        boundary("execute")
        for rep in range(1,spec["repeats"]+1):
            key=case["id"]+"/"+str(rep)
            if spec.get("screen"):
                if spec["domain"]=="cli":
                    choice=benchmark.rule_action(case["target"]["state"])
                else:
                    wins=[a for a,_,r in case["peers"] if r["won"]]
                    choice="generic" if case["own"][0]["result"]["won"] or len(wins)!=1 else wins[0]
                store.put_once("visible",case["id"],dict(choice=choice))
            arms=store.get("locked",key)
            if arms is None:
                arms={}
                if split and (i+rep)%2==0:
                    arms["silent"]=trial(case,spec,rep,"silent","silent",caller,counter,boundary)
                for mask in rts_batch.MASKS:
                    for arm in (("free","plugin") if (i+rep)%2 else ("plugin","free")):
                        arms[mask+"/"+arm]=trial(case,spec,rep,arm,mask,caller,counter,boundary)
                    if arms[mask+"/free"]["facts_hash"]!=arms[mask+"/plugin"]["facts_hash"]:
                        raise ValueError("证据不匹配")
                if "silent" not in arms:
                    arms["silent"]=trial(case,spec,rep,"silent","silent",caller,counter,boundary)
                store.put_once("locked",key,arms)
            audit_key=case.get("measurement",case["id"])
            scores=store.get("audit",audit_key)
            if scores is None:
                scores=split_cli.score(case,spec,boundary) if split else audit(case,spec)
                store.put_once("audit",audit_key,scores)
            for a in arms.values():
                result=scores[a["action"]]
                a.update(score=result["score"],timeout=result["record"].get("timeout",False))
                if split:
                    a.update(wasted=a["action"]!="stop" and not a["score"],missed=a["action"]=="stop" and not a["score"],
                             timing_unknown=result["record"]["effective"] is None)
                elif spec["domain"]=="cli":
                    a.update(stop_uncertain=a["action"]=="stop" and not any(x["score"] for x in scores.values()) and any(x["record"]["effective"] is None for x in scores.values()),
                             unknown=result["record"]["effective"] is None,
                             wasted=a["action"]!="stop" and result["record"]["effective"] is False,
                             missed=a["action"]=="stop" and any(x["score"] for x in scores.values()))
            record=dict(root=case["root"],case=case["id"],rep=rep,arms=arms,
                        audit=scores,alternatives={k:v["score"] for k,v in scores.items()})
            if split:
                record["measurement"]=audit_key
            if spec.get("screen"):
                record["visible"]=store.get("visible",case["id"])["choice"]
            store.put_once("pairs",key,record)
            rows.append(store.get("pairs",key))
    totals,calls=rts_batch.accounting(rows,store)
    diagnostics=(dict(split=split_cli.summary(rows,store.records("placebo")),separated=len(rows)//spec["repeats"],cases=len(rows)//spec["repeats"])
                 if split else discrimination(rows,spec["domain"]))
    if spec.get("screen"):
        check=screen(rows,spec["screen"])
        check["calibrated"]=all(t.get("valid") and t.get("effective") is False for t in store.records("placebo").values())
        check["passed"]=check["passed"] and check["calibrated"]
        diagnostics["screen"]=check
    manifest=_manifest(spec,rows)
    return dict(diagnostics=diagnostics,placebo=store.records("placebo"),sources=store.records("sources"),domain=spec["domain"],unit="正确决策率百分点" if split else UNITS[spec["domain"]],live=spec["live"],source=manifest["source"],manifest=manifest,
                strategy=spec["sender"]["name"],cap=spec["cap"],repeats=spec["repeats"],rows=rows,
                comparisons=analyze(rows),totals=totals,calls=calls,
                api_cny=sum(c["charge"] for c in calls) if spec["live"] else 0)


def screen(rows,gate):
    from statistics import mean
    cases=[r for r in rows if r["rep"]==1]
    roots=sorted({r["root"] for r in cases})
    def by_root(fn):
        return {k:mean(fn(r) for r in cases if r["root"]==k) for k in roots}
    def value(fn):
        return mean(by_root(fn).values())
    def uncertain(r,a):
        g=r["audit"][a]["record"]
        return g.get("timeout") or g.get("effective",False) is None
    actions=sorted(cases[0]["alternatives"])
    fixed={a:value(lambda r:r["alternatives"][a]) for a in actions}
    best=max(fixed.values())
    visible=value(lambda r:r["alternatives"][r["visible"]])
    oracle=value(lambda r:max(r["alternatives"].values()))
    def diff(r,a):
        return r["alternatives"][r["visible"]]-r["alternatives"][a]
    lower=min(value(lambda r:diff(r,a)-(100 if a!=r["visible"] and uncertain(r,a) else 0)) for a in actions)
    ties=[a for a in actions if fixed[a]==best]
    per_root={a:by_root(lambda r:diff(r,a)) for a in ties}
    positive=sum(all(v[k]>0 for v in per_root.values()) for k in roots)
    return dict(fixed=fixed,visible=visible,oracle=oracle,gap=visible-best,room=oracle-best,
                lower=lower,by_root=per_root,positive=positive,gate=gate,
                passed=lower>=gate["min_gap"] and positive>=gate["min_positive"])


def discrimination(rows,domain):
    unique={r["case"]:r["audit"] for r in rows}
    records=[v["record"] for scores in unique.values() for k,v in scores.items() if k!="stop"]
    stats=dict(cases=len(unique),actions=len(records),
               separated=sum(len({v["score"] for v in scores.values()})>1 for scores in unique.values()))
    if domain=="rts":
        stats.update(timeouts=sum(x["timeout"] for x in records),
                     wins=sum(x["won"] and not x["timeout"] for x in records),
                     share_spreads={})
        for key,scores in unique.items():
            shares=[v["record"].get("share10") for v in scores.values()]
            if None not in shares:
                stats["share_spreads"][key]=max(shares)-min(shares)
    if domain=="cli":
        stats.update(unknown=sum(x["effective"] is None for x in records),
                     blocked=sum(all(v["record"]["valid"] is False for a,v in scores.items() if a!="stop")
                                 for scores in unique.values()),
                     viable=sum(any(v["score"] for v in scores.values()) for scores in unique.values()))
    return stats


def execute(state,job,boundary,owned):
    spec=job["spec"]
    if spec["code"]!=code():
        raise ValueError("实验版本已改变")
    root=state.directory/"jobs"/job["id"]
    store=Store(root/"run.sqlite",spec["config"]["budget"])
    store.put_once("meta","spec",spec)
    store.recover_pending()
    with TokenCounter(spec["config"]["tokenizer"],live=spec["live"]) as counter:
        if spec["counter"]!=counter.identity:
            raise ValueError("分词器已变化")
        caller=Caller(spec["config"],store,live=spec["live"],transport=None if spec["live"] else fixture)
        report=evaluate(state,spec,store,caller,counter,boundary,root)
    save_json(root/"report.json",report)
    failures=not report["diagnostics"].get("screen",{}).get("passed",True) or not report["diagnostics"]["separated"] or report["diagnostics"].get("unknown",0)>0 or any(x.get("status")=="infrastructure_failure" for x in report["sources"].values())
    failures=failures or any(not v.get("valid") or v.get("effective") is not False for v in report["placebo"].values())
    failures=failures or any(a.get("stop_uncertain") or a.get("unknown") or not a["valid"] or not a["delivery"] for row in report["rows"] for a in row["arms"].values())
    owned(execution_status="succeeded",phase="report",coverage="complete",
          quality_status="needs_review" if failures else "pass",lease_until=time.time())

def artifact(state,job,key,kind):
    spec=state.job(job)["spec"]
    if spec.get("scenario")!="study" or not spec["source"].get("maps") or kind not in ("log","replay"):
        raise ValueError("请选择多地图原生对局")
    if spec["source"].get("archive") and key.startswith("map"):
        return artifact(state,spec["source"]["archive"],key,kind)
    root=state.directory/"jobs"/job
    with sqlite3.connect((root/"run.sqlite").as_uri()+"?mode=ro",uri=True) as db:
        row=db.execute("SELECT body FROM records WHERE kind='games' AND key=?",(key,)).fetchone()
    if not row:
        raise ValueError("找不到对局")
    game=json.loads(row[0])
    path=(root/game[kind]).resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or scenarios.sha(path)!=game[kind+"_sha256"]:
        raise ValueError("对局文件校验失败")
    return path


def cohort(spec):
    return digest([spec[k] for k in ("live","sender","counter","cap","repeats","code")]+
                  [spec["config"][k] for k in ("models","api","budget")])


def overview(state):
    groups={}
    for job in state.jobs():
        spec=job["spec"]
        if spec.get("scenario")!="study" or job["execution_status"]!="succeeded":
            continue
        result=json.loads((state.directory/"jobs"/job["id"]/"report.json").read_text("utf8"))
        main=result["comparisons"][0]
        totals=result["totals"]
        groups.setdefault(cohort(spec),[]).append(dict(id=job["id"],domain=spec["domain"],
            unit=result["unit"],delta=main["delta"],ci=main["ci"],roots=len(main["roots"]),
            excluded=main["excluded"],tokens=[totals[k]["tokens"] for k in ("full/plugin","full/free")],
            mode="分散证据" if spec["source"].get("distributed") else "多地图" if spec["source"].get("maps") else "历史" if spec["domain"]=="rts"
                else "工单" if spec["domain"]=="shop" else "实测" if spec["source"].get("native_cli") else "合成"))
    return groups
