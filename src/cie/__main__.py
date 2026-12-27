"""CLI. Exit codes: 0 gates PASS, 1 FAIL, 2 incomplete, 3 usage/configuration error."""
import argparse
import json
import sys

from . import config
from .orchestration.pipeline import FoundationPipeline


def _exit_code(manifest: dict) -> int:
    states = {manifest["validation"]["G1"], manifest["validation"]["G2"]}
    return 1 if "FAIL" in states else 2 if "NOT_EXECUTED" in states else 0


def _summary(pipe, run_id: str) -> int:
    m = pipe.load(run_id)[0]
    print(json.dumps({
        "run_id": run_id, "scenario_id": m["scenario_id"], "seed": m["seed"],
        "dataset_id": m["dataset_id"], "transactions": m["row_counts"]["fact_transactions"],
        "storage_backend": m["storage_backend"], "G1": m["validation"]["G1"],
        "G2": m["validation"]["G2"], "publication_status": m["publication_status"]}, indent=2))
    return _exit_code(m)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="cie")
    parser.add_argument("--root", default=None, help="output root (default: project)")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--scenario", default="S00")
    run.add_argument("--seed", type=int, default=None)
    for name in ("inspect", "verify"):
        sub.add_parser(name).add_argument("--run-id", required=True)
    sub.add_parser("releases")
    args = parser.parse_args(argv)
    pipe = FoundationPipeline(args.root) if args.root else FoundationPipeline()
    try:
        if args.command == "run":
            return _summary(pipe, pipe.run(args.scenario, args.seed))
        if args.command == "verify":
            pipe.verify(args.run_id)
            return _summary(pipe, args.run_id)
        if args.command == "inspect":
            print(json.dumps(pipe.load(args.run_id)[0], indent=2))
            return 0
        pointer = pipe.root / "data" / "published" / "current_release.json"
        print(pointer.read_text() if pointer.is_file() else "No published releases.")
        return 0
    except config.ConfigError as exc:
        print(json.dumps({"error": "CONFIGURATION", "detail": str(exc)}), file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
