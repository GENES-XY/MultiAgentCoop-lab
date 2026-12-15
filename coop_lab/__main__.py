import argparse
import json
from pathlib import Path

import yaml

from . import protocol
from .report import build_report, export_zip
from .runner import Experiment
from .workbench.server import make_server


def main():
    parser = argparse.ArgumentParser(description="Self-hosted collaboration lab; offline by default")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--data-dir", default="outputs/coop-lab")
    serve.add_argument("--port", type=int, default=8766)
    init = sub.add_parser("init-config")
    init.add_argument("path")
    run = sub.add_parser("run")
    run.add_argument("--config")
    run.add_argument("--run-dir", required=True)
    run.add_argument("--registry", default="outputs/coop-lab/strategies")
    run.add_argument("--resume", action="store_true")
    run.add_argument("--native", action="store_true")
    run.add_argument("--live", action="store_true")
    for cmd in ("report", "export"):
        p = sub.add_parser(cmd)
        p.add_argument("--run-dir", required=True)
    pre = sub.add_parser("preflight")
    pre.add_argument("--config")
    args = parser.parse_args()
    if args.command == "init-config":
        with Path(args.path).open("x", encoding="utf-8") as stream:
            yaml.safe_dump(protocol.default_config(), stream, allow_unicode=True, sort_keys=False)
        print(args.path)
    elif args.command == "serve":
        server = make_server(args.data_dir, args.port)
        print(f"Coop Lab: http://127.0.0.1:{server.server_port} (offline web runs; Ctrl+C to stop)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
    elif args.command == "run":
        report = Experiment(args.run_dir, protocol.load_config(args.config), native=args.native,
                            live=args.live, registry=args.registry).run(args.resume)
        print(json.dumps({k: report[k] for k in ("evidence_label", "status", "real_api_cny", "calls")}, ensure_ascii=False))
    elif args.command == "report":
        report = build_report(args.run_dir)
        print(json.dumps(report["metrics"], ensure_ascii=False, indent=2))
    elif args.command == "export":
        print(export_zip(args.run_dir))
    else:
        cfg = protocol.load_config(args.config)
        from .benchmark import measure
        from .workload import execute
        state = {"needs_metadata": True, "needs_plugin": True, "revision": 2, "cached_revision": 2}
        result = measure(state, "baseline", [100, 100, 100], {**cfg["benchmark"], "repeats": 1}, True)
        ok = result["status"] == "ok" and result["output"] == execute(state, "baseline", [1, 1, 1])
        print(json.dumps({"cpu_subprocess": "pass" if ok else "fail", "result": result,
                          "paid_calls": 0, "live_ready": False,
                          "note": "Live readiness also requires model/prices/tokenizer verification and a useful dev task distribution."}, ensure_ascii=False))
        if not ok:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
