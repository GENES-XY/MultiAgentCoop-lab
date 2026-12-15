"""Build the portable distribution from the committed source tree."""
from importlib.metadata import distribution
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import zipfile


def build():
    root = Path(__file__).resolve().parents[1]
    # Untracked configs, archives and unsaved experiments never enter a build.
    archive = subprocess.check_output(["git", "archive", "--format=zip", "HEAD"], cwd=root)
    with zipfile.ZipFile(io.BytesIO(archive)) as tree:
        files = {name: tree.read(name) for name in tree.namelist()
                 if not name.endswith("/") and not name.startswith(".")}
    init = files["coop_lab/__init__.py"].decode()
    version = re.search(r'^__version__ = "([0-9.]+)"$', init, re.M).group(1)
    name = "Coop-Lab-v" + version

    yaml = distribution("PyYAML")
    if not yaml.version.startswith("6."):
        raise ValueError("Build the portable release with PyYAML 6.x installed")
    for path in yaml.locate_file("yaml").glob("*.py"):
        files["yaml/" + path.name] = path.read_bytes()
    files["yaml/LICENSE"] = next(p.read_binary() for p in yaml.files if p.name == "LICENSE")
    files["START_HERE.txt"] = f"""Coop Lab · 协作实验室 {version}

完整解压后，在这个文件夹打开终端。需要 Python 3.11 或更高版本。
已附带 PyYAML {yaml.version} 纯 Python 模块与许可。离线运行无需安装依赖、GPU 或模型密钥。

python -m coop_lab.workbench serve --port 8766

保持终端开启，浏览器打开 http://127.0.0.1:8766/#studio
选择「代码核验」，调试一个案例，再点击「保存并跑 311 题」。
也可以从 examples 目录上传不同策略。排程、RTS 和 CLI 离线接收者按规则决策。
真实模型运行需要另行配置并明确启用。按 Ctrl+C 关闭服务。

中文说明见 README.md 和 docs/guide.zh-CN.md。
For an English quick start, see docs/quickstart.en.md.
""".encode("utf-8-sig")
    checks = {path: hashlib.sha256(data).hexdigest() for path, data in files.items()}
    files["checksums.json"] = json.dumps(checks, indent=2, sort_keys=True).encode()

    target = root / "output" / (name + "-portable.zip")
    target.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(target, "w") as bundle:
        for path, data in sorted(files.items()):
            entry = zipfile.ZipInfo(name + "/" + path)
            entry.create_system = 3
            entry.external_attr = (0o100755 if path.endswith(".sh") else 0o100644) << 16
            bundle.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED)
    checksum = hashlib.sha256(target.read_bytes()).hexdigest()
    (target.parent / "SHA256SUMS.txt").write_text(f"{checksum}  {target.name}\n", encoding="ascii", newline="\n")
    print(target.name, checksum)


if __name__ == "__main__":
    build()
