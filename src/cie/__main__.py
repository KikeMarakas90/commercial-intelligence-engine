"""CLI. Exit codes: 0 success, 1 failure, 2 incomplete, 3 usage/configuration."""
import argparse
import json
import sys

from . import config
from .orchestration import publication
from .orchestration.pipeline import (
    EvidenceError, FoundationPipeline, strict_json_loads, validate_persisted_evidence,
    validate_release_pointer,
)


class UsageError(ValueError):
    pass


class CIEArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError(message)


def _exit_code(manifest: dict, command: str, current_release: dict | None = None) -> int:
    validation = manifest.get("validation")
    if not isinstance(validation, dict) or any(g not in validation for g in ("G1", "G2")):
        return 2
    states = {validation["G1"], validation["G2"]}
    if "FAIL" in states:
        return 1
    if states != {"PASS"}:
        return 2
    verification = manifest.get("verification")
    if not isinstance(verification, dict) or verification.get("status") != "COMPLETE":
        return 2
    if command == "verify":
        return 0
    if command == "run":
        committed = (
            manifest.get("publication_status") == "PUBLISHED"
            and manifest.get("publication_outcome") == "COMMITTED"
            and manifest.get("release_id")
            and isinstance(current_release, dict)
            and current_release.get("run_id") == manifest.get("run_id")
            and current_release.get("release_id") == manifest.get("release_id")
        )
        if committed:
            return 0
        failure = manifest.get("publication_failure") or {}
        if failure.get("reason_code") == "POSTCOMMIT_BOOKKEEPING":
            return 2
        return 1 if manifest.get("publication_outcome") == "REJECTED" else 2
    return 0


def _summary(pipe, run_id: str, command: str) -> int:
    manifest = pipe.load(run_id)[0]
    pointer_path = pipe.root / "data" / "published" / "current_release.json"
    pointer = None
    if command == "run" and pointer_path.is_file():
        pointer = strict_json_loads(pointer_path.read_bytes(), str(pointer_path))
        if isinstance(pointer, dict) and pointer.get("run_id") == run_id:
            pointer = validate_release_pointer(pipe.root, pointer)
    outcome = {
        "result": "PASS" if _exit_code(manifest, command, pointer) == 0 else
                  "FAIL" if _exit_code(manifest, command, pointer) == 1 else "INCOMPLETE",
        "command": command,
        "run_id": run_id,
        "scenario_id": manifest.get("scenario_id"),
        "seed": manifest.get("seed"),
        "dataset_id": manifest.get("dataset_id"),
        "transactions": manifest.get("row_counts", {}).get("fact_transactions"),
        "storage_backend": manifest.get("storage_backend"),
        "G1": manifest.get("validation", {}).get("G1"),
        "G2": manifest.get("validation", {}).get("G2"),
        "verification": manifest.get("verification", {}).get("status"),
        "publication_status": manifest.get("publication_status"),
        "publication_outcome": manifest.get("publication_outcome"),
    }
    if manifest.get("verification", {}).get("failure"):
        outcome["failure"] = manifest["verification"]["failure"]
    if manifest.get("publication_failure"):
        outcome["publication_failure"] = manifest["publication_failure"]
    print(json.dumps(outcome, indent=2, ensure_ascii=False))
    return _exit_code(manifest, command, pointer)


def _error(exc: Exception, *, run_id: str | None = None) -> dict:
    return {
        "result": "FAIL" if getattr(exc, "code", "") not in ("INCOMPLETE",) else "INCOMPLETE",
        "run_id": run_id or getattr(exc, "run_id", None),
        "reason_code": getattr(exc, "code", "RUNTIME"),
        "stage": getattr(exc, "stage", "CLI"),
        "detail": getattr(exc, "reason", str(exc)),
        "committed": bool(getattr(exc, "committed", False)),
        "release_id": getattr(exc, "release_id", None),
    }


def main(argv=None) -> int:
    parser = CIEArgumentParser(prog="cie")
    parser.add_argument("--root", default=None, help="output root (default: project)")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=CIEArgumentParser)
    run = sub.add_parser("run")
    run.add_argument("--scenario", default="S00")
    run.add_argument("--seed", type=int, default=None)
    for name in ("inspect", "verify"):
        sub.add_parser(name).add_argument("--run-id", required=True)
    sub.add_parser("releases")
    try:
        args = parser.parse_args(argv)
    except UsageError as exc:
        print(json.dumps({"result": "FAIL", "reason_code": "USAGE", "detail": str(exc)}), file=sys.stderr)
        return 3

    pipe = FoundationPipeline(args.root) if args.root else FoundationPipeline()
    try:
        if args.command == "run":
            run_id = pipe.run(args.scenario, args.seed)
            return _summary(pipe, run_id, "run")
        if args.command == "verify":
            pipe.verify(args.run_id)
            return _summary(pipe, args.run_id, "verify")
        if args.command == "inspect":
            manifest = pipe.load(args.run_id)[0]
            print(json.dumps(manifest, indent=2, ensure_ascii=False))
            states = {manifest["validation"]["G1"], manifest["validation"]["G2"]}
            if "FAIL" in states:
                return 1
            if manifest.get("verification", {}).get("status") != "COMPLETE" or states != {"PASS"}:
                return 2
            validate_persisted_evidence(pipe.root, args.run_id, pipe.config_dir)
            return 0
        pointer = pipe.root / "data" / "published" / "current_release.json"
        if not pointer.is_file():
            print("No published releases.")
            return 0
        text = pointer.read_text(encoding="utf-8")
        release = strict_json_loads(text, str(pointer))
        print(text)
        if isinstance(release, dict) and "verification_attempt_id" not in release:
            print(json.dumps({"result": "INCOMPLETE", "reason_code": "LEGACY_UNBOUND",
                              "detail": "release predates evidence binding; lineage not verified"}),
                  file=sys.stderr)
            return 2
        validate_release_pointer(pipe.root, release)
        return 0
    except config.ConfigError as exc:
        print(json.dumps({"result": "FAIL", "reason_code": "CONFIGURATION", "detail": str(exc)}),
              file=sys.stderr)
        return 3
    except (EvidenceError, publication.PublicationError) as exc:
        print(json.dumps(_error(exc), ensure_ascii=False), file=sys.stderr)
        if getattr(exc, "committed", False) or getattr(exc, "code", "") == "INCOMPLETE":
            return 2
        return 1
    except (OSError, ValueError) as exc:
        print(json.dumps(_error(exc), ensure_ascii=False), file=sys.stderr)
        return 1
    except Exception as exc:
        print(json.dumps(_error(exc), ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
