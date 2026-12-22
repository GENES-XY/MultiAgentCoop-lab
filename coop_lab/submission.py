"""Opt-in GitHub submissions via gh. Never stage the user's working tree."""
import base64
import json
import os
import re
import subprocess
import time
from urllib.parse import urlencode

from . import exchange as ex
from .workbench import community as c


def github(method, path, data=None, missing=False):
    args = ["gh", "api", "--hostname", "github.com", "--method", method, path]
    if data is not None:
        args += ["--input", "-"]
    try:
        p = subprocess.run(args, input=json.dumps(data).encode() if data is not None else b"",
                           capture_output=True, timeout=45, env={**os.environ, "GH_PROMPT_DISABLED": "1"})
    except FileNotFoundError:
        raise ValueError("此操作需要 GitHub CLI，请安装 gh 并用 gh auth login 登录。") from None
    if p.returncode:
        if missing and b"HTTP 404" in p.stderr:
            return None
        raise ValueError(f"GitHub 请求失败（{method} {path}），请检查 gh 登录、仓库权限和网络。可用原命令重试。")
    return json.loads(p.stdout)


def plan(state, item):
    ex.validate(item)
    row = c.lookup(state, item["id"])
    c.require(row["job"] and row["item"] == item, "只接受本机完成标准评测的原始投稿。")
    job = state.job(row["job"])
    c.require(item["result"] == c.summary(state, job) and item["result"]["quality"] == "pass",
              "结果或质量检查未通过，请重跑。")
    c.require(all(item["strategy"][k] == job["spec"]["sender"][k] for k in item["strategy"])
              and item["challenge"] == job["spec"]["revision"]["receipt"]["challenge"])
    return dict(repo=ex.REPO, branch=f"coop/{item['challenge']}-{item['id'][:20]}",
                path=ex.path_for(item), author=item["author"], bytes=len(ex.encode(item)),
                title=f"挑战 #{item['challenge']} · 策略 {item['id'][:12]}", published=False)


def submit(state, item, *, publish=False, create_fork=False):
    info = plan(state, item)
    if not publish:
        return dict(info, payload=ex.packet(item))
    login = github("GET", "user")["login"]
    c.require(re.fullmatch("[A-Za-z0-9-]+", login) and login.casefold() == item["author"].casefold(),
              "署名须和当前 gh 账号一致，请用该用户名重新导出。")
    owner, name = ex.REPO.split("/")
    repo = "repos/" + ex.REPO
    head = repo
    if owner.casefold() != login.casefold():
        head = f"repos/{login}/{name}"
        fork = github("GET", head, missing=True)
        if fork is None:
            c.require(create_fork, "请先 Fork 到个人账号，或显式传入 --create-fork 自动创建同名 Fork。")
            github("POST", repo + "/forks", {"default_branch_only": True})
            for _ in range(6):
                time.sleep(2)
                fork = github("GET", head, missing=True)
                if fork:
                    break
        c.require(fork and fork.get("parent", {}).get("full_name", "").lower() == ex.REPO.lower()
                  and fork["full_name"].lower() == head[6:].lower(), "请检查个人 Fork 的来源，若仍在创建请稍后重试。")
    branch, path = info["branch"], info["path"]
    payload = ex.encode(item)
    base = github("GET", repo + "/git/ref/heads/main")["object"]["sha"]
    prior = github("GET", repo + "/contents/" + path + "?ref=" + base, missing=True)
    if prior:
        c.require(prior["sha"] == ex.blob_id(payload), "主分支存在同名不同内容的投稿。")
        return dict(info, published=True, merged=True, url=f"https://github.com/{ex.REPO}/blob/{base}/{path}")
    ref = github("GET", head + "/git/ref/heads/" + branch, missing=True)
    if not ref:
        github("POST", head + "/git/refs", dict(ref="refs/heads/" + branch, sha=base))
        tip = base
    else:
        tip = ref["object"]["sha"]
    if tip == base:
        github("PUT", head + "/contents/" + path,
               dict(message=info["title"], branch=branch, content=base64.b64encode(payload).decode()))
    comparison = github("GET", repo + f"/compare/{base}...{login}:{branch}")
    files = comparison["files"]
    c.require(comparison["ahead_by"] == 1 and len(files) == 1 and files[0]["filename"] == path
              and files[0]["status"] == "added" and files[0]["sha"] == ex.blob_id(payload),
              "投稿分支存在非预期差异。已停止，不会覆盖已有提交。")
    query = urlencode(dict(state="open", base="main", head=login + ":" + branch))
    prs = github("GET", repo + "/pulls?" + query)
    if prs:
        pr = prs[0]
    else:
        pr = github("POST", repo + "/pulls", dict(title=info["title"], base="main", head=login + ":" + branch,
                    body=f"标准离线挑战 #{item['challenge']}，请独立复验策略及逐项决策。\n\n文件 `{path}`"))
    return dict(info, published=True, merged=False, url=pr["html_url"])
