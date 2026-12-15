"""Pinned Java engine; recovery re-executes the prefix including both policies."""
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from pilot.config import digest

PIN="72f2fd94039adf3323f4591947e98661a572f927"
MODES=("economy","tempo","balanced","transition")
ROOT=Path(os.environ.get("MICRORTS_HOME",".rts-engine")).resolve()
BUILD=Path("build/rts").resolve()
BRIDGE=Path(__file__).with_name("Bridge.java")
MAPS={"dev":["8x8/basesWorkers8x8.xml","16x16/basesWorkers16x16.xml"],
      "T1":["8x8/TwoBasesWorkers8x8.xml","12x12/basesWorkers12x12.xml"],
      "T2":["12x12/complexBasesWorkers12x12.xml","16x16/TwoBasesBarracks16x16.xml"],
      "diag":["8x8/FourBasesWorkers8x8.xml","barricades24x24.xml"]}
PANELS={"map":["DoubleGame24x24.xml","GardenOfWar64x64.xml"],
        "opponent":["8x8/ThreeBasesWorkers8x8.xml","12x12/SixBasesWorkers12x12.xml"],
        "both":["chambers32x32.xml","itsNotSafe.xml"]}


def tool(name):
    home=os.environ.get("JAVA_HOME")
    return str(Path(home)/"bin"/name) if home else shutil.which(name) or name


def prepare():
    rev=subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD"],text=True).strip()
    dirty=subprocess.check_output(["git","-C",str(ROOT),"status","--porcelain","--untracked-files=no"],text=True)
    if rev!=PIN or dirty: raise ValueError("microRTS checkout must be clean and pinned: "+PIN)
    BUILD.mkdir(parents=True,exist_ok=True)
    subprocess.run([tool("javac"),"-encoding","UTF-8","-cp",str(ROOT/"lib/*"),"-sourcepath",str(ROOT/"src"),"-d",str(BUILD),str(BRIDGE)],check=True)
    return {"sha":rev,"jdk":subprocess.check_output([tool("java"),"-version"],stderr=subprocess.STDOUT,text=True).splitlines()[0],
            "source":digest([p.read_bytes().hex() for p in sorted(BRIDGE.parent.glob("*.py"))]+[BRIDGE.read_bytes().hex()]),
            "maps":{m:hashlib.sha256((ROOT/"maps"/m).read_bytes()).hexdigest() for maps in [*MAPS.values(),*PANELS.values()] for m in maps}}


class Engine:
    def __enter__(self):
        cp=os.pathsep.join([str(BUILD),str(ROOT/"lib/*")])
        self.proc=subprocess.Popen([tool("java"),"-Xmx400m","-cp",cp,"Bridge"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,encoding="utf8")
        return self
    def __exit__(self,*exc):
        self.proc.stdin.close()
        self.proc.wait(timeout=20)
        self.proc.stdout.close()
    def send(self,obj):
        self.proc.stdin.write(json.dumps(obj)+"\n");self.proc.stdin.flush()
        line=self.proc.stdout.readline()
        if not line: raise RuntimeError("Engine exited before emitting a state")
        return json.loads(line)
    def start(self,c):
        return self.send(dict(map=str(ROOT/"maps"/c["map"]),seed=c["seed"],cap=2048,stride=256))
    def step(self,moves):
        return self.send(dict(zip(("p0","p1"),moves)))


def observation(s,side):
    b=s["board"]; g=b["pgs"]
    return {"tick":b["time"],"size":[g["width"],g["height"]],"terrain":g["terrain"],
            "players":[{"role":"own" if p["ID"]==side else "other","resources":p["resources"]} for p in g["players"]],
            "units":[[u["type"],("neutral" if u["player"]<0 else "own" if u["player"]==side else "other"),
                      u["x"],u["y"],u["resources"],u["hitpoints"]] for u in g["units"]]}


def game(eng,c,decide):
    s=eng.start(c); hashes=[digest(s)]; moves=[]; notes=[]
    while not s["done"]:
        pair,note=decide(s,len(moves))
        if len(pair)!=2 or not all(m in MODES for m in pair): raise ValueError("invalid controller")
        s=eng.step(pair)
        hashes.append(digest(s));moves.append(pair);notes.append(note)
    return dict(case=c,hashes=hashes,moves=moves,notes=notes,winner=s["winner"],timeout=not s["natural"],ticks=s["board"]["time"])


def restore(eng,record,n):
    if not 0<=n<=len(record["moves"]): raise ValueError("checkpoint outside record")
    s=eng.start(record["case"])
    for i in range(n+1):
        if digest(s)!=record["hashes"][i]: raise ValueError(f"replay divergence at step {i}")
        if i<n: s=eng.step(record["moves"][i])
    return s


def score(g):
    return .5 if g["winner"]==-1 else float(g["winner"]==g["case"]["side"])
