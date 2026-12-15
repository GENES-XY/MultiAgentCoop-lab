"""The development examples and frozen test population are intentionally separate."""
import hashlib
import json
from pathlib import Path
import subprocess

from coop_search.shop import instance
from pilot.config import canonical, digest
from rts_lab import engine


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "output/paired_communication"
TOKENIZER = ROOT / ("output/trajectory_b/tokenizer-cache/models--Qwen--Qwen2.5-Coder-3B-Instruct/"
                    "snapshots/488639f1ff808d1d3d0ba301aef8c11461451ec5/tokenizer.json")
ARMS = ("S", "A", "M", "F")
MAPS = (
    ("obstacle", "8x8/basesWorkers8x8Obstacle.xml"),
    ("barracks", "8x8/basesWorkersBarracks8x8.xml"),
    ("escape", "letMeOut.xml"),
    ("base-only", "NoWhereToRun9x8.xml"),
    ("distant-resources", "BWDistantResources32x32.xml"),
    ("eight-bases", "EightBasesWorkers16x12.xml"),
)
SHOP_ACTIONS = ("short", "work", "swap_first", "swap_last")
FIXED = {"rts": "balanced", "shop": "work"}
FRAME = 48
PACKET_MAX = 64
PROTOCOL = {
    "version": 1, "engine": engine.PIN, "arms": list(ARMS), "primary": "F-A",
    "secondary": ["F-M", "F-S", "F-fixed"], "repeats": 2, "directions": ["A<-B", "B<-A"],
    "opponents": ["transition", "balanced"], "sides": [0, 1], "tick": 128,
    "rts_followup_ticks": 256, "rts_cap": 2048, "shop_start": "ready",
    "shop_actions": list(SHOP_ACTIONS), "fixed": FIXED, "masked_and_facts_tokens": FRAME,
    "max_packet_tokens": PACKET_MAX, "max_completion_tokens": 96, "max_attempts": 720,
    "max_logical_requests": 648, "coverage_gate": .80, "legal_gate": .90,
    "practical_gain": {"rts": .05, "shop": .01}, "bootstrap_seed": 7611,
    "bootstrap_draws": 5000, "temperature": 0,
    "scope": "Eligible paired receipt decisions; terminal prefixes and infrastructure failures reported separately.",
    "presentation_example": "first eligible receipt in manifest order for each domain",
}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def freeze(path):
    maps = [{"id": name, "file": file, "seed": 7901 + i,
             "sha256": sha(engine.ROOT / "maps" / file)} for i, (name, file) in enumerate(MAPS)]
    orders = []
    for i in range(12):
        size, seed = (6 if i < 6 else 10), 17001 + i
        jobs = instance(seed, size)
        orders.append({"id": f"J{size}-{seed}", "size": size, "seed": seed,
                       "jobs": jobs, "sha256": digest(jobs)})
    body = {"protocol": PROTOCOL, "maps": maps, "orders": orders}
    envelope = {"sha256": digest(body), "body": body}
    if path.exists():
        if canonical(json.loads(path.read_text(encoding="utf8"))) != canonical(envelope):
            raise ValueError("Existing seal differs from the preregistration or its inputs")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf8") as f:
            json.dump(envelope, f, ensure_ascii=False, indent=2)
    return envelope


def load_seal(path):
    if not path.is_file():
        raise FileNotFoundError("Freeze the test population before running the pilot")
    return freeze(path)


def cases(body):
    for m in body["maps"]:
        for opponent in PROTOCOL["opponents"]:
            for side in PROTOCOL["sides"]:
                yield {"domain": "rts", "cluster": m["id"], "id": f"rts/{m['id']}/{opponent}/{side}",
                       "map": m["file"], "opponent": opponent, "side": side, "seed": m["seed"]}
    for j in body["orders"]:
        yield {"domain": "shop", "cluster": j["id"], "id": "shop/" + j["id"],
               "jobs": j["jobs"], "seed": j["seed"]}


def build_engine(directory):
    """Check actual compiler inputs against git objects, including on Windows with CRLF."""
    git = ["git", "--git-dir=" + str(engine.ROOT / ".git")]
    if subprocess.check_output(git + ["rev-parse", "HEAD"], text=True).strip() != engine.PIN:
        raise ValueError("microRTS revision mismatch")
    files = subprocess.check_output(git + ["ls-tree", "-r", "HEAD", "--", "src", "lib",
                                           *["maps/" + file for _, file in MAPS]], text=True)
    checked = set()
    for line in files.splitlines():
        meta, name = line.split("\t", 1)
        if not name.endswith((".java", ".jar", ".xml")):
            continue
        raw = (engine.ROOT / name).read_bytes()
        variants = (raw,) if name.endswith(".jar") else (raw, raw.replace(b"\r\n", b"\n"))
        if all(hashlib.sha1(b"blob " + str(len(b)).encode() + b"\0" + b).hexdigest()
               != meta.split()[-1] for b in variants):
            raise ValueError("Unpinned engine input: " + name)
        checked.add(name)
    inputs = [*engine.ROOT.joinpath("src").rglob("*.java"), *engine.ROOT.joinpath("lib").glob("*.jar"),
              *[engine.ROOT / "maps" / file for _, file in MAPS]]
    if any(f.relative_to(engine.ROOT).as_posix() not in checked for f in inputs):
        raise ValueError("Untracked engine input")
    engine.BUILD = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    subprocess.run([engine.tool("javac"), "-encoding", "UTF-8", "-cp", str(engine.ROOT / "lib/*"),
                    "-sourcepath", str(engine.ROOT / "src"), "-d", str(directory), str(engine.BRIDGE)],
                   check=True, stdout=subprocess.PIPE)
    return subprocess.check_output([engine.tool("java"), "-version"], stderr=subprocess.STDOUT,
                                   text=True).splitlines()[0]
