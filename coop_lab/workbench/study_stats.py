"""One-step paired study. Independent units are never pooled across domains."""
from collections import defaultdict
from itertools import product
import random
from statistics import mean

PAIRS = [("full/plugin", "full/free"), ("full/plugin", "silent"), ("full/free", "silent")] + [
    ("full/"+arm, mask+"/"+arm) for arm in ("free","plugin") for mask in ("no_result","no_condition")]


def grouped(changes):
    cases = defaultdict(list)
    for row in changes:
        cases[row["root"], row["case"]].append(row["delta"])
    roots = defaultdict(list)
    for (root, _), values in cases.items():
        roots[root].append(mean(values))
    return {key: mean(values) for key, values in roots.items()}


def inference(values):
    n = len(values)
    if n < 6:
        return None, None
    rng = random.Random(7608)
    samples = sorted(sum(rng.choices(values,k=n))/n for _ in range(2000))
    # Two-sided exact paired sign-flip under joint sign symmetry, up to 12 roots.
    extreme = sum(abs(sum(v*s for v,s in zip(values,signs))) >= abs(sum(values))-1e-10
                  for signs in product((-1,1),repeat=n))
    return [samples[49],samples[1949]], extreme/(2**n)


def analyze(rows):
    comparisons=[]
    for left,right in PAIRS:
        changes=[]
        for row in rows:
            a,b=(row["arms"][k] for k in (left,right))
            unknown=a.get("unknown") or b.get("unknown")
            valid=not unknown and all(x["valid"] and x["delivery"] and not x["timeout"] for x in (a,b))
            changes.append(dict(root=row["root"],case=row["case"],rep=row["rep"],
                                delta=a["score"]-b["score"],valid=valid,
                                low=-100 if b.get("unknown") and a["action"]!=b["action"] else 0,
                                high=100 if a.get("unknown") and a["action"]!=b["action"] else 0,
                                same_input=a["input"]==b["input"],changed=a["action"]!=b["action"]))
        roots=grouped(changes)
        clean=grouped([x for x in changes if x["valid"]])
        ci,p=inference(list(roots.values()))
        bounds=[mean(grouped([dict(x,delta=x["delta"]+x[k]) for x in changes]).values()) for k in ("low","high")]
        comparisons.append(dict(bounds=bounds,left=left,right=right,changes=changes,roots=roots,delta=mean(roots.values()),
            clean_delta=mean(clean.values()) if clean else None,clean_roots=len(clean),
            excluded=sum(not x["valid"] for x in changes),ci=ci,p=p,adjusted=None,
            gains=sum(x["delta"]>0 for x in changes),losses=sum(x["delta"]<0 for x in changes),
            switches=sum(x["changed"] for x in changes),
            unstable=sum(x["same_input"] and x["changed"] for x in changes)))
    if comparisons[0]["p"] is not None:
        running=0
        for i,c in enumerate(sorted(comparisons[1:],key=lambda c:c["p"])):
            running=max(running,min(1,c["p"]*(len(PAIRS)-1-i)))
            c["adjusted"]=running
    return comparisons
