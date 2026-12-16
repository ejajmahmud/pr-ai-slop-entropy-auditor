"""Unit tests for pr_ai_slop_entropy_auditor."""
import io
import json
import unittest
from contextlib import redirect_stdout

from pr_ai_slop_entropy_auditor import SlopAuditorError, audit_python_sources
from pr_ai_slop_entropy_auditor.cli import main as cli_main


class TestPrAiSlopEntropyAuditor(unittest.TestCase):
    def test_clean_code_is_approved_with_zero_score(self) -> None:
        sources = {
            "clean.py": (
                "import json\n"
                "def parse_items(raw: str) -> list:\n"
                "    data = json.loads(raw)\n"
                "    return [str(x).strip() for x in data if x]\n"
            ),
            "test_clean.py": (
                "import unittest\n"
                "from clean import parse_items\n"
                "class T(unittest.TestCase):\n"
                "    def test_parse(self):\n"
                "        self.assertEqual(parse_items('[\" a \"]'), ['a'])\n"
            ),
        }
        report = audit_python_sources(sources)
        self.assertTrue(report.approved)
        self.assertEqual(report.slop_score, 0)
        self.assertEqual(report.findings, [])

    def test_catches_all_five_slop_categories(self) -> None:
        sources = {
            "slop.py": (
                "import phantom_stdlib_helper\n"
                "def calc_a(nums):\n"
                "    total = 0\n"
                "    for n in nums:\n"
                "        total += n * 2\n"
                "    return total\n"
                "def calc_b(vals):\n"
                "    acc = 0\n"
                "    for v in vals:\n"
                "        acc += v * 2\n"
                "    return acc\n"
                "def wrapper(nums):\n"
                "    return calc_a(nums)\n"
                "def quiet():\n"
                "    try:\n"
                "        return 1\n"
                "    except Exception:\n"
                "        pass\n"
            ),
            "test_slop.py": "def test_nothing():\n    x = 42\n",
        }
        report = audit_python_sources(sources)
        kinds = {f.kind for f in report.findings}
        self.assertEqual(
            kinds,
            {
                "hallucinated_import",
                "duplicated_helper_logic",
                "trivial_passthrough_wrapper",
                "suppressed_exception",
                "assertion_less_test",
            },
        )
        self.assertFalse(report.approved)

    def test_allowlist_and_error_handling(self) -> None:
        sources = {"app.py": "import pydantic\n\ndef ok():\n    return 1\n"}
        rep = audit_python_sources(sources, allowed_packages=["pydantic"])
        self.assertTrue(rep.approved)
        with self.assertRaises(SlopAuditorError):
            audit_python_sources({})

    def test_cli_demo_returns_zero(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli_main(["--demo"])
        self.assertEqual(code, 0)
        data = json.loads(buf.getvalue())
        self.assertFalse(data["approved"])
        self.assertGreater(data["slop_score"], 50)
