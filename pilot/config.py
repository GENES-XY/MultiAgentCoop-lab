import hashlib
import json
from pathlib import Path

import yaml


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def load_config(path):
    path = Path(path).resolve()
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    for key in ("dataset", "output"):
        cfg[key] = str((path.parent / cfg[key]).resolve())
    if set(cfg["splits"]) != {"sealed", "C", "P", "A", "B", "H"}:
        raise ValueError("Expected sealed/C/P/A/B/H splits")
    if any(not isinstance(n, int) or n < 1 for n in cfg["splits"].values()):
        raise ValueError("Split sizes must be positive integers")
    budget = cfg["budget"]
    if not 0 < budget["operating_cny"] <= budget["hard_cny"] <= 50:
        raise ValueError("Budget must satisfy 0 < operating <= hard <= 50 CNY")
    if sum(budget["stages"].values()) > budget["operating_cny"]:
        raise ValueError("Stage allocations exceed operating budget")
    if cfg["api"]["concurrency"] < 1 or cfg["executor"]["concurrency"] < 1:
        raise ValueError("Concurrency must be positive")
    if cfg["protocol"]["repair_attempts"] != 1:
        raise ValueError("This protocol permits exactly one repair opportunity")
    if any(k.lower() in {"api_key", "token", "password"} for k in cfg["api"]):
        raise ValueError("Credentials belong in environment variables, not config")
    if not cfg["api"]["base_url"].startswith("https://"):
        raise ValueError("Live API endpoint must use HTTPS")
    for model in cfg["models"].values():
        if min(model["input_price"], model["output_price"]) < 0 or model["max_tokens"] <= 0:
            raise ValueError("Invalid token limit or token prices")
    return cfg
