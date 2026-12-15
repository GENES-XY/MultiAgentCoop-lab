"""Rebuild the offline exhibit from frozen, de-identified one-check results.

Run python scripts/build_one_check_showcase.py. Neither programs nor requests
are read. Only column-local output equivalence classes reach the browser.
"""
import csv
import gzip
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "outputs/coop-lab"
PILOT = RUNS / "one-check-exec-1215"
REPLICA = RUNS / "one-check-replica-1215"
DEST = ROOT / "coop_lab/workbench/static/one-check.json"
FEATURED = {"6.13": ("数轴上的礼物", [0, 1, 2, 5]), "9.4": ("网格问题", [0, 1, 2, 4])}


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def summary():
    # Full reports average over splits within each task, not exhibit examples.
    pilot = next(r for r in read_csv(PILOT / "comparisons.csv")
                 if r["group"] == "main" and r["mode"] == "program")
    standalone = next(r for r in read_csv(PILOT / "secondary.csv") if r["check"] == "standalone")
    program = next(r for r in read_csv(PILOT / "policies.csv") if r["mode"] == "program")
    ci = next(r for r in read_csv(PILOT / "intervals.csv")
              if r["group"] == "main" and r["contrast"] == "program_gap")
    rows = [dict(id="pilot", n=int(pilot["n"]), parent=float(pilot["parent"]),
                 random=float(pilot["random"]), diverse=float(pilot["diverse"]),
                 new=float(standalone["value"]), cost=float(program["cost"]),
                 win=float(pilot["wins"]), loss=float(pilot["losses"]),
                 delta=float(ci["pp"]), lo=float(ci["lo"]), hi=float(ci["hi"]))]
    groups = {r["group"]: r for r in read_csv(REPLICA / "summary.csv")}
    matched = {r["group"]: r for r in read_csv(REPLICA / "matched.csv")}
    gaps = {r["group"]: r for r in read_csv(REPLICA / "intervals.csv") if r["contrast"] == "gap"}
    for key in ("all", "high", "small"):
        r, m, gap, same = groups[key], matched[key], gaps[key], gaps["same_" + key]
        rows.append(dict(
            id=key, n=int(r["n"]), parent=float(r["parent"]), random=float(r["r_ok"]),
            diverse=float(r["d_ok"]), new=float(r["new"]), cost=float(r["cost"]),
            win=float(r["win"]), loss=float(r["loss"]), splits=int(r["splits"]),
            delta=float(gap["pp"]), lo=float(gap["lo"]), hi=float(gap["hi"]),
            matched=dict(parent=float(m["same_parent"]), random=float(m["same_r"]),
                         diverse=float(m["same_d"]), new=float(m["new"]),
                         delta=float(same["pp"]), lo=float(same["lo"]), hi=float(same["hi"]))))
    return rows


def pick_split(row):
    """Two curated teaching cases. Else pick by question hash, independent of scores."""
    if row["key"] in FEATURED:
        slots = FEATURED[row["key"]][1]
        return next(p for p in row["plans"] if [row["cols"][i]["slot"] for i in p["visible"]] == slots)
    return row["plans"][int(row["task"], 16) % len(row["plans"])]


def example(row, labels):
    cols, truth = row["cols"], labels["cols"]
    if row["key"] != labels["key"] or [c["key"] for c in cols] != [g["key"] for g in truth]:
        raise ValueError("Sealed column identifiers do not match")
    plan = pick_split(row)
    seen = plan["visible"]
    hold = [i for i in range(len(cols)) if i not in seen]
    parent = row["parent"]

    def passed(k):
        return all(truth[i]["judge"][k] for i in hold)

    result = []
    for j in seen:
        col = cols[j]
        choice = col["choice"]
        visible = col["visible"]
        # Only normal, non-empty disagreements count. A verifier returning an
        # empty answer may nevertheless confirm a candidate with empty output.
        pairs = sum(a >= 0 and b >= 0 and a != b for i, a in enumerate(visible) for b in visible[:i])
        checked = []
        for i in hold:
            ok, status, *_ = truth[i]["matched"][str(choice)]
            checked.append("pass" if ok else "wrong" if status == "ok" else status)
        result.append(dict(slot=col["slot"], size=col["length"], visible=visible, disagreement=pairs,
                           matches=[k for k, match in enumerate(col["flags"]) if match],
                           choice=choice, passed=passed(choice), correct=truth[j]["correct"],
                           status=col["status"], seconds=round(col["time"], 7), fuel=col["fuel"],
                           checked=checked))
    key = row["key"]
    return dict(key=key, title=FEATURED[key][0] if key in FEATURED else "任务 " + key,
                high=any(c["length"] >= 65536 for c in cols), parent=parent, prior=row["prior"],
                hold=[cols[i]["slot"] for i in hold], parent_ok=passed(parent),
                new_ok=all(truth[i]["correct"] for i in hold),
                random_ok=sum(c["passed"] for c in result) / len(result),
                selected=cols[plan["q"]]["slot"], diverse_ok=passed(cols[plan["q"]]["choice"]),
                cost=round(row["cost"], 8), source=row["source_status"], cols=result)


def matched_ledger(rows, truth, groups):
    """Use the same held-out runs as the matched rates, weighting each task equally."""
    ledger = {key: [0., 0.] for key in ("all", "high", "small")}
    for row, labels in zip(rows, truth, strict=True):
        cols = row["cols"]
        bucket = "high" if any(c["length"] >= 65536 for c in cols) else "small"
        for plan in row["plans"]:
            visible = plan["visible"]
            held = [c["matched"] for i, c in enumerate(labels["cols"]) if i not in visible]

            def passed(j):
                return all(c[str(cols[j]["choice"])][0] for c in held)

            gap = passed(plan["q"]) - sum(map(passed, visible)) / len(visible)
            for key in ("all", bucket):
                ledger[key][int(gap < 0)] += abs(gap) / len(row["plans"])
    for group in groups:
        if "matched" not in group:
            continue
        win, loss = ledger[group["id"]]
        if abs(100 * (win - loss) / group["n"] - group["matched"]["delta"]) > 1e-6:
            raise ValueError("Matched gain/loss counts disagree with the frozen paired estimate")
        group["matched"].update(win=round(win, 10), loss=round(loss, 10))


def build():
    inputs = [REPLICA / name for name in ("observed.json.gz", "truth.json.gz",
                                           "summary.csv", "matched.csv", "intervals.csv")]
    inputs.extend(PILOT / name for name in ("comparisons.csv", "secondary.csv", "policies.csv", "intervals.csv"))
    hashes = {p.relative_to(RUNS).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}
    seal = json.loads((REPLICA / "seal.json").read_bytes())
    if hashes[REPLICA.name + "/observed.json.gz"] != seal["observed.json.gz"]:
        raise ValueError("Observed decisions differ from the original seal")
    rows, truth = (json.loads(gzip.decompress(path.read_bytes())) for path in inputs[:2])
    cases = [example(r, t) for r, t in zip(rows, truth, strict=True)]
    if len({r["key"] for r in cases}) != len(cases) or len(cases) != 311:
        raise ValueError("Expected 311 distinct tasks")
    cases.sort(key=lambda c: (c["key"] not in FEATURED, *map(int, c["key"].split("."))))
    groups = summary()
    matched_ledger(rows, truth, groups)
    return dict(cases=cases, summary=groups,
                sources=dict(pilot=PILOT.name, replica=REPLICA.name, sha256=hashes,
                             candidates="Qwen2.5-7B-Instruct", verifier="DeepSeek-V4.1-Flash-1017"))


if __name__ == "__main__":
    data = build()
    DEST.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")
    print(f"Wrote {len(data['cases'])} examples to {DEST}")
