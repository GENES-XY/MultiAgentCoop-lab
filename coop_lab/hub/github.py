"""GitHub OAuth web flow. The PKCE verifier lives only in a short-lived browser cookie."""
import base64
import hashlib
from http.client import HTTPException
import json
import re
import secrets
import time
from urllib.parse import parse_qs, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from pilot.config import digest
from .model import require_role


CALLBACK = "/api/github/callback"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request_json(request):
    with build_opener(NoRedirect).open(request, timeout=10) as response:
        return json.loads(response.read(65536))


class Github:
    def __init__(self, origin, client_id, secret):
        if not client_id or not secret:
            raise ValueError("请在网页服务环境中配置 GITHUB_CLIENT_ID 和 GITHUB_CLIENT_SECRET。")
        self.callback = origin + CALLBACK
        self.client_id, self.secret = client_id, secret

    def start(self, hub):
        require_role(hub.secure)
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        with hub.db(write=True) as db:
            db.execute("DELETE FROM oauth WHERE expires<=?", (time.time(),))
            db.execute("INSERT INTO oauth VALUES (?,?,?)", (digest(state), digest(verifier), time.time()+600))
        params = dict(client_id=self.client_id, redirect_uri=self.callback, state=state,
                      code_challenge_method="S256", code_challenge=challenge, scope="")
        return "https://github.com/login/oauth/authorize?" + urlencode(params), verifier

    def finish(self, hub, query, verifier):
        params = parse_qs(query, max_num_fields=8)
        require_role(hub.secure and verifier and len(params.get("state", [])) == 1)
        with hub.db(write=True) as db:
            used = db.execute("DELETE FROM oauth WHERE state=? AND browser=? AND expires>?",
                              (digest(params["state"][0]), digest(verifier), time.time()))
            require_role(used.rowcount == 1)
        require_role(len(params.get("code", [])) == 1 and "error" not in params)
        form = urlencode(dict(client_id=self.client_id, client_secret=self.secret, code=params["code"][0],
                              code_verifier=verifier, redirect_uri=self.callback)).encode()
        try:
            auth = request_json(Request("https://github.com/login/oauth/access_token", form,
                                        {"Accept": "application/json"}))
            if auth.get("error") or auth.get("scope") or not auth.get("access_token"):
                raise ValueError
            profile = request_json(Request("https://api.github.com/user", headers={
                "Authorization": "Bearer " + auth["access_token"], "Accept": "application/vnd.github+json"}))
            uid, login = profile["id"], profile["login"]
            if type(uid) is not int or not 0 < uid < 2**63 or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", login):
                raise ValueError
        except (HTTPException, OSError, AttributeError, KeyError, TypeError, ValueError):
            raise PermissionError("GitHub 登录未完成，请重新授权。") from None
        name = f"gh.{uid}"
        with hub.db(write=True) as db:
            db.execute("INSERT OR IGNORE INTO accounts(name,folded) VALUES (?,?)", (name, name))
            db.execute("INSERT OR REPLACE INTO github VALUES (?,?)", (name, login))
            return hub.session(db, name)
