import argparse
from http import HTTPStatus
import json
import sys

from googleapiclient.errors import HttpError

from .core import load_config, sync, validate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="iosloc")
    parser.add_argument("op", choices=["push", "pull", "seed", "validate"])
    parser.add_argument("--config", default="iosloc.config.json")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--local-only", action="store_true")
    parser.add_argument("--base-source", help="base branch English Localizable.strings for PR validation")
    parser.add_argument("--skip-fallback", action="store_true")
    parser.add_argument("--base", help="commit before the merge; push sends target values changed since it")
    args = parser.parse_args(argv)

    if (args.strict or args.local_only or args.base_source is not None) and args.op != "validate":
        parser.error("validation flags require validate")
    if args.skip_fallback and args.op != "seed":
        parser.error("--skip-fallback requires seed")
    if args.base is not None and args.op != "push":
        parser.error("--base requires push")

    try:
        config = load_config(args.config)
        if args.op == "validate":
            report, code = validate(config, strict=args.strict, local_only=args.local_only, base_source=args.base_source)
        else:
            report, code = sync(config, args.op, skip_fallback=args.skip_fallback, base_ref=args.base), 0
    except HttpError as exc:
        status = exc.status_code
        try:
            reason = HTTPStatus(status).phrase
        except ValueError:
            reason = "Unknown HTTP status"
        report, code = {"error": f"Google Sheets HTTP {status} {reason}"}, 1
    except (ValueError, FileNotFoundError) as exc:
        report, code = {"error": str(exc)}, 1
    except Exception as exc:
        report, code = {"error": type(exc).__name__}, 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
