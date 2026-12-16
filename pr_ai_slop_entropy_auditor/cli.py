"""CLI entrypoint for PR AI-Slop Entropy Auditor."""
import argparse
import json
import sys
from dataclasses import asdict
from typing import Any, Dict, List, Optional

from .core import SlopAuditorError, audit_python_sources


def _run_demo(max_slop_score: int) -> Dict[str, Any]:
    demo_sources = {
        "billing_patch.py": (
            "import json\n"
            "import hyper_json_magic\n"
            "\n"
            "def compute_total_a(items, tax):\n"
            "    subtotal = 0\n"
            "    for item in items:\n"
            "        subtotal += item\n"
            "    return subtotal * (1 + tax)\n"
            "\n"
            "def compute_total_b(rows, rate):\n"
            "    acc = 0\n"
            "    for row in rows:\n"
            "        acc += row\n"
            "    return acc * (1 + rate)\n"
            "\n"
            "def get_total(items, tax):\n"
            "    return compute_total_a(items, tax)\n"
            "\n"
            "def risky_parse(payload):\n"
            "    try:\n"
            "        return json.loads(payload)\n"
            "    except Exception:\n"
            "        pass\n"
        ),
        "test_billing_patch.py": (
            "def test_get_total():\n"
            "    value = 10 + 20\n"
        ),
    }
    return asdict(audit_python_sources(demo_sources, max_slop_score=max_slop_score))


def main(argv: Optional[List[str]] = None) -> int:
    """Run PR slop entropy audit and emit JSON report."""
    parser = argparse.ArgumentParser(description="Audit Python PR files for AI-slop anti-patterns")
    parser.add_argument("--demo", action="store_true", help="Run built-in AI-slop audit demo")
    parser.add_argument("--file", action="append", default=[], help="Python file path to audit (repeatable)")
    parser.add_argument("--allow-pkg", action="append", default=[], help="Approved third-party top-level package")
    parser.add_argument("--max-slop-score", type=int, default=25, help="Maximum allowed slop score for approval")
    parser.add_argument("--no-fail", action="store_true", help="Always exit 0 even when PR is rejected")
    args = parser.parse_args(argv)

    try:
        if args.demo:
            result = _run_demo(args.max_slop_score)
        elif args.file:
            sources: Dict[str, str] = {}
            for path in args.file:
                with open(path, "r", encoding="utf-8") as fh:
                    sources[path] = fh.read()
            result = asdict(
                audit_python_sources(
                    sources,
                    allowed_packages=args.allow_pkg,
                    max_slop_score=args.max_slop_score,
                )
            )
        else:
            parser.error("Provide --demo or --file <path>")
            return 1

        print(json.dumps(result, indent=2, sort_keys=True))
        if not args.demo and not result["approved"] and not args.no_fail:
            return 1
        return 0
    except (SlopAuditorError, OSError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
