import json
import unittest
from pathlib import Path

from tests.helpers import SKILL, TempDir, run_cli, write
from docreview_core.config import load_config
from docreview_core.schema import SUPPORTED, load_schema, schema_names, validate, validate_record
from docreview_core.util import DocReviewError, glob_to_regex


class ConfigTest(unittest.TestCase):
    def test_precedence_default_profile_file_cli(self):
        with TempDir() as d:
            p = write(d, "docreview.toml", 'schema_version = 1\nprofile = "book"\n[review]\nmax_blocks = 10\n')
            cfg, origin = load_config(p, {"review.max_blocks": 7})
            self.assertEqual(cfg["review"]["split_level"], 2)  # profile book
            self.assertEqual(origin["review.split_level"], "profile:book")
            self.assertEqual(cfg["review"]["max_blocks"], 7)
            self.assertEqual(origin["review.max_blocks"], "cli")
            self.assertEqual(cfg["style"]["voice"], "preserve")  # default

    def test_non_waivable_p1(self):
        with TempDir() as d:
            p = write(d, "docreview.toml", 'schema_version = 1\n[gate]\nfail_on = ["P2"]\n')
            with self.assertRaises(DocReviewError):
                load_config(p)

    def test_unknown_key_and_profile_rejected(self):
        with TempDir() as d:
            with self.assertRaises(DocReviewError):
                load_config(write(d, "a.toml", 'schema_version = 1\ntypo_key = 1\n'))
            with self.assertRaises(DocReviewError):
                load_config(write(d, "b.toml", 'schema_version = 1\n[style]\nvoise = "dearu"\n'))
            with self.assertRaises(DocReviewError):
                load_config(write(d, "c.toml", 'schema_version = 1\nprofile = "nope"\n'))

    def test_example_config_is_valid(self):
        cfg, _ = load_config(SKILL / "assets" / "config.example.toml")
        self.assertEqual(cfg["profile"], "book")

    def test_cli_config_error_exit_2(self):
        with TempDir() as d:
            write(d, "docreview.toml", "schema_version = 2\n")
            code, _, err = run_cli("inventory", "--root", d, "--out", d / "run")
            self.assertEqual(code, 2)

    def test_glob(self):
        r = glob_to_regex("book/src/**/*.md")
        self.assertTrue(r.match("book/src/a.md"))
        self.assertTrue(r.match("book/src/x/y/a.md"))
        self.assertFalse(r.match("book/srcx/a.md"))


class SchemaTest(unittest.TestCase):
    def test_bundled_schemas_use_supported_keywords(self):
        def walk(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    if k not in ("properties", "$defs"):
                        self.assertIn(k, SUPPORTED, k)
                        walk(v)
                    else:
                        for sub in v.values():
                            walk(sub)
            elif isinstance(node, list):
                for x in node:
                    walk(x)
        for name in schema_names():
            walk(load_schema(name))

    def test_design_examples_validate(self):
        f = {"id": "F-001", "rule_id": "TECH-001", "block_ids": ["b-001"], "severity": "P1", "confidence": "medium",
             "status": "open", "original": "割り込みを禁止しているため競合は発生しない。", "problem": "p", "reason": "r",
             "evidence_ids": [], "verification_status": "unverified", "suggestion": "s", "requires_author_decision": False}
        self.assertEqual(validate_record("finding", f), [])
        bad = dict(f, status="accepted")
        self.assertTrue(validate_record("finding", bad))  # decided_by required
        bad = dict(f, verification_status="verified")
        self.assertTrue(validate_record("finding", bad))  # evidence required
        bad = dict(f, severity="P0", extra=1)
        self.assertEqual(len(validate_record("finding", bad)), 2)

    def test_validate_cli(self):
        with TempDir() as d:
            p = d / "x.jsonl"
            p.write_text('{"candidate_id":"R-ab","decision":"intentional_correction","reviewer":"a","notes":"n"}\n', encoding="utf-8")
            code, out, _ = run_cli("validate", "revision_check", p)
            self.assertEqual(code, 2)
            self.assertIn("approved_by", out)


if __name__ == "__main__":
    unittest.main()


class VersionTest(unittest.TestCase):
    def test_single_version_source(self):
        import re
        import tomllib
        from tests.helpers import REPO
        from docreview_core.util import TOOL_VERSION
        py = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        self.assertEqual(py, TOOL_VERSION)
        self.assertRegex(TOOL_VERSION, r"^\d+\.\d+\.\d+$")
