import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="iosloc")
    parser.add_argument("op", choices=["push", "pull", "seed", "validate"])
    parser.add_argument("--config", default="iosloc.config.json")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--local-only", action="store_true")
    parser.add_argument("--base-source", help="base branch English Localizable.strings for PR validation")
    parser.add_argument("--skip-fallback", action="store_true")
    args = parser.parse_args(argv)

    if (args.strict or args.local_only or args.base_source is not None) and args.op != "validate":
        parser.error("validation flags require validate")
    if args.skip_fallback and args.op != "seed":
        parser.error("--skip-fallback requires seed")

    print(f"iosloc: {args.op} is not implemented yet", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
