"""Collaboration across separate identities on a local-only server."""
import json
import secrets
import threading
import time
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

import pytest

from coop_lab.hub.model import Hub
from coop_lab.hub.runner import execute
from coop_lab.hub.server import make_server
from coop_lab.workbench import community as c
from coop_lab.workbench.state import State


def strategy():
    sample = json.loads((Path(__file__).parents[1]/"examples/community-shop.json").read_bytes())["items"][0]
    return dict(cid="003", kind="strategy", language="python", name="固定 E1",
                source=sample["strategy"]["source"], note="检查最长工序优先的适用条件。")


@pytest.fixture
def site(tmp_path):
    with make_server(tmp_path, 0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}/"
        def browser():
            client = build_opener(HTTPCookieProcessor(CookieJar()))
            def call(path="board", body=None, **extra):
                headers = {"Content-Type":"application/json", "X-Coop-Hub":"1", **extra}
                data = json.dumps(body).encode() if body is not None else None
                with client.open(Request(url+"api/"+path, data, headers), timeout=20) as reply:
                    return json.load(reply)
            return call
        try:
            yield server.hub, browser, url
        finally:
            server.shutdown()
            thread.join()


def denied(status, fn, *args, **kw):
    with pytest.raises(HTTPError) as exc:
        fn(*args, **kw)
    assert exc.value.code == status


def test_hub_identity_and_visibility(site):
    hub, client, url = site
    visitor, owner, editor = client(), client(), client()
    for name in ("", "hub.js", "hub.css"):
        with build_opener().open(url+name) as f:
            assert "frame-ancestors 'none'" in f.headers["Content-Security-Policy"]
            assert len(f.read()) > 300
    for name in ("state", "control", "community", "job", "reviewer"):
        denied(404, visitor, name)
    denied(403, visitor, "submit", strategy())
    assert len(visitor("demo")["items"]) == 3 and not visitor()["records"]
    assert not visitor()["has_reviewer"]
    account = dict(name="Alice", password=secrets.token_urlsafe(24), reviewer=True)
    denied(403, visitor, "register", account, Origin="https://unrelated.invalid")
    denied(403, visitor, "register", account, **{"X-Coop-Hub":""})
    owner("register", account)
    assert not owner()["me"]["reviewer"]
    denied(400, visitor, "register", dict(account, name="Ａlice"))
    denied(403, visitor, "login", dict(account, password="unrelatedpass"))
    denied(400, owner, "submit", dict(strategy(), source="import os"))
    denied(400, owner, "submit", dict(strategy(), as_user="Bob"))
    a = owner("submit", dict(strategy(), owner="Bob", status="public", live=True))["id"]
    assert owner()["records"][0]["owner"] == "Alice" and not visitor()["records"]
    assert not (hub.root/"runs").exists()
    denied(400, visitor, "package/"+str(a))
    denied(400, owner, "submit", strategy())
    choice = dict(id=a, decision="return", reason="请注明策略局限")
    editor("register", dict(account, name="Bob"))
    denied(403, editor, "moderate", choice)
    hub.set_reviewer("Alice", True)
    assert owner()["me"] is None
    owner("login", account)
    denied(403, owner, "moderate", choice)
    hub.set_reviewer("Bob", True)
    assert visitor()["has_reviewer"]
    editor("login", dict(account, name="Bob"))
    denied(400, editor, "moderate", dict(choice, as_user="Alice"))
    editor("moderate", choice)
    denied(400, editor, "moderate", choice)
    assert owner()["records"][0]["history"][-1]["reason"] == choice["reason"]
    assert not visitor()["records"]
    b = owner("submit", dict(strategy(), prior=a))["id"]
    assert b != a and owner()["records"][0]["prior"] == a
    hub.set_reviewer("Bob", False)
    assert not editor()["records"]
    owner("logout", {})
    assert owner()["me"] is None
    assert account["password"].encode() not in (hub.root/"hub.sqlite").read_bytes()


def wait_for(who, key, status):
    until = time.monotonic()+90
    while time.monotonic() < until:
        p = next(r for r in who()["records"] if r["id"] == key)
        if p["status"] not in ("running", "queued"):
            assert p["status"] == status, p["history"]
            return p
        time.sleep(.5)  # Poll below the shared 180 reads/minute quota even on slower machines.
    pytest.fail("offline run did not finish")


def test_shared_publication_and_independent_check(site, tmp_path):
    hub, client, _ = site
    author, peer, editor, guest = (client() for _ in range(4))
    password = secrets.token_urlsafe(24)
    for who, name in ((author,"投稿人"),(peer,"复验人"),(editor,"审核人")):
        who("register", dict(name=name, password=password))
    hub.set_reviewer("审核人", True)
    editor("login", dict(name="审核人",password=password))
    key = author("submit", strategy())["id"]
    def accept(k):
        editor("moderate", dict(id=k,decision="approve",reason="已检查证据和条件"))
    review = dict(kind="review", cid="003",parent=key,note="再跑一次")
    denied(400, peer, "submit", review)
    accept(key)
    original = wait_for(author, key, "public")
    assert guest()["progress"]["003"]["strategies"] == 1
    assert original["data"]["item"]["result"]["score"] == "227.000000"
    denied(400, author, "submit", review)
    denied(400, peer, "submit", dict(review, cid="004"))
    audit = peer("submit", dict(review, verdict="different",live=True))["id"]
    denied(400, peer, "submit", review)
    result = wait_for(peer, audit, "pending")
    assert result["data"]["verdict"] == "matched"
    assert guest()["progress"]["003"]["reproduced"] == 0
    assert len(author()["records"]) == 1
    accept(audit)
    evidence = next(x for x in original["data"]["losses"] if x["key"] == "76100" and x["against"] == "full/free")
    assert [o["score"] for o in original["data"]["proofs"][evidence["hash"]]] == [-264,-155]
    case = dict(review, kind="example", evidence=evidence["hash"],note="选最长工序慢了 109")
    denied(400, peer, "submit", dict(case, evidence="fake"))
    ex = peer("submit", case)["id"]
    assert not guest()["progress"]["003"]["examples"]
    hub.set_reviewer("投稿人", True)
    author("login", dict(name="投稿人", password=password))
    denied(403, author, "moderate", dict(id=ex, decision="return", reason="拒绝自己的反例"))
    accept(ex)
    public = guest()
    assert public["progress"]["003"] == dict(authors=2, strategies=1, reviews=1, reproduced=1, disputed=0, examples=1)
    assert all(not p["strategies"] for cid,p in public["progress"].items() if cid != "003")
    pack = guest("package/"+str(key))
    imported = State(tmp_path/"recipient")
    c.receive(imported, pack)
    assert len(c.board(imported)["items"]) == 3 and not imported.jobs()
    assert all(not r["job"] for r in c.board(imported)["items"])
    jobs = [State(tmp_path/"runs"/str(i)).jobs()[0] for i in (key,audit)]
    assert jobs[0]["id"] != jobs[1]["id"] and not any(j["spec"]["live"] for j in jobs)
    assert str(tmp_path) not in json.dumps(public,ensure_ascii=False)
    assert Hub(tmp_path).view("")["progress"] == public["progress"]


@pytest.mark.parametrize("cid", ["001","002","004","005"])
def test_hub_other_challenges(cid, tmp_path):
    hub = Hub(tmp_path)
    password = secrets.token_urlsafe(24)
    writer = hub.login("提交者", password, True)
    hub.login("复核者", password, True)
    hub.set_reviewer("复核者", True)
    editor = hub.login("复核者", password)
    domain = c.TASKS[cid]["domain"]
    source = c.selector.EXAMPLE if domain == "selector" else c.studio.EXAMPLES[domain]
    key = hub.submit(writer, dict(strategy(), cid=cid, source=source))
    hub.moderate(editor, key, "approve", "核对模板")
    execute(hub, key)
    post = hub.view(writer)["records"][0]
    assert post["status"] == "public"
    data = post["data"]
    if domain == "selector":
        assert float(data["item"]["result"]["score"]) == pytest.approx(41.010565)
        assert data["losses"] and all(not pair[0]["passed"] and pair[1]["passed"] for pair in data["proofs"].values())
    else:
        assert all(pair[0]["score"] < pair[1]["score"] for pair in data["proofs"].values())
    assert hub.view("")["progress"][cid]["strategies"] == 1
    assert State(tmp_path/"runs"/str(key)).jobs()[0]["spec"]["live"] is False
