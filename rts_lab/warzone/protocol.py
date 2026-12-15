"""The pre-registered pilot and the complete information boundary seen by a learner."""
from itertools import product

from pilot.config import canonical, digest

VERSION = "wz-postgame-v1"
ROUTES = ("generic", "hover", "turtle")
BASES = ("small", "advanced")
ARMS = ("S", "A", "M", "F")
SOURCE_MAPS = ("DustyMaze-FFA", "Sk-Mountain")
TEST_MAPS = ("Sk-Rush", "Sk-Valley")
MISSING = "NA--"  # Four ASCII bytes and two V4.1 tokens, independent of the hidden value.
MENU = {"generic": "general-purpose", "hover": "hover mobility", "turtle": "defensive"}
UPDATE = (
    "Independently revise your handbook after a completed three-player game. "
    "A droid count, when available, counts all living droids including constructors. "
    f"The four-character field '{MISSING}' means unavailable. Use only the given evidence. "
    "Return JSON with exactly two rules in 'rules', one per base (small, advanced). "
    "Each rule has base, route, why (at most 120 characters), refs (a list of up to "
    "four evidence IDs you actually used). Keep a route when the evidence is weak."
)
READ = (
    "Choose one route before a fresh game using only your handbook and the public "
    "starting base. Return JSON with 'route' and optionally 'rule' (the cited base, "
    "small or advanced). Choose from the supplied menu."
)


def design():
    sources = []
    for i, (name, base) in enumerate(product(SOURCE_MAPS, BASES)):
        routes = ROUTES[i % 3:] + ROUTES[:i % 3]
        sources.append(game("src-" + str(i + 1), name, base, i, routes, 0))
    tests = []
    for mi, name in enumerate(TEST_MAPS):
        for bi, base in enumerate(BASES):
            for seat, route, rep in product(range(4), ROUTES, (1, 2)):
                key = f"test-{mi}-{bi}-{seat}-{route}-{rep}"
                tests.append(game(key, name, base, seat, (route, "hover", "turtle"), rep))
    # Fixed, interleaved order; do not let earlier results choose subsequent runs.
    tests.sort(key=lambda case: digest([VERSION, case["id"]]))
    students = [f"{case['id']}/p{slot}" for case in sources for slot in range(1, 4)]
    selected = sorted(students, key=lambda sid: digest([VERSION, "repeat", sid]))[:6]
    diagnostics = {sid: BASES[i % 2] for i, sid in enumerate(selected)}
    return dict(version=VERSION, sources=sources, tests=tests, diagnostics=diagnostics)


def game(key, name, base, rotation, routes, rep):
    return dict(id=key, map=name, base=base, rotation=rotation, routes=list(routes),
                replicate=rep, limit_minutes=60)


def game_config(case):
    c = dict(challenge=dict(version=2, name="Postgame FFA", map=case["map"],
                            maxPlayers=4, powerLevel=1, bases=BASES.index(case["base"]) + 2,
                            alliances=0, scavengers=0, difficulty="Medium"))
    rot = case["rotation"]
    c["player_0"] = dict(team=3, position=(3 + rot) % 4, spectator=True)
    for slot, route in enumerate(case["routes"], 1):
        c[f"player_{slot}"] = dict(team=slot - 1, position=(slot - 1 + rot) % 4,
                                   difficulty="Medium", ai=f"multiplay/skirmish/nb_{route}.js")
    return c


def learner_order(case):
    return sorted(range(1, 4), key=lambda slot: digest([VERSION, case["id"], slot]))


def initial(route):
    return {"rules": [dict(base=base, route=route, why="Initial route.", refs=[]) for base in BASES]}


def number(value):
    if value is None:
        return MISSING
    if type(value) is not int or not 0 <= value <= 9999:
        raise ValueError("droid count outside frozen field range")
    return f"{value:04d}"


def review_input(case, outcome, slot, arm):
    if arm not in ARMS:
        raise ValueError("unknown review arm")
    order = learner_order(case)
    cards = {i: f"P{order.index(i) + 1}" for i in order}
    own = outcome["players"][str(slot)]
    facts = {"self": dict(card=cards[slot], route=own["route"], droids10=number(own["droids"])),
             "outcome": cards.get(outcome["winner"], "no_unique_winner")}
    board = {}
    for i in order:
        if i == slot or arm == "S":
            continue
        peer = outcome["players"][str(i)]
        board[cards[i] + ".route"] = peer["route"]
        if arm in ("M", "F"):
            board[cards[i] + ".droids10"] = number(peer["droids"]) if arm == "F" else MISSING
    return dict(base=case["base"], menu=MENU, initial=initial(own["route"]), facts=facts, board=board)


def read_input(book, base):
    return dict(handbook=book, public_base=base, menu=MENU)


def messages(instruction, packet):
    return [{"role": "system", "content": instruction},
            {"role": "user", "content": canonical(packet)}]


def validated_book(obj, packet):
    if not isinstance(obj, dict) or set(obj) != {"rules"} or not isinstance(obj["rules"], list):
        raise ValueError("book_schema")
    rules = obj["rules"]
    allowed = set(packet["facts"]) | set(packet["board"])
    if len(rules) != 2:
        raise ValueError("rule_count")
    by_base = {}
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) != {"base", "route", "refs", "why"}:
            raise ValueError("rule_schema")
        base, refs, why = rule["base"], rule["refs"], rule["why"]
        if base not in BASES or rule["route"] not in ROUTES or base in by_base:
            raise ValueError("rule_base_or_route")
        if not isinstance(why, str) or len(why) > 120 or not isinstance(refs, list) or len(refs) > 4:
            raise ValueError("rule_text_or_refs")
        if not all(isinstance(ref, str) and ref in allowed for ref in refs):
            raise ValueError("invisible_evidence")
        by_base[base] = rule
    return {"rules": [by_base[b] for b in BASES]}


def validated_move(obj):
    if (not isinstance(obj, dict) or "route" not in obj or set(obj) - {"route", "rule"}
            or obj["route"] not in ROUTES or obj.get("rule") not in (*BASES, None)):
        raise ValueError("decision_schema")
    return dict(route=obj["route"], rule=obj.get("rule"))
