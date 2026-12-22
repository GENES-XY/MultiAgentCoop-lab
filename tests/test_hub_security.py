"""Offline HTTPS, identity, admission, and execution tests. No calls to GitHub."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.client import HTTPSConnection
from http.cookies import SimpleCookie
import io
import json
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

import pytest

from coop_lab.hub import github, limits, model, sandbox
from coop_lab.hub.runner import execute
from coop_lab.hub.server import make_server


ORIGIN = "https://hub.example.test"
IMAGE = "sha256:"+"a"*64


def strategy():
    item = json.loads((Path(__file__).parents[1]/"examples/community-shop.json").read_bytes())["items"][0]
    return dict(cid="003", kind="strategy", language="python", name="固定 E1",
                source=item["strategy"]["source"], note="比较排程结果。")


@pytest.fixture
def cert(tmp_path):
    if not shutil.which("openssl"):
        pytest.skip("Install OpenSSL to run local TLS tests")
    conf, cert, key = (tmp_path/n for n in ("test.cnf", "cert.pem", "priv.key"))
    conf.write_text("[req]\ndistinguished_name=dn\n[dn]\n", encoding="ascii")
    subprocess.run(["openssl","req","-config",str(conf),"-x509","-newkey","rsa:2048","-nodes",
                    "-days","1","-subj","/CN=localhost","-addext","subjectAltName=IP:127.0.0.1",
                    "-keyout",str(key),"-out",str(cert)], check=True, capture_output=True)
    return dict(cert=cert, key=key)


def test_closed_by_default(cert, tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_CLIENT_SECRET", raising=False)
    with pytest.raises(ValueError, match="HTTPS"):
        make_server(tmp_path, 0, public_origin=ORIGIN)
    with pytest.raises(ValueError, match="GITHUB"):
        make_server(tmp_path, 0, **cert, public_origin=ORIGIN)
    with pytest.raises(ValueError, match="站点"):
        make_server(tmp_path, 0, **cert, public_origin="http://test/")
    h = model.Hub(tmp_path, secure=True)
    with pytest.raises(PermissionError):
        h.login("admin", "0123456789", True)
    with pytest.raises(ValueError, match="数据目录"):
        make_server(tmp_path, 0)
    with pytest.raises(ValueError, match="隔离"):
        execute(h, 1)
    with pytest.raises(ValueError, match="镜像"):
        sandbox.invoke("latest", None, io.BytesIO())


@pytest.fixture
def https(cert, tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_CLIENT_ID", "offline-id")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "local-test-secret")
    ctx = ssl.create_default_context(cafile=str(cert["cert"]))
    with make_server(tmp_path, 0, **cert, public_origin=ORIGIN) as server:
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        def call(path="board", body=None, cookies="", **extra):
            headers = {"Host": ORIGIN[8:], "X-Real-IP":"192.0.2.9", "Cookie":cookies,
                       "Origin":ORIGIN,"X-Coop-Hub":"1","Content-Type":"application/json", **extra}
            con = HTTPSConnection("127.0.0.1", server.server_port, context=ctx, timeout=5)
            try:
                data = json.dumps(body).encode() if body is not None else None
                method = "POST" if data or "Content-Length" in extra else "GET"
                con.request(method, "/api/"+path, data, headers)
                response = con.getresponse()
                raw = response.read()
                return response.status, response.headers, json.loads(raw) if raw else {}
            finally:
                con.close()
        try:
            yield call, server.hub
        finally:
            server.shutdown()
            t.join()


def test_tls_github_and_replay(https, monkeypatch):
    call, hub = https
    assert call(Host="other.invalid")[0] == 403
    assert call("register",{})[0] == 403
    assert call("submit",strategy(),Origin="http://hub.example.test")[0] == 403
    # The server rejects the declared size before reading. Do not race the TLS close with a large write.
    assert call("submit", **{"Content-Length":"100001", "Expect":"100-continue"})[0] == 413
    assert call(**{"X-Real-IP":"bad,ip"})[0] == 400
    status, headers, body = call()
    assert status == 200 and body["https"] and body["github"] and not body["worker_ready"]
    assert "max-age=" in headers["Strict-Transport-Security"]
    status, headers, _ = call("github")
    assert status == 303 and headers["Location"].startswith("https://github.com/login/oauth/authorize?")
    param = parse_qs(urlsplit(headers["Location"]).query)
    assert param["redirect_uri"] == [ORIGIN+github.CALLBACK] and "scope" not in param
    cookie = headers["Set-Cookie"].split(";")[0]
    verifier = SimpleCookie(cookie)["__Host-coop_oauth"].value
    pkce = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    assert param["code_challenge"] == [pkce] and param["code_challenge_method"] == ["S256"]
    callback = "github/callback?code=test-code&state="+param["state"][0]
    requests = []
    def provider(req):
        requests.append(req.full_url)
        if req.full_url == "https://github.com/login/oauth/access_token":
            assert parse_qs(req.data.decode())["code_verifier"] == [verifier]
            return {"access_token":"fake-provider-token","scope":""}
        assert req.full_url == "https://api.github.com/user"
        assert req.get_header("Authorization") == "Bearer fake-provider-token"
        return {"id":48,"login":"Author"}
    monkeypatch.setattr(github, "request_json", provider)
    assert call(callback)[1]["Location"] == "/#login-failed"
    assert call(callback+"a", cookies=cookie)[1]["Location"] == "/#login-failed"
    assert not requests
    status, headers, _ = call(callback, cookies=cookie)
    assert status == 303 and headers["Location"] == "/#home"
    session = next(s for s in headers.get_all("Set-Cookie") if "coop_hub_" in s)
    assert all(s in session for s in ("__Host-","Secure","HttpOnly","SameSite=Lax","Path=/"))
    session = session.split(";")[0]
    assert call(callback, cookies=cookie)[1]["Location"] == "/#login-failed" and len(requests)==2
    assert call(cookies=session)[2]["me"] == {"name":"gh.48","reviewer":0,"login":"Author"}
    bad = dict(strategy(), source="# github_pat_" + "X"*24 + "\n" + strategy()["source"])
    assert call("submit", bad, session)[0] == 400
    assert call("submit", strategy(), session)[0] == 201
    assert call(cookies=session)[2]["quota"]["posts"] == 1 and not call()[2]["records"]
    assert call("logout", {}, session)[0] == 200 and not call(cookies=session)[2]["me"]
    raw = (hub.root/"hub.sqlite").read_bytes()
    for value in ("local-test-secret","fake-provider-token","test-code",verifier,session.split("=")[1]):
        assert value.encode() not in raw


def test_expiry_and_renames(tmp_path, monkeypatch):
    h = model.Hub(tmp_path, secure=True)
    client = github.Github(ORIGIN, "id", "secret")
    login = "Original"
    def profile(req):
        return {"access_token":"test"} if req.data else {"id":88, "login":login}
    monkeypatch.setattr(github,"request_json",profile)
    def sign(expired=False):
        location, verifier = client.start(h)
        state = parse_qs(urlsplit(location).query)["state"][0]
        if expired:
            with h.db() as db:
                db.execute("UPDATE oauth SET expires=0")
        return client.finish(h, "state="+state+"&code=a", verifier)
    with pytest.raises(PermissionError):
        sign(True)
    assert not h.view(sign())["me"]["reviewer"]
    h.set_reviewer("gh.88", True)
    login = "Renamed"
    assert h.view(sign())["me"] == dict(name="gh.88",login="Renamed",reviewer=1)


def test_proxy_limits(https):
    call, _ = https
    for n in range(12):
        assert call("login", {}, **{"X-Forwarded-For":f"192.0.2.{n}"})[0] == 403
    status, headers, _ = call("register", {})
    assert status == 429 and 0 < int(headers["Retry-After"]) <= 60
    assert call("login", {}, **{"X-Real-IP":"192.0.2.11"})[0] == 403
    assert call()[0] == 200


def test_rate_reset(monkeypatch):
    limiter = limits.RateLimiter()
    now = 0
    monkeypatch.setattr(limits.time,"monotonic",lambda:now)
    for n in range(30):
        limiter.check("local","/api/submit",True)
    with pytest.raises(model.LimitExceeded):
        limiter.check("local","/api/moderate",True)
    now += 61
    limiter.check("local","/api/submit",True)


def test_concurrent_admission(tmp_path, monkeypatch):
    h = model.Hub(tmp_path)
    token = h.login("owner","0123456789",True)
    h.login("reviewer","0123456789",True)
    h.set_reviewer("reviewer",True)
    editor = h.login("reviewer","0123456789")
    monkeypatch.setattr(model, "DAILY_POSTS", 4)
    keys = [h.submit(token, dict(strategy(),name=str(n))) for n in range(4)]
    with pytest.raises(model.LimitExceeded):
        h.submit(token,strategy())
    def approve(key):
        try:
            return h.moderate(editor,key,"approve","已核对")
        except model.LimitExceeded:
            return False
    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(approve,keys)) == 2
    assert h.view(token)["quota"]["runs"] == 2 and h.view(editor)["quota"]["runs"] == 0
    waiting = [p for p in h.view(token)["records"] if p["status"]=="pending"]
    with h.db(write=True) as db:
        for row in db.execute("SELECT id FROM posts WHERE status='queued'").fetchall():
            model.event(db, row["id"],None,"failed")
    monkeypatch.setattr(model, "DAILY_RUNS",2)
    assert not approve(waiting[0]["id"])
    with h.db(write=True) as db:
        db.execute("UPDATE history SET created=0")
    assert approve(waiting[0]["id"])
    monkeypatch.setattr(model, "QUEUE",1)
    assert not approve(waiting[1]["id"])


def test_effective_container_limits(monkeypatch, tmp_path):
    # Emulate the files visible to an unprivileged job, including an ignored CPU quota.
    files = {"cpu.max":"100000 100000","memory.max":"536870912","memory.swap.max":"0",
             "pids.max":"48","status":"CapEff:\t0\nNoNewPrivs:\t1\nSeccomp:\t2\n"}
    for name, value in files.items():
        (tmp_path/name).write_text(value)
    net = tmp_path/"net"
    net.mkdir()
    (net/"lo").mkdir()
    monkeypatch.setattr(sandbox, "Path", lambda p:tmp_path if p=="/sys/fs/cgroup" else tmp_path/Path(p).name)
    monkeypatch.setattr(sandbox, "os", SimpleNamespace(
        getuid=lambda:65532, ST_RDONLY=1, ST_NOEXEC=8,
        statvfs=lambda path:SimpleNamespace(f_flag=1 if path=="/" else 8,f_blocks=32768,f_frsize=4096)))
    sandbox.check_isolation()
    for name, bad in (("cpu.max","max 100000"),("memory.max","max"),("pids.max","500"),
                      ("memory.swap.max","10000"),("status",files["status"].replace("CapEff:\t0","CapEff:\t1"))):
        (tmp_path/name).write_text(bad)
        with pytest.raises((ValueError,RuntimeError)):
            sandbox.check_isolation()
        (tmp_path/name).write_text(files[name])
    (net/"eth0").mkdir()
    with pytest.raises(RuntimeError):
        sandbox.check_isolation()


def test_docker_transport(monkeypatch):
    real = subprocess.Popen
    monkeypatch.setenv("GITHUB_CLIENT_SECRET","sensitive")
    commands = []
    def child(cmd, **options):
        commands.append(cmd)
        assert "GITHUB_CLIENT_SECRET" not in options["env"]
        return real([sys.executable, "-c", "import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())"], **options)
    monkeypatch.setattr(subprocess,"Popen",child)
    assert sandbox.invoke(IMAGE,b"x"*70000,io.BytesIO()) == b"x"*70000
    assert sandbox.invoke(IMAGE,b"data",io.BytesIO()) == b"data"
    assert commands[0][3] != commands[1][3]
    assert {"--network=none","--read-only","--cap-drop=ALL","--memory=512m","--cpus=1",
            "--security-opt=no-new-privileges","--pids-limit=48","--user=65532:65532","--pull=never"} <= set(commands[0])
    assert not {"-v","--mount","--privileged"} & set(commands[0])
    cleanup = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: cleanup.append(cmd))
    monkeypatch.setattr(sandbox, "OUTPUT", 12)
    with pytest.raises(RuntimeError):
        sandbox.invoke(IMAGE,b"x"*10000,io.BytesIO())
    assert cleanup[-1] == ["docker","rm","-f",commands[-1][3]]
    monkeypatch.setattr(sandbox,"TIMEOUT",0)
    with pytest.raises(subprocess.TimeoutExpired):
        sandbox.invoke(IMAGE,b"short",io.BytesIO())
    assert cleanup[-1][-1] == commands[-1][3]


def test_worker_stops_on_infrastructure_failure(tmp_path, monkeypatch):
    h = model.Hub(tmp_path, secure=True)
    with h.db(write=True) as db:
        for key in (1, 2, 3):
            db.execute("""INSERT INTO posts(id,cid,kind,owner,data) VALUES (?,'003','strategy','gh.1','{}')""",(key,))
            model.event(db,key,None,"running" if key==1 else "queued")
    seen = []
    def transport(image, payload, log):
        if payload is None:
            seen.append("probe")
            return b"ready\n" if len(seen)==1 else b"failure"
        seen.append(json.loads(payload)[0]["id"])
        raise OSError
    monkeypatch.setattr(sandbox,"invoke",transport)
    with pytest.raises(RuntimeError, match="预检失败"):
        sandbox.serve_worker(tmp_path,IMAGE)
    assert seen == ["probe",2,"probe"] and not h.view("")["worker_ready"]
    with h.db() as db:
        assert [p[0] for p in db.execute("SELECT status FROM posts ORDER BY id")] == ["failed","failed","queued"]


def test_secure_worker_offline(tmp_path, monkeypatch):
    # Exercise actual evaluations and receipt validation with only the transport substituted.
    h = model.Hub(tmp_path/"hub", secure=True)
    def login(uid):
        name = f"gh.{uid}"
        with h.db(write=True) as db:
            db.execute("INSERT INTO accounts(name,folded,reviewer) VALUES(?,?,?)",(name,name,uid==3))
            return h.session(db,name)
    one, two, editor = map(login,(1,2,3))
    first = h.submit(one,strategy())
    with pytest.raises(ConnectionError):
        h.moderate(editor,first,"approve","核对")
    assert h.view(one)["quota"]["runs"] == 0
    def transport(image, payload, log):
        if payload is None:
            return b"ready\n"
        post, original = json.loads(payload)
        return sandbox.pack(tmp_path/f"isolated-{post['id']}",post,original)
    monkeypatch.setattr(sandbox,"invoke",transport)
    def idle(_):
        assert h.view(one)["worker_ready"]
        if len(h.view(one)["records"]) == 1 and not h.view("")["records"]:
            h.moderate(editor,first,"approve","核对")
        elif len(h.view(two)["records"]) == 1:
            h.submit(two,dict(cid="003",kind="review",parent=first,note="独立复验"))
        else:
            raise KeyboardInterrupt
    with monkeypatch.context() as patch:
        patch.setattr(sandbox, "time", SimpleNamespace(time=time.time, sleep=idle))
        with pytest.raises(KeyboardInterrupt):
            sandbox.serve_worker(h.root,IMAGE)
    assert not h.view("")["worker_ready"]
    first_post = h.view("")["records"][0]
    assert first_post["data"]["item"]["result"]["score"]=="227.000000"
    second = h.view(two)["records"][0]["id"]
    assert h.view(two)["records"][0]["data"]["verdict"]=="matched"
    h.moderate(editor,second,"approve","核对")
    assert h.view("")["progress"]["003"]["reproduced"] == 1
    for k in (first,second):
        with ZipFile(h.root/"runs"/str(k)/"records.zip") as archive:
            assert "workbench/control.sqlite" in archive.namelist() and not archive.testzip()
    bad = h.submit(one,dict(strategy(),name="异常"))
    with h.db(write=True) as db:
        db.execute("UPDATE deployment SET worker_until=?",(time.time()+300,))
    h.moderate(editor,bad,"approve","核对")
    monkeypatch.setattr(sandbox,"invoke",lambda *args:b"{}")
    execute(h,bad,image=IMAGE)
    assert h.view(one)["records"][0]["status"] == "failed" and len(h.view("")["records"])==2


@pytest.mark.skipif(not os.getenv("COOP_SANDBOX_IMAGE"), reason="Requires an operator-built Linux Docker image")
def test_real_sandbox(tmp_path):
    image = os.environ["COOP_SANDBOX_IMAGE"]
    assert sandbox.invoke(image,None,sys.stderr.buffer) == b"ready\n"
    from coop_lab.hub.runner import isolated
    post = dict(cid="003",kind="strategy",owner="gh.100",
                data=dict(strategy=dict(kind="python",source=strategy()["source"],name="固定 E1"),note="复验"))
    item = isolated(tmp_path,image,post,None,sys.stderr.buffer)["item"]
    assert item["result"]["score"] == "227.000000"
    folder = tmp_path/"review"
    folder.mkdir()
    review = dict(cid="003",kind="review",owner="gh.101",data={"note":"复验"})
    assert isolated(folder,image,review,item,sys.stderr.buffer)["verdict"] == "matched"
