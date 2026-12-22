"""Read-only snapshots. Authentication, if requested, stays in the CLI."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
import urllib.request

from pilot.config import canonical, digest
from .workbench import community as c
from .workbench.catalog import redact

REPO = "GENES-XY/MultiAgentCoop-lab"
MAX_BYTES = 96 * 1024
MAX_ITEMS = 200
PATTERN = re.compile(r"contributions/(\d{3})/([a-f0-9]{64})\.json", re.ASCII)


def path_for(item):
    return f"contributions/{item['challenge']}/{item['id']}.json"


def packet(item):
    return dict(format=c.FORMAT, items=[item], checksum=digest([item]))


def encode(item):
    return (canonical(packet(item)) + "\n").encode()


def validate(item):
    c.require(isinstance(item, dict) and item.get("kind") == "strategy", "仅接受单份策略。")
    c.validate(item, None)
    c.require(redact(item) == item and not re.search(
        r"(?i)(?:\b[a-z]:(?:\\\\|/)|/(?:users|home)/|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
        r"(?:github_pat_|gh[pousr]_|sk-)[a-z0-9_-]{12,}|[a-z0-9._+-]+@[a-z0-9.-]+\.[a-z]{2,})",
        canonical(item)), "请移除疑似密钥、邮箱或个人路径。")
    c.require(len(encode(item)) <= MAX_BYTES, "策略包超过 96 KiB。")


def decode(data, path=None):
    c.require(0 < len(data) <= MAX_BYTES, "文件为空或超过 96 KiB。")
    package = json.loads(data)
    c.require(isinstance(package, dict) and isinstance(package.get("items"), list)
              and len(package["items"]) == 1, "公开投稿仅包含一条策略，不含回执或日志。")
    item = package["items"][0]
    validate(item)
    c.require(package == packet(item), "投稿包摘要或字段不匹配。")
    if path is not None:
        c.require(path == path_for(item) and data == encode(item), "请使用 CLI 生成的规范文件名和内容。")
    return item


def read_file(path):
    with Path(path).open("rb") as f:
        return f.read(MAX_BYTES + 1)


def _get(url, limit):
    request = urllib.request.Request(url, headers={"User-Agent": "Coop-Lab-Public-Sync"})
    with urllib.request.urlopen(request, timeout=12) as response:
        data = response.read(limit + 1)
    c.require(len(data) <= limit, "远程响应过大。")
    return data


def _remote(gh=None):
    def metadata(path, limit):
        endpoint = f"repos/{REPO}/git/{path}"
        if gh:
            return gh("GET", endpoint)
        return json.loads(_get("https://api.github.com/" + endpoint, limit))
    rev = metadata("ref/heads/main", 16384)["object"]["sha"]
    c.require(re.fullmatch("[a-f0-9]{40}", rev))
    tree = metadata(f"trees/{rev}?recursive=1", 2_000_000)
    c.require(tree["truncated"] is False, "远端目录未完整返回。")
    files = {}
    for entry in tree["tree"]:
        path = entry["path"]
        if path.startswith("contributions/") and entry["type"] != "tree":
            c.require(PATTERN.fullmatch(path) and entry["mode"] == "100644"
                      and entry["type"] == "blob" and 0 < entry["size"] <= MAX_BYTES, "公开目录格式错误。")
            files[path] = entry["sha"]
    return rev, files


def blob_id(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def snapshot(state):
    cache = state.directory / "public-results.json"
    if cache.exists():
        return json.loads(cache.read_bytes())
    examples = Path(__file__).resolve().parents[1] / "examples"
    items = [json.loads((examples / "community-shop.json").read_bytes())["items"][0]]
    items.extend(json.loads((examples / "agent-showcase.json").read_bytes()))
    for item in items:
        validate(item)
    return dict(origin="demo", revision=None, synced=None, items=items)


def sync(state, directory=None, *, gh=None):
    """Validate the whole update before replacing the previous snapshot."""
    if directory is None:
        rev, files = _remote(gh)
        c.require(len(files) <= MAX_ITEMS, "超过单次同步容量，请用本地目录复核。")
        if not files and not (state.directory / "public-results.json").exists():
            return dict(origin="demo", revision=rev, count=0)
        old = {path_for(i): encode(i) for i in snapshot(state)["items"]}
        items = []
        for path, sha in sorted(files.items()):
            data = old.get(path)
            if not data or blob_id(data) != sha:
                data = _get(f"https://raw.githubusercontent.com/{REPO}/{rev}/{path}", MAX_BYTES)
            c.require(blob_id(data) == sha, "远端文件与提交不符。")
            items.append(decode(data, path))
        origin = "github"
    else:
        folder = Path(directory)
        c.require(folder.is_dir(), "请指定 contributions 目录。")
        paths = sorted(p for p in folder.rglob("*") if not p.is_dir())
        c.require(0 < len(paths) <= MAX_ITEMS, "本地投稿目录为空或条目过多。")
        items = []
        for path in paths:
            c.require(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(folder.resolve()))
            items.append(decode(read_file(path), "contributions/" + path.relative_to(folder).as_posix()))
        origin, rev = "directory", digest([i["id"] for i in items])
    result = dict(origin=origin, revision=rev, synced=int(time.time()), items=items)
    with tempfile.NamedTemporaryFile(dir=state.directory, delete=False) as tmp:
        tmp.write(canonical(result).encode())
    try:
        os.replace(tmp.name, state.directory / "public-results.json")
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    return dict(origin=origin, revision=rev, count=len(items))


def select(state, ref):
    item = next((i for i in snapshot(state)["items"] if i["id"] == ref), None)
    c.require(item, "当前快照中未找到该策略，请重新选择。")
    validate(item)
    return item


def leaderboard(state, challenge=None):
    """Only a fresh local reproduction can rank a public claim, never an imported receipt."""
    data = snapshot(state)
    rows = []
    reviews = c.reviews(state)
    for item in data.pop("items"):
        if challenge and item["challenge"] != challenge:
            continue
        verdicts = []
        for review in reviews:
            if review["ref"] != item["id"]:
                continue
            job = state.job(review["job"])
            if c.eligible(job):
                verdicts.append(c.verdict(item["result"], c.summary(state, job)))
        status = ("different" if "different" in verdicts else
                  "matched" if "matched" in verdicts else verdicts[-1] if verdicts else "unverified")
        shop = item["challenge"] == "003"
        score = float(item["result"]["score"])
        gain = (float(item["result"]["base"]) - score) * (1 if shop else -1)
        sample = data["origin"] == "demo" or item["note"].startswith("【验收示例】")
        rows.append(dict(item=item, status=status, gain=round(gain, 6), rank=None, checks=len(verdicts),
                         sample=sample))
    rows.sort(key=lambda r: (r["item"]["challenge"], r["status"] != "matched",
                            -r["gain"], r["item"]["id"]))
    ranks = {}
    for r in rows:
        if r["status"] == "matched" and not r["sample"]:
            group = (r["item"]["challenge"], r["item"]["result"]["design"])
            values = ranks.setdefault(group, [])
            values.append(r["gain"])
            r["rank"] = values.index(r["gain"]) + 1
    return dict(**data, repo=REPO, rows=rows)
