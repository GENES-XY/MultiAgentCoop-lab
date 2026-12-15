"""Build the one-check sandbox replay. Never import, run or publish any candidate."""
import gzip
import hashlib
from itertools import combinations
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKBENCH = ROOT / "coop_lab/workbench"
ARCHIVE = ROOT / "outputs/coop-lab/one-check-replica-1215"
OUTPUT = WORKBENCH / "selector_data.json.gz"


def project(observed, truth, exhibit):
    columns = observed["cols"]
    parent = observed["parent"]
    inputs, verification, checks = [], [], []
    if observed["key"] != truth["key"] or exhibit["parent"] != parent:
        raise ValueError("Task or original submission mismatch")
    for c, g in zip(columns, truth["cols"], strict=True):
        if c["key"] != g["key"] or len(c["visible"]) != 16:
            raise ValueError("Candidate outputs are misaligned")
        # Exactly the public observations available before choosing one input.
        disagreement = sum(a >= 0 and b >= 0 and a != b for a, b in combinations(c["visible"], 2))
        inputs.append(dict(id=c["slot"], size=c["length"], disagreement=disagreement, visible=c["visible"]))
        choice = max(range(16), key=lambda i: (c["flags"][i], observed["prior"][i], i == parent, -i))
        if choice != c["choice"]:
            raise ValueError("Sealed selection rule changed")
        verification.append(dict(choice=choice, matches=[i for i, yes in enumerate(c["flags"]) if yes],
                                 status=c["status"], seconds=c["time"]))
        checks.append({str(i): "pass" if ok else "wrong" if status == "ok" else status
                       for i, (ok, status, *_) in g["matched"].items()})
    if len(set(i["id"] for i in inputs)) != len(inputs):
        raise ValueError("Duplicate input id")
    needed = {str(parent)} | {str(v["choice"]) for v in verification}
    if not all(needed <= set(c) for c in checks):
        raise ValueError("Missing held-out verdict")
    demo = None
    for j, (seen, plan) in enumerate(zip(combinations(range(len(inputs)), len(inputs)//2),
                                          observed["plans"], strict=True)):
        if list(seen) != plan["visible"] or plan["q"] != max(seen, key=lambda i: inputs[i]["disagreement"]):
            raise ValueError("Sealed split or disagreement tie-break changed")
        if [inputs[i]["id"] for i in seen] == [c["slot"] for c in exhibit["cols"]]:
            demo = j
    if demo is None:
        raise ValueError("Missing example split")
    return dict(key=observed["key"], demo=demo, inputs=inputs, verification=verification,
                checks=checks, parent=parent, cost=observed["cost"])


def build():
    exhibit = json.loads((WORKBENCH / "static/one-check.json").read_bytes())
    demos = {c["key"]: c for c in exhibit["cases"]}
    names = ("observed.json.gz", "truth.json.gz")
    files = {name: (ARCHIVE / name).read_bytes() for name in names}
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    seal = json.loads((ARCHIVE / "seal.json").read_bytes())
    if hashes[names[0]] != seal[names[0]]:
        raise ValueError("Changed frozen observations")
    if any(h != exhibit["sources"]["sha256"][ARCHIVE.name + "/" + name] for name, h in hashes.items()):
        raise ValueError("Different source archive from one-check exhibit")
    observed, truth = [json.loads(gzip.decompress(files[name])) for name in names]
    cases = [project(r, t, demos[r["key"]]) for r, t in zip(observed, truth, strict=True)]
    if len(cases) != 311 or len({c["key"] for c in cases}) != 311 or sum(len(r["plans"]) for r in observed) != 21128:
        raise ValueError("Incomplete replica archive")
    return dict(archive=ARCHIVE.name, sha256=hashes, cases=cases)


if __name__ == "__main__":
    raw = json.dumps(build(), separators=(",", ":"), allow_nan=False).encode()
    with OUTPUT.open("wb") as dst, gzip.GzipFile(filename="", mode="wb", fileobj=dst, mtime=0) as stream:
        stream.write(raw)
    print(f"Wrote {OUTPUT.name} ({OUTPUT.stat().st_size} bytes)")
