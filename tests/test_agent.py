"""Offline integration tests. No GitHub write credentials, live models or network needed."""
import base64
import json
from pathlib import Path
import subprocess
import tempfile
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from coop_lab import agent, exchange as ex, review, submission
from coop_lab.hub import sandbox
from coop_lab.workbench import community as c
from coop_lab.workbench.server import make_server
from coop_lab.workbench.state import State


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = json.loads((ROOT / "examples/community-shop.json").read_bytes())["items"][0]


def call(root, *args):
    return agent.dispatch(agent.parser().parse_args(["--root", str(root), *map(str, args)]))


@pytest.fixture(scope="module")
def author(tmp_path_factory):
    root = tmp_path_factory.mktemp("author")
    policy = root / "first.py"
    policy.write_text(SAMPLE["strategy"]["source"], encoding="utf-8")
    run = call(root, "experiment", "run", "--challenge", "003", "--strategy", policy)
    assert run["api_cny"] == 0 and run["comparison"]["gain"] < 0
    data = call(root, "contribution", "export", "--job", run["job"], "--author", "Example",
                "--note", "离线复验")
    return root, run, data, ex.decode(Path(data["file"]).read_bytes(), data["plan"]["path"])


def test_iterate_compare_and_share(author, tmp_path):
    root, first, data, item = author
    assert len(call(root, "challenges", "list")) == 5
    assert call(root, "challenges", "show", "003")["direction"] == "min"
    recipe = ["--challenge", "003", "--strategy", ROOT/"examples/shop_shortest.py"]
    assert call(root, "experiment", "preview", *recipe)["passed"]
    new = call(root, "experiment", "run", *recipe, "--parent", first["job"])
    assert new["comparison"]["gain"] == pytest.approx(73.666667)
    assert sum(new["comparison"][k] for k in ("better", "worse", "tied")) == 6
    assert new == call(root, "experiment", "analyze", "--job", new["job"], "--against", first["job"])
    assert first["version"] in {v["parent"] for v in call(root, "experiment", "history", "003")}
    with pytest.raises(ValueError):
        call(root, "experiment", "run", "--challenge", "004", "--strategy", recipe[-1], "--parent", first["job"])
    assert call(tmp_path, "sync", "--from-dir", root/"outbox/contributions")["count"] == 1
    assert not State(tmp_path).jobs()
    assert not call(tmp_path, "leaderboard", "003")["rows"][0]["rank"]
    with pytest.raises(ValueError):
        call(tmp_path, "contribution", "verify", "--id", item["id"], "--author", "ExAmple")
    verified = call(tmp_path, "contribution", "verify", "--id", item["id"], "--author", "Peer",
                    "--out", tmp_path/"receipt.json")
    assert verified["job"] != first["job"] and verified["verdict"] == "matched"
    assert call(tmp_path, "leaderboard", "003")["rows"][0]["rank"] == 1
    receipt = json.loads((tmp_path/"receipt.json").read_bytes())
    assert c.receive(State(root), receipt) == item
    call(root, "sync", "--from-dir", root/"outbox/contributions")
    assert not call(root, "leaderboard", "003")["rows"][0]["rank"]  # imported review is not local
    with pytest.raises(ValueError):
        call(tmp_path, "contribution", "submit", "--file", data["file"])
    with pytest.raises(ValueError):
        agent.write_once(data["file"], b"overwrite")
    assert ex.decode(ex.read_file(data["file"])) == item


def test_real_git_candidate_and_isolation_contract(author, tmp_path, monkeypatch):
    _, _, _, item = author
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()
    git("init", "-q")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Local test")
    git("config", "core.autocrlf", "false")
    git("config", "commit.gpgsign", "false")
    git("commit", "--allow-empty", "-m", "base")
    base = git("rev-parse", "HEAD")
    dest = tmp_path / ex.path_for(item)
    dest.parent.mkdir(parents=True)
    def commit(path, data):
        path.write_bytes(data)
        git("add", "--", str(path))
        git("commit", "-m", "submission")
        return git("rev-parse", "HEAD")
    head = commit(dest, ex.encode(item))
    assert review.candidate(tmp_path, base, head, "Example") == item
    with pytest.raises(ValueError):
        review.candidate(tmp_path, base, head, "different")
    with pytest.raises(ValueError):
        review.candidate(tmp_path, base, commit(dest, b"{}"), "Example")
    with pytest.raises(ValueError):
        review.candidate(tmp_path, base, commit(tmp_path/"ignore.py", b""), "Example")
    monkeypatch.setattr(sandbox, "invoke", lambda *args: b"offline")
    with pytest.raises(ValueError):
        review.check(item, "image")
    def local_pack(image, payload, log):
        if payload is None:
            return b"ready\n"
        post, original = json.loads(payload)
        assert post["kind"] == "review" and original == item
        with tempfile.TemporaryDirectory() as d:
            return sandbox.pack(Path(d) / "job", post, original)
    monkeypatch.setattr(sandbox, "invoke", local_pack)
    assert review.check(item, "image")["verdict"] == "matched"


def test_public_smoke_is_verified_but_unranked(tmp_path):
    demo = c.entry("strategy", "Author", "003", strategy=SAMPLE["strategy"], note="【验收示例】测试",
                   result=SAMPLE["result"])
    path = tmp_path / ex.path_for(demo)
    path.parent.mkdir(parents=True)
    path.write_bytes(ex.encode(demo))
    call(tmp_path, "sync", "--from-dir", tmp_path/"contributions")
    call(tmp_path, "contribution", "verify", "--id", demo["id"], "--author", "Peer")
    row = call(tmp_path, "leaderboard", "003")["rows"][0]
    assert row["status"] == "matched" and row["sample"] and row["rank"] is None


def test_bad_scores_do_not_rank(tmp_path):
    claim = c.entry("strategy", "Author", "003", strategy=SAMPLE["strategy"], note="wrong score",
                    result=dict(SAMPLE["result"], score="1.000000"))
    path = tmp_path / ex.path_for(claim)
    path.parent.mkdir(parents=True)
    path.write_bytes(ex.encode(claim))
    call(tmp_path, "sync", "--from-dir", tmp_path/"contributions")
    result = call(tmp_path, "contribution", "verify", "--file", path, "--author", "Peer")
    assert result["verdict"] == "different"
    row = call(tmp_path, "leaderboard")["rows"][0]
    assert row["status"] == "different" and row["rank"] is None


def test_github_preview_fork_resume_and_no_worktree_writes(author, monkeypatch):
    root, _, data, item = author
    posted = []
    files = {}
    repo = "repos/" + ex.REPO
    base = "a"*40
    def fake(method, path, body=None, missing=False):
        if method == "GET":
            if path == "user":
                return {"login": "Example"}
            if path.endswith("/git/ref/heads/main"):
                return {"object": {"sha": base}}
            if "/compare/" in path:
                return {"ahead_by": 1, "files": [files["entry"]]}
            if "/pulls?" in path:
                return files.get("pr", [])
            if "/contents/" in path:
                return None
            if "/git/ref/" in path:
                return files.get("ref")
            return files.get("fork")
        posted.append((method, path))
        if path.endswith("/forks"):
            files["fork"] = dict(parent=dict(full_name=ex.REPO), full_name="Example/MultiAgentCoop-lab")
        elif path.endswith("/git/refs"):
            assert body["sha"] == base and body["ref"].startswith("refs/heads/coop/")
            files["ref"] = {"object": {"sha": base}}
        elif "/contents/" in path:
            assert path.endswith(ex.path_for(item))
            raw = base64.b64decode(body["content"])
            assert raw == ex.encode(item)
            files["entry"] = dict(status="added", filename=ex.path_for(item), sha=ex.blob_id(raw))
            files["ref"] = {"object": {"sha": "b"*40}}
        else:
            assert path == repo + "/pulls" and body["base"] == "main"
            files["pr"] = [dict(html_url="https://github.com/" + ex.REPO + "/pull/42")]
            return files["pr"][0]
    monkeypatch.setattr(submission, "github", fake)
    monkeypatch.setattr(submission.time, "sleep", lambda _: None)
    args = ["contribution", "submit", "--file", data["file"]]
    assert not call(root, *args)["published"] and not posted
    with pytest.raises(ValueError):
        call(root, *args, "--publish")
    assert not posted
    first = call(root, *args, "--publish", "--create-fork")
    assert first["url"].endswith("/42") and len(posted) == 4
    assert call(root, "contribution", "submit", "--id", item["id"], "--publish") == first
    assert len(posted) == 4
    files["entry"]["sha"] = "0"*40
    with pytest.raises(ValueError):
        call(root, *args, "--publish")
    assert len(posted) == 4


def test_sync_atomic_and_web_import(tmp_path, monkeypatch):
    state = State(tmp_path)
    name, data = ex.path_for(SAMPLE), ex.encode(SAMPLE)
    calls = []
    def fetch(url, limit):
        calls.append(url)
        if "/git/ref/" in url:
            return json.dumps({"object": {"sha": "b"*40}}).encode()
        if "/git/trees/" in url:
            return json.dumps({"tree": [dict(path=name, type="blob", mode="100644", size=len(data),
                                             sha=ex.blob_id(data))], "truncated": False}).encode()
        assert "b"*40 in url and url.endswith(name)
        return data
    monkeypatch.setattr(ex, "_get", fetch)
    with make_server(tmp_path, 0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/api/"
            token = json.load(urlopen(url+"state"))["csrf"]
            def request(route, body=None):
                with urlopen(Request(url+route, data=None if body is None else json.dumps(body).encode(),
                                     headers={"X-Lab-Token": token})) as r:
                    return json.load(r)
            assert request("public-results")["origin"] == "demo" and not calls
            with monkeypatch.context() as empty:
                empty.setattr(ex, "_remote", lambda gh: ("a"*40, {}))
                assert request("public-sync", {})["count"] == 0
                assert len(request("public-results")["rows"]) == 6
            with pytest.raises(HTTPError):
                request("public-sync", {"repo":"other"})
            assert request("public-sync", {})["count"] == 1
            assert request("public-import", {"id": SAMPLE["id"]}) == SAMPLE
            assert not state.jobs()
            before = ex.snapshot(state)
            monkeypatch.setattr(ex, "_remote", lambda gh: ("b"*40, {name:"0"*40}))
            with pytest.raises(HTTPError):
                request("public-sync", {})
            assert ex.snapshot(state) == before
            monkeypatch.setattr(ex, "_remote", lambda gh: ("c"*40, {}))
            assert request("public-sync", {})["origin"] == "github"
            assert not request("public-results")["rows"]
        finally:
            server.shutdown()
            thread.join()


def test_opt_in_gh_sync(tmp_path, monkeypatch):
    calls = []
    rev = "e"*40
    def gh(method, path):
        calls.append((method, path))
        if len(calls) == 1:
            return {"object": {"sha": rev}}
        return dict(tree=[], truncated=False)
    monkeypatch.setattr(submission, "github", gh)
    monkeypatch.setattr(ex, "_get", lambda *_: pytest.fail("unexpected anonymous query"))
    assert call(tmp_path, "sync", "--gh") == dict(origin="demo", revision=rev, count=0)
    root = f"repos/{ex.REPO}/git/"
    assert calls == [("GET", root+"ref/heads/main"), ("GET", root+f"trees/{rev}?recursive=1")]
    with pytest.raises(SystemExit):
        call(tmp_path, "sync", "--gh", "--from-dir", tmp_path)


def test_no_private_fields():
    showcase = json.loads((ROOT/"examples/agent-showcase.json").read_bytes())
    assert {i["challenge"] for i in showcase} == set(c.TASKS)
    for item in showcase:
        assert ex.decode(ex.encode(item), ex.path_for(item)) == item
    with pytest.raises(ValueError):
        ex.decode(ex.encode(SAMPLE) + b" ", ex.path_for(SAMPLE))
    with pytest.raises(ValueError):
        ex.decode(ex.encode(SAMPLE), "contributions/005/x.json")
    with pytest.raises(ValueError):
        ex.validate(c.entry("strategy", "Me", "003", strategy=SAMPLE["strategy"],
                            result=SAMPLE["result"], note="do not send test@example.org"))
    with pytest.raises(ValueError):
        ex.validate(c.entry("strategy", "Me", "003", strategy=SAMPLE["strategy"],
                            result=SAMPLE["result"], note=r"C:\test\personal"))


def test_verify_community_package_and_ignore_imported_claims(tmp_path):
    result = call(tmp_path, "contribution", "verify", "--file", ROOT/"examples/community-shop.json",
                  "--author", "NewVerifier")
    assert result["verdict"] == "matched"
    records = call(tmp_path, "leaderboard", "003")
    assert records["origin"] == "demo"
    assert all(r["rank"] is None for r in records["rows"])
    assert [r["checks"] for r in records["rows"] if r["status"] == "matched"] == [1]
