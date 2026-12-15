"""Run the official game in a fresh spectator profile and read completed matches only."""
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path
from zipfile import ZipFile, ZipInfo

from pilot.config import canonical, digest
from .protocol import BASES, ROUTES, SOURCE_MAPS, TEST_MAPS, game_config

MOD = "postgame-isolation"
MP_ROOT = "multiplay/skirmish/"
EVENTS = MP_ROOT + "nb_includes/_events.js"
CALL = re.compile(r"\b(chat|quickChat|addBeacon|removeBeacon)\s*\(")
EVENT = re.compile(r"(function\s+(eventChat|eventBeacon|eventBeaconRemoved)\s*\([^)]*\)\s*)\{[^{}]*\}")
HELPER = """
var pgMuted = {eventChat:0,eventBeacon:0,eventBeaconRemoved:0,outgoing:0};
function pgBlockedSend() { pgMuted.outgoing++; return false; }
"""


def sha_file(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def prepare_mod(mp, target):
    """Only rewrite communication calls/callbacks; fail closed on unexpected callback layout."""
    modified, routes, audit = {}, {}, {}
    with ZipFile(mp) as src:
        names = [n for n in src.namelist() if n.startswith(MP_ROOT + "nb_") and n.endswith(".js")]
        for name in sorted(names):
            original = src.read(name)
            script = original.decode("utf-8")
            if name in [MP_ROOT + "nb_" + route + ".js" for route in ROUTES]:
                routes[name] = hashlib.sha256(original).hexdigest()
                if 'NB_INCLUDES + "_main.js"' not in script:
                    raise ValueError("unexpected NullBot entry point")
            counts = {}
            if name == EVENTS:
                handlers = EVENT.findall(script)
                if sorted(m[1] for m in handlers) != ["eventBeacon", "eventBeaconRemoved", "eventChat"]:
                    raise ValueError("unexpected NullBot receiver functions")
                script = EVENT.sub(lambda m: m[1] + "{ pgMuted." + m[2] + "++; }", script)
                script += HELPER
            for key in CALL.findall(script):
                counts[key] = counts.get(key, 0) + 1
            script = CALL.sub("pgBlockedSend(", script)
            if script.encode() != original:
                modified[name] = script.encode()
                audit[name] = dict(before=hashlib.sha256(original).hexdigest(),
                                   after=hashlib.sha256(modified[name]).hexdigest(), outgoing_sites=counts)
        tail = src.read(MP_ROOT + "nb_includes/_main.js")
        if b'_events.js' not in tail or EVENTS not in modified or len(routes) != 3:
            raise ValueError("shared event hooks absent from NullBot include chain")
    if not any(x["outgoing_sites"] for x in audit.values()):
        raise ValueError("expected NullBot sender sites missing")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(target, "w") as out:
        for name, data in sorted(modified.items()):
            out.writestr(ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0)), data)
    return dict(mod_sha256=sha_file(target), patched=audit, entry_sha256=routes)


def _players(report, config):
    rows = report["playerData"]
    players = {p["index"]: p for p in rows}
    if len(rows) != 4 or set(players) != {0, 1, 2, 3}:
        raise ValueError("incomplete FFA players")
    for slot, p in players.items():
        seat = config[f"player_{slot}"]
        if (p["position"], p["team"]) != (seat["position"], seat["team"]):
            raise ValueError("FFA seat/team mismatch")
        if slot:
            if p.get("ai") != dict(difficulty=2, scriptName=seat["ai"].split("/")[-1]):
                raise ValueError("AI script or difficulty mismatch")
        elif p.get("ai") or any(p[k] != 0 for k in ("droids", "structs", "droidsBuilt", "structuresBuilt")):
            raise ValueError("active spectator")
    return players


def parse_log(path, case, *, guarded=True):
    config = game_config(case)
    frames, final = [], None
    for line in Path(path).read_bytes().splitlines():
        match = re.search(rb"__REPORT(extended)?__(.*?)__ENDREPORT\1__", line) if b"__REPORTextended__" in line else None
        if match:
            if final is not None:
                raise ValueError("duplicate terminal record")
            final = json.loads(match[2].decode("utf-8", "replace"))
        elif b"__REPORT__" in line:
            data = line.split(b"__REPORT__", 1)[1].partition(b"__ENDREPORT__")
            if not data[1] or final is not None:
                raise ValueError("invalid periodic record")
            frames.append(json.loads(data[0].decode("utf-8", "replace")))
    if final is None or "endDate" not in final:
        raise ValueError("match has not settled")
    game = final["game"]
    expected = dict(version="4.7.0", mapName=case["map"], maxPlayers=4, alliancesType=0,
                    scavengers=0, powerType=1, baseType=BASES.index(case["base"]) + 1,
                    gameLimit=case["limit_minutes"] * 60000)
    if any(game.get(k) != v for k, v in expected.items()) or game.get("cheated") is not False:
        raise ValueError("game rules or version mismatch")
    mods = game.get("mods", "")
    if guarded and mods not in (MOD, MOD + ".wz"):
        raise ValueError(f"isolating mod not exclusively loaded: {mods!r}")
    end = game["timeGameEnd"]
    if type(end) is not int or end <= 0 or final["gameTime"] < end or type(game.get("timeout")) is not bool:
        raise ValueError("invalid game termination")
    players = _players(final, config)
    winners = [slot for slot in (1, 2, 3) if players[slot]["usertype"] == "winner"]
    roles = [players[i]["usertype"] for i in (1, 2, 3)]
    if (len(winners) > 1 or any(role not in ("winner", "loser", "contender") for role in roles)
            or (not game["timeout"] and sorted(roles) != ["loser", "loser", "winner"])):
        raise ValueError("unsettled or contradictory outcome")
    times = [row["gameTime"] for row in frames]
    if times != sorted(set(times)) or any(t > final["gameTime"] for t in times):
        raise ValueError("out of order game frames")
    frame = next((row for row in frames if 600000 <= row["gameTime"] <= min(end, 660000)), None)
    sampled = {}
    if frame is not None:
        if any(frame["game"].get(k) != v for k, v in expected.items()) or frame["game"].get("startDate") != game.get("startDate"):
            raise ValueError("sample frame is from a different game")
        sampled = _players(frame, config)
        if any(type(sampled[i]["droids"]) is not int or not 0 <= sampled[i]["droids"] <= 9999 for i in (1, 2, 3)):
            raise ValueError("invalid observation")
    return dict(winner=winners[0] if winners else None, timeout=game["timeout"], end_ms=end,
                frame_ms=frame["gameTime"] if frame else None,
                missing=None if frame else ("early_finish" if end < 600000 else "missing_frame"),
                players={str(i): dict(route=case["routes"][i - 1], droids=sampled[i]["droids"] if frame else None)
                         for i in (1, 2, 3)}, log_sha256=sha_file(path), mods=mods)


def audit_maps(mp):
    maps = {}
    with ZipFile(mp) as src:
        catalog = src.read("addon.lev").decode().replace("\r", "")
        for name in (*SOURCE_MAPS, *TEST_MAPS):
            block = re.search(r"(?ms)^level[ \t]+" + re.escape(name) + r"[ \t]*\n(.*?)(?=^level|\Z)", catalog)
            if not block or not re.search(r"(?m)^players[ \t]+4[ \t]*$", block[1]):
                raise ValueError(f"four-seat map not found: {name}")
            gam = re.search(r'(?m)^game\s+"([^"]+)"', block[1])[1]
            files = [f for f in src.namelist() if f == gam or (f.startswith(gam[:-4] + "/") and not f.endswith("/"))]
            if gam not in files or not any(gam[:-4] + suffix in files for suffix in ("/game.map", "/game.js")):
                raise ValueError(f"incomplete map assets: {name}")
            maps[name] = digest({f: hashlib.sha256(src.read(f)).hexdigest() for f in sorted(files)})
    return maps


def probe_guard(mod):
    # Exercise the actual generated JS, with fatal traps at the strategy/delivery boundary.
    with ZipFile(mod) as archive:
        events = archive.read(EVENTS).decode()
        chat = archive.read(MP_ROOT + "nb_includes/chat.js").decode()
    probe = """
const vm = require('node:vm');
const source = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const results = [];
for (const role of ['generic','hover','turtle']) {
  const ctx = vm.createContext({});
  vm.runInContext(source.chat + '\\n' + source.events, ctx);
  for (const f of ['chat','addBeacon','removeBeacon','handleChatMessage','noticeBeacon','unnoticeBeacon']) {
    ctx[f] = () => { throw Error('message reached ' + f); };
  }
  vm.runInContext("eventChat(2,1,'!nb who');eventChat(2,1,'!nb power');" +
      "eventBeacon(10,20,2,1);eventBeaconRemoved(2,1);pgBlockedSend(2,'test');", ctx);
  results.push({route:role, ...ctx.pgMuted});
}
process.stdout.write(JSON.stringify(results));
"""
    result = subprocess.run(["node", "-e", probe], input=canonical(dict(chat=chat, events=events)),
                            text=True, capture_output=True, timeout=15,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise ValueError("NullBot communication injection check failed")
    expected = [dict(route=r, eventChat=2, eventBeacon=1, eventBeaconRemoved=1, outgoing=1) for r in ROUTES]
    if json.loads(result.stdout) != expected:
        raise ValueError("unexpected communication hook counts")
    return expected


def install(exe, mp, root):
    exe, mp = Path(exe).resolve(strict=True), Path(mp).resolve(strict=True)
    root = Path(root)
    mod = root / "engine" / (MOD + ".wz")
    audit = prepare_mod(mp, mod)
    base = mp.with_name("base.wz")
    return exe, mod, dict(exe_sha256=sha_file(exe), mp_sha256=sha_file(mp),
                          base_sha256=sha_file(base), map_sha256=audit_maps(mp),
                          injection=probe_guard(mod), **audit)


def play(exe, mod, root, case, timeout=900):
    root = Path(root).resolve()
    folder = root / "games" / case["id"]
    folder.mkdir(parents=True, exist_ok=True)
    config = game_config(case)
    attempts = sorted(folder.glob("attempt-*"))
    profile = folder / f"attempt-{len(attempts) + 1:03d}"
    profile.mkdir()
    (profile / "tests").mkdir()
    (profile / "tests" / "case.json").write_text(canonical(config), encoding="utf-8")
    dest = profile / "mods" / "4.7.0" / "autoload" / mod.name
    dest.parent.mkdir(parents=True)
    dest.write_bytes(mod.read_bytes())
    started = time.monotonic()
    args = [str(exe), f"--configdir={profile}", "--skirmish=case.json", "--autogame",
            "--headless", "--nosound", "--gamelog-output=log", "--gamelog-outputkey=playerposition",
            "--gamelog-frameinterval=60", f"--gametimelimit={case['limit_minutes']}"]
    allowed = ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "HOME", "LANG", "USERPROFILE",
               "LOCALAPPDATA", "APPDATA", "XDG_RUNTIME_DIR")
    env = {k: os.environ[k] for k in allowed if k in os.environ}
    with (profile / "process.log").open("wb") as out:
        ret = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                             env=env, cwd=exe.parent, timeout=timeout,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if ret.returncode:
        raise RuntimeError(f"engine exit {ret.returncode} in {profile}")
    logs = [p for p in (profile / "logs").glob("*") if p.is_file() and b"__REPORTextended__" in p.read_bytes()]
    replays = list((profile / "replay" / "skirmish").glob("*.wzrp"))
    if len(logs) != 1 or len(replays) != 1 or not replays[0].stat().st_size:
        raise ValueError(f"missing unique terminal log/replay in {profile}")
    outcome = parse_log(logs[0], case)
    return dict(**outcome, kind="native", log=str(logs[0].relative_to(root)),
                replay=str(replays[0].relative_to(root)), replay_sha256=sha_file(replays[0]),
                config_sha256=digest(config), wall_seconds=round(time.monotonic() - started, 3))
