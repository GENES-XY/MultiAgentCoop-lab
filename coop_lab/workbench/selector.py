"""One independent verification per split. Sealed results are read only after selection."""
import ast
from functools import lru_cache
import gzip
import hashlib
from itertools import combinations
import json
from pathlib import Path
import random
from statistics import fmean

from coop_lab import plugins

DATA = Path(__file__).with_name("selector_data.json.gz")
BASELINES = ("parent", "random", "diverse", "largest")
EXAMPLE = '''def select_test(inputs):
    selected = inputs[0]
    for item in inputs:
        if item["disagreement"] > selected["disagreement"]:
            selected = item
    return selected["id"]
'''


def fingerprint():
    return hashlib.sha256(b"".join(hashlib.sha256(p.read_bytes()).digest()
                                    for p in (Path(__file__), Path(plugins.__file__), DATA))).hexdigest()


def parse(source):
    try:
        body = plugins.parse(source, name="select_test", argument="inputs")
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"请提交一个 def select_test(inputs) 函数。{exc}") from None
    # Each call only selects an id from a read-only set. Disallow collection
    # construction and mutation so per-call CPU and memory stay bounded.
    allowed = (ast.FunctionDef, ast.arguments, ast.arg, ast.Name, ast.Load, ast.Store, ast.Constant,
               ast.Assign, ast.Return, ast.For, ast.If, ast.Compare, ast.Subscript, ast.Call,
               ast.Attribute, ast.And, ast.Or, ast.BoolOp, ast.UnaryOp, ast.Not,
               ast.Eq, ast.NotEq, ast.In, ast.NotIn, ast.Lt, ast.Gt, ast.Expr)
    for node in ast.walk(body):
        if not isinstance(node, allowed) or isinstance(node, ast.Attribute) and node.attr != "get":
            raise ValueError("选点策略仅支持变量赋值、读取、for、if、比较、len 和字典 get。")
    return body


def _choose(function, inputs):
    vm = plugins.Interpreter(inputs)
    vm.env["inputs"] = vm.env.pop("packet")
    try:
        vm.block(function.body)
    except plugins.Returned as submitted:
        chosen = submitted.value
    except (KeyError, TypeError, IndexError, RecursionError, OverflowError) as exc:
        raise ValueError(f"字段、类型或下标有误，检查 id、size、disagreement 和 visible。{type(exc).__name__}") from None
    else:
        raise ValueError("选点策略未返回输入编号。")
    if type(chosen) is not int or chosen not in [item["id"] for item in inputs]:
        raise ValueError("请返回当前可见输入中的整数 id，不要返回行序号或整个对象。")
    return chosen, vm.steps


@lru_cache(maxsize=8)
def _splits(n):
    return tuple(combinations(range(n), n // 2))


def _load():
    raw = DATA.read_bytes()
    return json.loads(gzip.decompress(raw)), hashlib.sha256(raw).hexdigest()


def _replay(task, split, visible, function):
    inputs = [task["inputs"][i] for i in visible]
    try:
        selected, steps = _choose(function, inputs)
    except ValueError as exc:
        raise ValueError(f'题 {task["key"]} 第 {split + 1} 个划分，{exc}') from None
    # No hidden labels, post-selection signals or model state enter the VM.
    held = [i for i in range(len(task["inputs"])) if i not in visible]

    def checks(choice):
        return [task["checks"][i][str(choice)] for i in held]

    outcomes = []
    for i, item in zip(visible, inputs):
        record = task["verification"][i]
        verdicts = checks(record["choice"])
        outcomes.append(dict(id=item["id"], choice=record["choice"], seconds=record["seconds"],
                             passed=all(v == "pass" for v in verdicts), status=record["status"]))
        if selected == item["id"]:
            chosen = outcomes[-1]
            checked, matches = verdicts, record["matches"]
    return dict(key=task["key"], split=split, inputs=inputs, hold=[task["inputs"][i]["id"] for i in held],
                selected=selected, diverse=max(inputs, key=lambda c: c["disagreement"])["id"],
                largest=max(inputs, key=lambda c: c["size"])["id"], parent=task["parent"],
                choice=chosen["choice"], passed=chosen["passed"], checked=checked, matches=matches,
                steps=steps, outcomes=outcomes, random_ok=fmean(o["passed"] for o in outcomes),
                parent_ok=all(v == "pass" for v in checks(task["parent"])))


def preview(source, key="6.13", slot=None):
    """slot is the zero-based split index. Omit it to use the curated example."""
    function = parse(source)
    data, _ = _load()
    task = next((t for t in data["cases"] if t["key"] == key), None)
    if not task:
        raise ValueError("没有对应的代码核验题。")
    plans = _splits(len(task["inputs"]))
    if slot is None:
        slot = task["demo"]
    if type(slot) is not int or not 0 <= slot < len(plans):
        raise ValueError("该题没有对应的划分。")
    return _replay(task, slot, plans[slot], function)


def _summarize(task, splits):
    rates = {k: [] for k in (*BASELINES, "custom")}
    seconds = {k: [] for k in rates}
    changes = dict.fromkeys(BASELINES, 0)
    for trace in splits:
        options = {item["id"]: item for item in trace["outcomes"]}
        rates["parent"].append(trace["parent_ok"])
        seconds["parent"].append(0.)
        rates["random"].append(trace["random_ok"])
        seconds["random"].append(fmean(item["seconds"] for item in options.values()))
        changes["parent"] += 1
        changes["random"] += 1 - 1 / len(options)
        for name in ("custom", "diverse", "largest"):
            choice = trace["selected" if name == "custom" else name]
            rates[name].append(options[choice]["passed"])
            seconds[name].append(options[choice]["seconds"])
            if name != "custom":
                changes[name] += choice != trace["selected"]
    summary = {}
    examples = {}
    for name in BASELINES:
        diffs = [a - b for a, b in zip(rates["custom"], rates[name])]
        summary[name] = dict(win=fmean(max(0, g) for g in diffs), loss=fmean(max(0, -g) for g in diffs),
                             changes=changes[name])
        direction = -1 if sum(diffs) < 0 else 1
        examples[name] = max(range(len(splits)), key=lambda i: (direction * diffs[i], i == task["demo"]))
    return dict(key=task["key"], high=any(c["size"] >= 65536 for c in task["inputs"]), splits=len(splits),
                rates={k: fmean(v) for k, v in rates.items()}, seconds={k: fmean(v) for k, v in seconds.items()},
                split=task["demo"], examples=examples, comparisons=summary)


def paired_interval(gaps):
    # Same task ordering, seed and percentile convention as the sealed report.
    rng = random.Random(1215)
    n = len(gaps)
    if min(gaps) == max(gaps):
        lo = hi = 100 * gaps[0]
    else:
        samples = sorted(100 * sum(rng.choices(gaps, k=n)) / n for _ in range(10000))
        lo, hi = samples[249], samples[9749]
    return lo, hi


def _comparison(cases, baseline):
    gaps = [case["rates"]["custom"] - case["rates"][baseline] for case in cases]
    lo, hi = paired_interval(gaps)
    counts = {k: sum(c["comparisons"][baseline][k] for c in cases) for k in ("win", "loss", "changes")}
    return dict(delta=100 * fmean(gaps), lo=lo, hi=hi, **counts)


def evaluate(source, boundary=None):
    """Run the user rule and four references, equal weighting per original task."""
    function = parse(source)
    data, data_hash = _load()
    cases = []
    steps = 0
    for j, task in enumerate(data["cases"]):
        if boundary and j % 15 == 0:
            boundary("execute")
        traces = []
        for i, seen in enumerate(_splits(len(task["inputs"]))):
            trace = _replay(task, i, seen, function)
            steps += trace["steps"]
            if steps > 16_000_000:
                raise ValueError("策略累计操作超出 1600 万次，请简化循环。")
            traces.append(trace)
        cases.append(_summarize(task, traces))
    if boundary:
        boundary("execute")
    methods = {name: dict(rate=fmean(r["rates"][name] for r in cases),
                          seconds=fmean(r["seconds"][name] for r in cases))
               for name in (*BASELINES, "custom")}
    return dict(n=len(cases), splits=sum(case["splits"] for case in cases), api_cny=0,
                cost=round(sum(t["cost"] for t in data["cases"]), 8), methods=methods,
                comparisons={name: _comparison(cases, name) for name in BASELINES}, cases=cases,
                source_hash=hashlib.sha256(source.encode()).hexdigest(), data_hash=data_hash,
                archive=data["archive"], sha256=data["sha256"], fingerprint=fingerprint(),
                bootstrap=dict(unit="task", repeats=10000, seed=1215), scoring="same_sandbox")
