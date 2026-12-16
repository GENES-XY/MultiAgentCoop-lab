"""Local challenge hub. Grant reviewer privileges from the operator console only."""
import argparse
import shutil

from .model import Hub
from .server import make_server


def main():
    parser = argparse.ArgumentParser(description="Coop Lab 公开挑战协作区")
    parser.add_argument("command", choices=["serve", "reviewer", "member", "worker"], default="serve", nargs="?")
    parser.add_argument("--port", type=int, default=8768)
    parser.add_argument("--root")
    parser.add_argument("--cert", help="HTTPS 证书链")
    parser.add_argument("--key", help="HTTPS 私钥路径")
    parser.add_argument("--public-origin", help="外部 HTTPS 地址，启用代理模式、GitHub 登录与独立执行器")
    parser.add_argument("--image", help="执行器使用的本地 Docker 镜像 ID")
    parser.add_argument("--user")
    args = parser.parse_args()
    if (args.public_origin is not None or args.command == "worker") and not args.root:
        parser.error("对外服务和执行器需显式指定同一个独立 --root。")
    if args.command == "worker":
        if not args.image:
            parser.error("请用 --image 指定本地镜像 ID。")
        if not shutil.which("docker"):
            parser.error("找不到 Docker，请先准备可用的 Linux 容器环境。执行器未启动。")
        from .sandbox import serve_worker
        try:
            serve_worker(args.root, args.image)
        except KeyboardInterrupt:
            pass
        return
    if args.image:
        parser.error("--image 仅用于 worker。")
    args.root = args.root or "outputs/coop-hub"
    if args.command != "serve":
        if not args.user:
            parser.error("请用 --user 指定已注册账号。")
        Hub(args.root).set_reviewer(args.user, args.command == "reviewer")
        print("账号角色已更新，请重新登录。")
        return
    with make_server(args.root, args.port, cert=args.cert, key=args.key, public_origin=args.public_origin) as server:
        url = args.public_origin or f"http{'s' if args.cert else ''}://127.0.0.1:{server.server_port}"
        print(f"Coop Lab · {url}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
