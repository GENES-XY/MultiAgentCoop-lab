"""Count actual serialized message text with an explicitly identified local tokenizer."""
from functools import lru_cache
import json
from pathlib import Path
import subprocess
import sys

from pilot.config import canonical
from .protocol import FRAME, PACKET_MAX


class Counter:
    def __init__(self, path, python=None):
        self.path = Path(path).resolve()
        self.python = python or sys.executable

    def __enter__(self):
        self.proc = subprocess.Popen([self.python, "-B", "-u", str(Path(__file__).with_name("token_worker.py")),
                                      str(self.path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     text=True, encoding="utf8")
        try:
            self.version = self._read()
        except Exception:
            self.__exit__(None, None, None)
            raise
        return self

    def _read(self):
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("Local tokenizer unavailable. Install tokenizers or set --tokenizer-python.")
        return json.loads(line)

    @lru_cache(maxsize=2048)
    def count(self, value):
        self.proc.stdin.write(json.dumps(value, ensure_ascii=True) + "\n")
        self.proc.stdin.flush()
        return self._read()

    def __exit__(self, *exc):
        self.proc.stdin.close()
        self.proc.wait(timeout=15)
        self.proc.stdout.close()
        self.count.cache_clear()


def cards(opening, facts, count):
    action = "a=" + opening
    names = ("r", "u", "e") if "r" in facts else ("b", "c", "v")
    if set(names) != set(facts):
        raise ValueError("Unexpected evidence fields")

    def frame(mask):
        packet = action + "".join("|" + k + "=" + ("?" if mask else
            ("NA" if facts[k] is None else str(facts[k]))) for k in names)
        n = count(packet)
        if n > FRAME:
            raise ValueError("Evidence exceeds the frozen packet size")
        # The common case is one token per space + dot. Verify on the actual tokenizer.
        guess = FRAME - n
        for padding in [guess, *(i for i in range(PACKET_MAX + 1) if i != guess)]:
            trial = packet + " ." * padding
            if count(trial) == FRAME:
                return trial
        raise ValueError("Cannot match the fixed token frame on this tokenizer")

    if count(action) > PACKET_MAX:
        raise ValueError("Action exceeds packet limit")
    return {"S": None, "A": action, "M": frame(True), "F": frame(False)}


def messages(base, card):
    from .domains import SYSTEM
    h = base if card is None else {**base, "message": card}
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": canonical(h)}]
