"""Dedicated Docker worker. Only framed stdin/stdout cross the container boundary."""
import io
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

from pilot.config import canonical
from pilot.store import run_lock
from .model import Hub, event


TIMEOUT = 240
OUTPUT = 16 * 1024 * 1024
LOG = 128 * 1024


def check_isolation():
    # Check the effective kernel limits, not just the flags accepted by the daemon.
    limits = Path("/sys/fs/cgroup")
    def value(name):
        return (limits / name).read_text().strip()
    cpu, period = value("cpu.max").split()
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    tmp = os.statvfs("/tmp")
    if not (0 < int(cpu) <= int(period) and 0 < int(value("memory.max")) <= 512*1024**2
            and int(value("memory.swap.max")) == 0 and 0 < int(value("pids.max")) <= 48
            and os.getuid() == 65532 and int(status["CapEff"], 16) == 0
            and int(status["NoNewPrivs"]) == 1 and int(status["Seccomp"]) == 2
            and os.statvfs("/").f_flag & os.ST_RDONLY and tmp.f_flag & os.ST_NOEXEC
            and 0 < tmp.f_blocks * tmp.f_frsize <= 128*1024**2
            and {p.name for p in Path("/sys/class/net").iterdir()} == {"lo"}):
        raise RuntimeError("Sandbox isolation check failed")


def pack(root, post, original):
    from .runner import evaluate
    receipt = evaluate(root, post, original)
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in root.rglob("*"):
            if path.is_file() and not path.is_symlink():
                archive.write(path, path.relative_to(root))
    return canonical(receipt).encode() + b"\n" + data.getvalue()


def invoke(image, payload, log):
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise ValueError("请使用本地构建的完整镜像 ID（sha256 加 64 位十六进制摘要）。")
    name = "coop-" + secrets.token_hex(16)
    command = ["docker", "run", "--name", name, "--rm", "--init", "-i", "--pull=never",
               "--network=none", "--read-only", "--user=65532:65532", "--cap-drop=ALL",
               "--security-opt=no-new-privileges", "--cgroupns=private", "--ipc=none",
               "--pids-limit=48", "--cpus=1", "--memory=512m", "--memory-swap=512m",
               "--ulimit=nofile=128:128", "--ulimit=core=0:0", "--log-driver=none",
               "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=128m,mode=1777",
               image, "check" if payload is None else "run"]
    env = {k: v for k, v in os.environ.items() if k.upper() in
           {"PATH","HOME","DOCKER_HOST","XDG_RUNTIME_DIR","SYSTEMROOT","USERPROFILE"}}
    output = bytearray()
    excessive = threading.Event()

    def drain(stream, put, limit):
        while chunk := stream.read(65536):
            put(chunk[:limit])
            limit -= len(chunk)
            if limit < 0:
                excessive.set()
                proc.kill()
                return

    with tempfile.TemporaryFile() as source:
        source.write(payload or b"")
        source.seek(0)
        proc = subprocess.Popen(command, env=env, stdin=source, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    with proc:
        readers = [threading.Thread(target=drain, args=args) for args in
                   [(proc.stdout, output.extend, OUTPUT), (proc.stderr, log.write, LOG)]]
        for reader in readers:
            reader.start()
        try:
            proc.wait(timeout=TIMEOUT if payload else 30)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            for reader in readers:
                reader.join()
            if proc.returncode or excessive.is_set():
                subprocess.run(["docker","rm","-f",name], env=env, timeout=12,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if proc.returncode or excessive.is_set():
            raise RuntimeError("容器未完成或输出超限。")
    return bytes(output)


def serve_worker(root, image):
    from .runner import execute
    hub = Hub(root, secure=True)
    with run_lock(hub.root):
        with hub.db(write=True) as db:
            db.execute("UPDATE deployment SET worker_until=0")
            for row in db.execute("SELECT id FROM posts WHERE status='running'").fetchall():
                event(db, row["id"], None, "failed", "执行器中断，原始记录已保留。")
        probe = True
        try:
            while True:
                if probe:
                    with hub.db(write=True) as db:
                        db.execute("UPDATE deployment SET worker_until=0")
                    if invoke(image, None, sys.stderr.buffer) != b"ready\n":
                        raise RuntimeError("沙箱预检失败。")
                    probe = False
                    print("独立执行器已就绪。", flush=True)
                with hub.db(write=True) as db:
                    job = db.execute("SELECT id FROM posts WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
                    db.execute("UPDATE deployment SET worker_until=?", (time.time()+(TIMEOUT+30 if job else 10),))
                if job:
                    probe = not execute(hub, job["id"], image=image)
                else:
                    time.sleep(2)
        finally:
            with hub.db(write=True) as db:
                db.execute("UPDATE deployment SET worker_until=0")


if __name__ == "__main__":
    signal.alarm(TIMEOUT-10)
    check_isolation()
    if sys.argv[1] == "check":
        print("ready")
    else:
        sys.stdout.buffer.write(pack(Path("/tmp/job"), *json.loads(sys.stdin.buffer.read())))
