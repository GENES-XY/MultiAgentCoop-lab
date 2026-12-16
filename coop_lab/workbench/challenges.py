"""Read-only challenge catalogue. All counterexamples come from the installed replay."""
from collections import Counter
from functools import lru_cache
from statistics import fmean

from . import selector


# Slots and sample indices are zero-based on disk. Only the UI numbers them from one.
CHALLENGES = [
    dict(id="001", domain="selector", level="入门", title="分歧最大，还是输入最大？",
         question="16 份程序，只有一次核验机会。能否救回网格题，同时保住另一题的正确答案？",
         goal="先在 9.4 和 9.3 上试选，再对全部题比较分歧优先和最大输入优先。检查平均通过率、退步题数和核验耗时。",
         examples=[dict(key="9.4", slot=1), dict(key="9.3", slot=60)]),
    dict(id="002", domain="selector", level="进阶", title="同一道题，为什么会反转？",
         question="题 8.21 的两种划分中，两条规则始终各选同一个输入，最后通过的却是不同的稿件。",
         goal="切换两个划分，核对可见输入和留出测试。用可见分组设计规则，检查它在其他反转题和全部题上是否仍有收益。",
         examples=[dict(key="8.21", slot=1), dict(key="8.21", slot=43)]),
    dict(id="003", domain="shop", level="入门", title="旧订单排得快，新订单也快吗？",
         question="两位排班员交换试排经验。试着把工期藏起来，看看接手的人会不会换一种排法。",
         goal="用 6 对新旧工单比较平均完工时间，检查哪些工单反而更慢。工期越短越好。", examples=[3, 0], roots=6),
    dict(id="004", domain="rts", level="进阶", title="换张地图，还要照搬胜局吗？",
         question="三方对局结束后才分享战绩。另一张地图的获胜打法，能否帮接收者选对下一局的路线？",
         goal="按地图汇总 8 个历史现场的独胜结果。检查遮去条件或结果时的动作变化。仅两张地图，适合诊断行为。",
         examples=[2, 1], roots=2),
    dict(id="005", domain="cli", level="进阶", title="上次的加速方案，这次还能用吗？",
         question="旧试验节省了启动时间，但当前命令需要的输出可能变了。应该优先转交哪条证据？",
         goal="用 6 个任务根的 18 个案例比较达标率，兼顾错误尝试与错过有效优化。这里使用合成耗时。",
         examples=[0, 3], roots=6),
]


def validate(challenge_id, domain):
    if not any(c["id"] == challenge_id and c["domain"] == domain for c in CHALLENGES):
        raise ValueError("挑战编号与当前场景不匹配。")


@lru_cache(maxsize=1)
def _catalogue(fingerprint):
    data, data_hash = selector._load()
    function = selector.parse(selector.EXAMPLE)
    rows, reversals = [], []
    rates = {"diverse": [], "largest": []}
    total = changed = 0
    for task in data["cases"]:
        splits = selector._splits(len(task["inputs"]))
        wins = Counter()
        successes = Counter()
        total += len(splits)
        for slot, seen in enumerate(splits):
            trace = selector._replay(task, slot, seen, function)
            outcomes = {o["id"]: o for o in trace["outcomes"]}
            pair = {name: outcomes[trace[name]] for name in rates}
            changed += trace["diverse"] != trace["largest"]
            for name, item in pair.items():
                successes[name] += item["passed"]
            if pair["diverse"]["passed"] == pair["largest"]["passed"]:
                continue
            winner = "diverse" if pair["diverse"]["passed"] else "largest"
            wins[winner] += 1
            rows.append(dict(key=task["key"], slot=slot, winner=winner,
                             diverse=trace["diverse"], largest=trace["largest"]))
        for name in rates:
            rates[name].append(successes[name] / len(splits))
        if len(wins) == 2:
            reversals.append(task["key"])
    return dict(challenges=CHALLENGES, rows=rows, reversals=reversals, changed=changed,
                splits=total, tasks=len(data["cases"]), data_hash=data_hash, evaluator=fingerprint,
                rates={name: fmean(vals) for name, vals in rates.items()})


def catalogue():
    return _catalogue(selector.fingerprint())


def replay(key, slot):
    index = catalogue()
    if type(slot) is not int or not any(r["key"] == key and r["slot"] == slot for r in index["rows"]):
        raise ValueError("反例库中没有这个题号与划分。")
    trace = selector.preview(selector.EXAMPLE, key, slot)
    data, data_hash = selector._load()
    task = next(t for t in data["cases"] if t["key"] == key)
    checks = {item["id"]: scores for item, scores in zip(task["inputs"], task["checks"])}
    for item in trace["outcomes"]:
        item["checked"] = [checks[i][str(item["choice"])] for i in trace["hold"]]
    return dict(key=key, slot=slot, basis="matched", data_hash=data_hash, evaluator=index["evaluator"],
                **{k: trace[k] for k in ("inputs", "hold", "parent", "diverse", "largest", "outcomes")})
