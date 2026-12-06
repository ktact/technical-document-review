"""Companion skills: installation next to the main skill and the yomiyasu lint adapter."""
import json
import shutil
import sys
import unittest
from pathlib import Path

from tests.helpers import REPO, TempDir, run_cli, run_installer, write

SID = "technical-document-review"
COMPANIONS = ("japanese-tech-writing", "yomiyasu")


@unittest.skipUnless((REPO / "vendor/yomiyasu/skills/yomiyasu/SKILL.md").is_file()
                     and (REPO / "vendor/japanese-tech-writing/SKILL.md").is_file(),
                     "submodules not initialized (git submodule update --init)")
class CompanionInstallTest(unittest.TestCase):
    def test_installed_with_licenses_and_removed_on_uninstall(self):
        with TempDir() as t:
            r = run_installer("install", "--target", t, "--client", "claude")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            for c in COMPANIONS:
                self.assertTrue((t / "skills" / c / "SKILL.md").is_file())
                self.assertTrue((t / "skills" / c / "LICENSE").is_file())
                self.assertTrue((t / ".claude/skills" / c / "SKILL.md").is_file())
            self.assertFalse((t / "skills/japanese-tech-writing/benchmark").exists())  # excluded
            ledger = json.loads((t / f".skill-installations/{SID}.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(ledger["companions"]), sorted(COMPANIONS))
            self.assertEqual(run_installer("check", "--target", t).returncode, 0)
            r = run_installer("uninstall", "--target", t)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(sorted(p.name for p in t.iterdir()), [])

    def test_no_companions_and_later_with_companions(self):
        with TempDir() as t:
            self.assertEqual(run_installer("install", "--target", t, "--client", "claude", "--no-companions").returncode, 0)
            self.assertFalse((t / "skills/yomiyasu").exists())
            r = run_installer("update", "--target", t)  # keeps the recorded choice
            self.assertIn("no changes", r.stdout)
            self.assertEqual(run_installer("update", "--target", t, "--with-companions").returncode, 0)
            self.assertTrue((t / "skills/yomiyasu/SKILL.md").is_file())

    def test_unmanaged_companion_with_same_name_is_a_conflict(self):
        with TempDir() as t:
            write(t, "skills/yomiyasu/SKILL.md", "---\nname: yomiyasu\n---\nmine\n")
            r = run_installer("install", "--target", t, "--client", "claude")
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertEqual((t / "skills/yomiyasu/SKILL.md").read_text(encoding="utf-8"), "---\nname: yomiyasu\n---\nmine\n")

    def test_missing_submodule_is_reported(self):
        with TempDir() as d:
            for part in ("skills", "templates", "tools"):
                shutil.copytree(REPO / part, d / part, ignore=shutil.ignore_patterns("__pycache__"))
            (d / "vendor").mkdir()
            (d / "t").mkdir()
            import subprocess, sys
            r = subprocess.run([sys.executable, str(d / "tools/install_skill.py"), "install", "--target", d / "t",
                                "--client", "claude"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 2)
            self.assertIn("git submodule update --init", r.stderr)


FAKE_YOMIYASU = r'''
import json, sys
text = sys.stdin.read()
findings = []
for i, line in enumerate(text.splitlines(), 1):
    for word in ("ゲート", "不可欠", "virtq_desc"):
        if word in line:
            findings.append({"rule": "slop_vocabulary", "line": i, "severity": "warn",
                             "message": f"AI頻出語彙「{word}」が含まれています。", "snippet": line})
print(json.dumps({"tool_version": "fake-1", "findings": findings, "args": sys.argv[1:]}))
'''


class YomiyasuAdapterTest(unittest.TestCase):
    def _project(self, t, cfg_extra=""):
        write(t, ".claude/skills/yomiyasu/scripts/yomiyasu_lint.py", FAKE_YOMIYASU)
        write(t, "glossary.toml", 'schema_version = 1\n[[term]]\nid = "gate"\nsource = "gate"\npreferred = "ゲート"\n'
              'variants = []\ncontext = "品質ゲート"\npolicy = "suggest"\nstatus = "confirmed"\nreason = "r"\n')
        write(t, "docreview.toml", 'schema_version = 1\nprofile = "readme"\ninclude = ["doc.md"]\n'
              '[style]\nterm_policy = "glossary.toml"\n' + cfg_extra)
        write(t, "doc.md", "# 題\n\nこの手順は不可欠です。\n\n品質ゲートを確認します。\n\n> 引用文の中の不可欠という語。\n\n"
              "構造体 `virtq_desc` を使います。\n")

    def _lint(self, t):
        run = t / ".docreview/run"
        self.assertEqual(run_cli("inventory", "--root", t, "--out", run)[0], 0)
        code, out, err = run_cli("lint", "--run", run)
        return code, out, err, json.loads((run / "lint.json").read_text(encoding="utf-8"))["summary"]["companions"]["yomiyasu"]

    def test_candidates_imported_and_protected_text_suppressed(self):
        with TempDir() as t:
            self._project(t)
            code, out, err, st = self._lint(t)
            self.assertEqual(code, 0, err)
            self.assertEqual(st["status"], "ran")
            self.assertEqual(st["doc_type"], "manual")
            self.assertEqual(st["imported"], 1, out)          # only 「不可欠」 in the plain paragraph
            self.assertEqual(st["suppressed"], 3, out)        # glossary term, blockquote, inline code
            self.assertIn("TXT-006/yomiyasu:slop_vocabulary", out)

    def test_off_and_required_modes(self):
        with TempDir() as t:
            self._project(t, '[companions]\nyomiyasu = "off"\n')
            self.assertEqual(self._lint(t)[3]["status"], "disabled")
        with TempDir() as t:
            write(t, "doc.md", "# 題\n\n本文。\n")
            write(t, "docreview.toml", 'schema_version = 1\ninclude = ["doc.md"]\n[companions]\nyomiyasu = "on"\n')
            run = t / ".docreview/run"
            run_cli("inventory", "--root", t, "--out", run)
            code, _, err = run_cli("lint", "--run", run)
            self.assertEqual(code, 2)
            self.assertIn("not installed", err)


if __name__ == "__main__":
    unittest.main()


FAKE_TEXTLINT = '''#!/usr/bin/env python3
import json, os, sys
files = [a for a in sys.argv[1:] if not a.startswith("--") and a != "json"]
out = []
for f in files:
    msgs = []
    for i, line in enumerate(open(f, encoding="utf-8").read().splitlines(), 1):
        if "出来る" in line:
            msgs.append({"ruleId": "ja-no-mixed-period", "message": "「出来る」はひらがなで書きます", "line": i,
                         "column": line.index("出来る") + 1, "severity": 2})
    out.append({"filePath": os.path.abspath(f), "messages": msgs})
print(json.dumps(out))
'''


@unittest.skipIf(sys.platform == "win32", "fake textlint is a POSIX script")
class TextlintAdapterTest(unittest.TestCase):
    def test_project_textlint_is_imported_only_with_config(self):
        with TempDir() as t:
            exe = write(t, "node_modules/.bin/textlint", FAKE_TEXTLINT)
            exe.chmod(0o755)
            write(t, "docreview.toml", 'schema_version = 1\ninclude = ["doc.md"]\n[companions]\nyomiyasu = "off"\n')
            write(t, "doc.md", "# 題\n\nこれで設定出来る。\n\n```\n出来る\n```\n")
            run = t / ".docreview/run"
            run_cli("inventory", "--root", t, "--out", run)
            run_cli("lint", "--run", run)
            st = json.loads((run / "lint.json").read_text(encoding="utf-8"))["summary"]["companions"]["textlint"]
            self.assertEqual(st["status"], "no_config")
            write(t, ".textlintrc.json", "{}\n")
            run2 = t / ".docreview/run2"
            run_cli("inventory", "--root", t, "--out", run2)
            code, out, err = run_cli("lint", "--run", run2)
            self.assertEqual(code, 0, err)
            st = json.loads((run2 / "lint.json").read_text(encoding="utf-8"))["summary"]["companions"]["textlint"]
            self.assertEqual((st["status"], st["imported"]), ("ran", 1), out)  # code block is not imported
            self.assertIn("TXT-007/textlint:ja-no-mixed-period", out)


class ReviewQualityTest(unittest.TestCase):
    def test_bulk_pass_records_are_flagged_and_distinct_notes_are_not(self):
        from tests.helpers import review_all, jsonl, write_jsonl
        with TempDir() as t:
            write(t, "doc.md", "".join(f"段落 {i} の本文です。\n\n" for i in range(30)))
            run = t / "run"
            run_cli("inventory", "--root", t, "--out", run, "--include", "doc.md")
            run_cli("lint", "--run", run)
            review_all(run)  # identical notes for every block
            run_cli("audit", "--run", run)
            audit = json.loads((run / "audit.json").read_text(encoding="utf-8"))
            self.assertTrue(audit["review_quality"]["bulk_suspected"])
            self.assertIn("bulk_pass_suspected", [w["code"] for w in audit["warnings"]])
            code, out, _ = run_cli("gate", "--run", run)
            self.assertIn("一括記録の疑い", out)
            rows = jsonl(run / "reviews" / "all.jsonl")
            for i, r in enumerate(rows):
                r["notes"] = f"段落 {i}: 主語と述語の対応を確認"
            write_jsonl(run / "reviews" / "all.jsonl", rows)
            run_cli("audit", "--run", run)
            audit = json.loads((run / "audit.json").read_text(encoding="utf-8"))
            self.assertFalse(audit["review_quality"]["bulk_suspected"])

    def test_heading_register_candidates(self):
        with TempDir() as t:
            write(t, "doc.md", "# 題\n\n## これは何？\n\n本文。\n\n## 開発する人へ\n\n本文。\n\n## 制限事項\n\n本文。\n")
            run = t / "run"
            run_cli("inventory", "--root", t, "--out", run, "--include", "doc.md")
            _, out, _ = run_cli("lint", "--run", run)
            self.assertEqual(out.count("STRUCT-004/heading-register"), 2, out)


class Oxv6RegressionTest(unittest.TestCase):
    """Problems found when the skill was installed in another project."""

    def test_glossary_export_accepts_toml_date_and_warns_unknown_keys(self):
        with TempDir() as t:
            write(t, "glossary.toml", '[[term]]\nid = "x"\npreferred = "X"\npolicy = "suggest"\ncontext = "c"\n'
                  'reason = "r"\nexceptions = ["y"]\nevidence = [{ title = "t", locator = "l", accessed_at = 2026-12-06 }]\n')
            write(t, "docreview.toml", 'schema_version = 1\n[style]\nterm_policy = "glossary.toml"\n')
            code, out, err = run_cli("glossary", "export", "--format", "md", "--root", t)
            self.assertEqual(code, 0, err)
            self.assertIn("2026-12-06", out)
            self.assertNotIn("backend", out)  # built-in examples are not exported by default
            code, out, _ = run_cli("glossary", "check", "--root", t)
            self.assertIn("unknown key 'exceptions'", out)

    def test_voice_ignores_masu_past_and_bullets_by_default(self):
        with TempDir() as t:
            write(t, "doc.md", "確かめてから進みました。\n\n結果は同じでした。\n\n- 設定を変更する。\n- 再起動する。\n\n次に起動する。\n")
            write(t, "docreview.toml", 'schema_version = 1\n[style]\nvoice = "desu-masu"\n')
            run = t / "run"
            run_cli("inventory", "--root", t, "--out", run, "--include", "doc.md")
            _, out, _ = run_cli("lint", "--run", run, "--only", "candidate")
            voice = [l for l in out.splitlines() if "TXT-002/voice" in l]
            self.assertEqual(len(voice), 1, out)
            self.assertIn("doc.md:8:", voice[0])
            write(t, "docreview.toml", 'schema_version = 1\n[style]\nvoice = "desu-masu"\nlist_voice = "same"\n')
            run2 = t / "run2"
            run_cli("inventory", "--root", t, "--out", run2, "--include", "doc.md")
            _, out, _ = run_cli("lint", "--run", run2)
            self.assertEqual(sum("TXT-002/voice" in l for l in out.splitlines()), 3, out)

    def test_lint_quiet_and_only(self):
        with TempDir() as t:
            write(t, "doc.md", "# 題\n\n## これは何？\n\n本文。\n")
            run = t / "run"
            run_cli("inventory", "--root", t, "--out", run, "--include", "doc.md")
            _, out, _ = run_cli("lint", "--run", run, "--quiet")
            self.assertTrue(all(l.startswith("--") for l in out.splitlines()), out)
            _, out, _ = run_cli("lint", "--run", run, "--only", "violation")
            self.assertNotIn("[candidate]", out)


class IndependentReviewRegressionTest(unittest.TestCase):
    def test_default_discovery_skips_installed_skills(self):
        with TempDir() as t:
            write(t, "docs/a.md", "本文。\n")
            write(t, "skills/x/SKILL.md", "---\nname: x\n---\n")
            write(t, "skills/x/references/r.md", "規範。\n")
            write(t, ".claude/skills/x/SKILL.md", "---\nname: x\n---\n")
            run = t / "run"
            run_cli("inventory", "--root", t, "--out", run)
            files = [f["path"] for f in json.loads((run / "manifest.json").read_text(encoding="utf-8"))["files"]]
            self.assertEqual(files, ["docs/a.md"])
            run2 = t / "run2"
            run_cli("inventory", "--root", t, "--out", run2, "--include", "skills/x/**/*.md")
            files = [f["path"] for f in json.loads((run2 / "manifest.json").read_text(encoding="utf-8"))["files"]]
            self.assertIn("skills/x/references/r.md", files)

    def test_readme_glossary_example_loads(self):
        import re as _re
        readme = (Path(__file__).resolve().parents[2] / "README.md").read_text(encoding="utf-8")
        block = _re.search(r"```toml\n(\[\[term\]\].*?)```", readme, _re.S).group(1)
        with TempDir() as t:
            write(t, "glossary.toml", block)
            write(t, "docreview.toml", 'schema_version = 1\n[style]\nterm_policy = "glossary.toml"\n')
            code, out, err = run_cli("glossary", "check", "--root", t)
            self.assertEqual(code, 0, out + err)
            self.assertIn("no problems", out)
