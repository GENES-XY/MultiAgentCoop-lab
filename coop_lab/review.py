"""Review a data-only PR using the trusted base installation, without checking out its head."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from . import exchange as ex
from .hub import runner, sandbox
from .workbench.community import require


def candidate(repo, base, head, author):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, timeout=30)

    require(all(re.fullmatch("[0-9a-f]{40}", sha) for sha in (base, head)), "需要完整提交摘要。")
    changes = git("diff", "--raw", "-z", "--no-abbrev", "--no-renames", "--no-ext-diff",
                  base + "..." + head, "--").split(b"\0")
    require(len(changes) == 3 and changes[0].startswith(b":000000 100644 ")
            and changes[0].endswith(b" A"), "投稿 PR 只能新增一个普通 JSON 文件。")
    path = changes[1].decode("utf-8")
    require(ex.PATTERN.fullmatch(path), "投稿路径不正确。")
    oid = changes[0].split()[3].decode("ascii")
    require(int(git("cat-file", "-s", oid)) <= ex.MAX_BYTES, "投稿文件过大。")
    item = ex.decode(git("cat-file", "blob", oid), path)
    require(item["author"].casefold() == author.casefold(), "策略署名和 PR 用户名不一致。")
    return item


def check(item, image):
    post = dict(kind="review", cid=item["challenge"], owner="_ci_reviewer_")
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as log:
        require(sandbox.invoke(image, None, log) == b"ready\n", "容器隔离预检未通过。")
        result = runner.isolated(Path(tmp), image, post, item, log)
    actual = result["item"]["result"]
    return dict(id=item["id"], challenge=item["challenge"], verdict=result["verdict"],
                differences=sorted(k for k in actual if actual[k] != item["result"][k]),
                score=actual["score"], base=actual["base"], cost=actual["cost"], quality=actual["quality"])


def main():
    p = argparse.ArgumentParser()
    for key in ("base", "head", "author", "image"):
        p.add_argument("--"+key, required=True)
    args = p.parse_args()
    try:
        receipt = check(candidate(".", args.base, args.head, args.author), args.image)
    except (ValueError, TypeError, KeyError, OSError, RuntimeError, RecursionError, subprocess.SubprocessError):
        # Do not echo untrusted filenames, user code or runner outputs into workflow commands.
        print("PR 格式、来源或隔离复验失败，请检查单文件投稿规范和容器环境。", file=sys.stderr)
        return 1
    print(json.dumps(receipt))
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
            stream.write(f"### 挑战 {receipt['challenge']} · {receipt['verdict']}\n\n"
                         f"提交摘要 `{receipt['id']}`\n\n"
                         f"本机重算得分 {receipt['score']}，基线 {receipt['base']}，成本 {receipt['cost']}。\n\n"
                         f"差异字段 {', '.join(receipt['differences']) or '无'}。审核员仍需检查研究方法与来源。\n")
    return 0 if receipt["verdict"] == "matched" else 2


if __name__ == "__main__":
    sys.exit(main())
