import argparse
import json
from coop_lab import __version__, protocol
from .server import make_server
from .worker import run_worker
from .state import State


def main():
    parser = argparse.ArgumentParser(description="Coop Lab workbench; paid launch requires start-live --live")
    parser.add_argument("--version", action="version", version="Coop Lab " + __version__)
    parser.add_argument("command", choices=["serve", "worker", "freeze-live", "freeze-shop-live", "start-live"], nargs="?", default="serve")
    parser.add_argument("--root", default="outputs/coop-lab")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--config")
    parser.add_argument("--job")
    parser.add_argument("--strategy")
    parser.add_argument("--cases", type=int, default=6)
    parser.add_argument("--allow-study-live", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.command == "freeze-shop-live":
        if not args.config or not args.strategy:
            parser.error("--config and --strategy required")
        from cli_handoff.protocol import load_config
        from .shop_exchange import freeze
        job = freeze(State(args.root), {"strategy": args.strategy, "cases": args.cases},
                     model_config=load_config(args.config))
        print(json.dumps({"id": job["id"], "estimate": job["spec"]["estimate"]}))
    elif args.command == "freeze-live":
        if not args.config:
            parser.error("--config required; freezing does not dispatch requests")
        cfg = protocol.load_config(args.config)
        state = State(args.root)
        job = state.freeze({"native": True, "suite": "L4", "arms": cfg["lab"]["arms"],
                            "roots": cfg["lab"]["roots"], "message_tokens": cfg["protocol"]["message_tokens"]}, live_config=cfg)
        print(json.dumps({"id": job["id"], "estimate": job["spec"]["estimate"], "status": job["execution_status"]}))
    elif args.command == "start-live":
        if not args.live or not args.job:
            parser.error("Explicit --live and --job required")
        state = State(args.root)
        if not state.job(args.job)["spec"].get("live"):
            parser.error("Job is not a live experiment")
        state.control(args.job, "resume" if args.resume else "start")
        run_worker(args.root, once=True, live_authorized=True, target=args.job)
    elif args.command == "worker":
        if args.job and State(args.root).job(args.job)["spec"].get("live"):
            parser.error("Live jobs require start-live --live")
        run_worker(args.root, args.once, target=args.job)
    else:
        server = make_server(args.root, args.port, args.allow_study_live)
        print(f"Coop Lab {__version__} http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == "__main__":
    main()
