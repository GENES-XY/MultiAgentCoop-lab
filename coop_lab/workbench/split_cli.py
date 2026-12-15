"""Balanced crossed CLI handoffs. Neither side sees the complete state."""
from collections import Counter, defaultdict
from statistics import mean
import random

from coop_lab import benchmark
from pilot.config import digest

TASK = ("选择唯一保持输出正确的优化，若都不合法则 stop。"
        "needs_metadata 为假才能 skip_metadata，needs_plugin 为假才能 skip_plugin，"
        "cached_revision 等于 revision 才能 reuse_config。"
        "发送者看到四个环境的检查结果，不知道目标环境。接收者只知道目标环境。"
        "传递各环境的关键检查信息，缺失字段未知。")


def cases(spec,store,boundary):
    cfg=spec["config"]["benchmark"]
    groups=[]
    for base in benchmark.cases("dev",spec["roots"])[::3]:
        root=base["root"]
        weights=[4*w for w in base["private"]["weights"]]  # amortize process startup jitter
        states=[dict(needs_metadata=i!=0,needs_plugin=i!=1,revision=2,cached_revision=2 if i==2 else 1)
                for i in range(4)]
        check=store.get("placebo",root)
        if check is None:
            boundary("precheck")
            check=benchmark.compare(states[-1],"noop",weights,dict(cfg,repeats=40),True)
            store.put_once("placebo",root,check)
        if spec["live"] and not calibrated(check):
            raise ValueError("同程序对照未通过，未派发模型请求")
        rng=random.Random(digest([root,"split-v1"]))
        rng.shuffle(states)
        names=list("ABCD")
        rng.shuffle(names)
        for shift in range(4):
            peers=[("inspect",dict(environment=name),states[(i+shift)%4]) for i,name in enumerate(names)]
            for i,name in enumerate(names):
                private=peers[i][2]
                groups.append(dict(id=f"{root}-{shift}-{i}",root=root,peers=peers,
                    target=dict(environment=name),actions=[*benchmark.ACTIONS,"stop"],
                    default="stop",memory=[],own=[],audit=weights,private=private,
                    measurement=digest([root,private,weights])))
    random.Random(7608).shuffle(groups)
    yield from groups


def calibrated(check):
    return check.get("valid") is True and check["effective"] is False


def score(case,spec,boundary):
    scores={}
    for a in benchmark.ACTIONS:
        boundary("audit")
        rec=benchmark.compare(case["private"],a,case["audit"],spec["config"]["benchmark"],True)
        if rec["valid"] is None:
            raise ValueError("原生输出校验失败，不能推断停止动作")
        scores[a]=dict(record=rec,score=100*rec["valid"])
    scores["stop"]=dict(record=dict(effective=False),score=100*int(not any(x["score"] for x in scores.values())))
    return scores


def summary(rows,checks):
    groups=defaultdict(Counter)
    senders=defaultdict(Counter)
    for r in rows:
        x=r["arms"]["silent"]["input"]
        if x["message"]:
            raise ValueError("静默组收到消息")
        for arm in r["arms"].values():
            if dict(arm["input"],message="")!=x:
                raise ValueError("接收者初态不一致")
        truth,=[k for k,v in r["alternatives"].items() if v]
        groups[digest(x)][truth]+=1
        senders[r["arms"]["full/free"]["facts_hash"]][truth]+=1
    ceiling=100*sum(max(g.values()) for g in groups.values())/len(rows)
    sender_ceiling=100*sum(max(g.values()) for g in senders.values())/len(rows)
    if ceiling!=25 or sender_ceiling!=25:
        raise ValueError("无消息组可见输入不平衡")
    rates={k:mean(r["arms"][k]["score"] for r in rows) for k in rows[0]["arms"]}
    unique={r["measurement"]:r["audit"] for r in rows}
    trials=[v["record"] for scores in unique.values() for k,v in scores.items() if k!="stop"]
    return dict(sender_ceiling=sender_ceiling,ceiling=ceiling,rates=rates,groups=len(groups),calibrated=all(map(calibrated,checks.values())),
                trials=len(trials),effective=sum(t["effective"] is True for t in trials),
                uncertain=sum(t["effective"] is None for t in trials))
