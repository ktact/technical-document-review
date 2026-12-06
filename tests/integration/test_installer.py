"""Installer acceptance tests I-01 .. I-20. All run in temporary directories."""
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from tests.helpers import REPO, TempDir, run_installer, write

SID = "technical-document-review"
BEGIN = f"<!-- BEGIN managed:{SID} -->"


def snapshot(root: Path) -> dict:
    out = {}
    for dp, dns, fns in os.walk(root, followlinks=False):
        for n in dns + fns:
            p = Path(dp) / n
            rel = p.relative_to(root).as_posix()
            if p.is_symlink():
                out[rel] = ("link", os.readlink(p))
            elif p.is_file():
                out[rel] = ("file", p.read_bytes())
            else:
                out[rel] = ("dir", None)
    return out


def install(t, *extra, env=None):
    return run_installer("install", "--target", t, "--client", "both", "--mode", "copy", *extra, env=env)


class InstallerTest(unittest.TestCase):
    def assertOK(self, r, code=0):
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)

    def test_I01_creates_only_selected_instruction_files(self):
        with TempDir() as t:
            self.assertOK(install(t, "--instructions", "claude"))
            self.assertTrue((t / "CLAUDE.md").is_file())
            self.assertFalse((t / "AGENTS.md").exists())
            self.assertFalse((t / ".github" / "copilot-instructions.md").exists())
            self.assertTrue((t / ".claude/skills" / SID / "SKILL.md").is_file())
            self.assertTrue((t / ".github/skills" / SID / "SKILL.md").is_file())
            self.assertTrue((t / "skills" / SID / "scripts/docreview.py").is_file())
            self.assertTrue((t / ".skill-installations" / f"{SID}.json").is_file())

    def test_I02_existing_three_files_only_selected_appended(self):
        with TempDir() as t:
            write(t, "CLAUDE.md", "# Claude\nルール\n")
            write(t, "AGENTS.md", "# Agents\n")
            write(t, ".github/copilot-instructions.md", "# Copilot\n")
            before = snapshot(t)
            self.assertOK(install(t, "--instructions", "claude,copilot"))
            self.assertEqual((t / "AGENTS.md").read_bytes(), before["AGENTS.md"][1])
            c = (t / "CLAUDE.md").read_text(encoding="utf-8")
            self.assertTrue(c.startswith("# Claude\nルール\n\n" + BEGIN))
            self.assertIn(BEGIN, (t / ".github/copilot-instructions.md").read_text(encoding="utf-8"))

    def test_I03_second_install_is_byte_identical(self):
        with TempDir() as t:
            write(t, "CLAUDE.md", "x\n")
            self.assertOK(install(t))
            s1 = snapshot(t)
            r = install(t)
            self.assertOK(r)
            self.assertIn("no changes", r.stdout)
            self.assertEqual(snapshot(t), s1)

    def _fake_new_version(self, dist: Path):
        md = dist / "skills" / SID / "SKILL.md"
        import re
        md.write_text(re.sub(r'(\n  version: )"[^"]+"', r'\1"9.9.9"', md.read_text(encoding="utf-8"), count=1), encoding="utf-8")
        (dist / "skills" / SID / "references" / "new-topic.md").write_text("# new\n", encoding="utf-8")
        (dist / "skills" / SID / "references" / "evidence.md").unlink()
        ins = dist / "templates" / SID / "instructions.md"
        ins.write_text(ins.read_text(encoding="utf-8") + "\n追加の利用条件。\n", encoding="utf-8")

    def _dist_copy(self, d: Path) -> Path:
        dist = d / "dist"
        for part in ("skills", "templates", "tools", "vendor"):
            shutil.copytree(REPO / part, dist / part, ignore=shutil.ignore_patterns("__pycache__"))
        return dist

    def _run(self, dist: Path, *args, env=None):
        e = dict(os.environ, **(env or {}))
        return subprocess.run([sys.executable, str(dist / "tools" / "install_skill.py"), *map(str, args)],
                              capture_output=True, text=True, env=e)

    def test_I04_I05_update_changes_only_managed_and_keeps_user_edits(self):
        with TempDir() as d:
            dist = self._dist_copy(d)
            t = d / "proj"
            t.mkdir()
            write(t, "CLAUDE.md", "利用者の指示\n")
            write(t, "docreview.toml", "schema_version = 1\n# 利用者の設定\n")
            self.assertOK(self._run(dist, "install", "--target", t, "--client", "both", "--mode", "copy",
                                    "--instructions", "claude"))
            # I-05: user edits outside the block
            c = (t / "CLAUDE.md").read_text(encoding="utf-8")
            (t / "CLAUDE.md").write_text("先頭に追記\n" + c + "\n末尾に追記\n", encoding="utf-8")
            self._fake_new_version(dist)
            r = self._run(dist, "update", "--target", t, "--dry-run")
            self.assertOK(r)
            self.assertIn("planned", r.stdout)
            self.assertOK(self._run(dist, "update", "--target", t))
            c2 = (t / "CLAUDE.md").read_text(encoding="utf-8")
            self.assertTrue(c2.startswith("先頭に追記\n利用者の指示\n"))
            self.assertTrue(c2.endswith("\n末尾に追記\n"))
            self.assertIn("追加の利用条件。", c2)
            self.assertEqual((t / "docreview.toml").read_text(encoding="utf-8"), "schema_version = 1\n# 利用者の設定\n")
            for e in ("skills", ".claude/skills", ".github/skills"):
                self.assertTrue((t / e / SID / "references/new-topic.md").exists())
                self.assertFalse((t / e / SID / "references/evidence.md").exists())
            led = json.loads((t / ".skill-installations" / f"{SID}.json").read_text(encoding="utf-8"))
            self.assertEqual(led["version"], "9.9.9")
            self.assertEqual(led["client"], "both")  # choices kept
            # uninstall keeps the user's lines
            self.assertOK(self._run(dist, "uninstall", "--target", t))
            self.assertEqual((t / "CLAUDE.md").read_text(encoding="utf-8"), "先頭に追記\n利用者の指示\n\n末尾に追記\n")

    def test_I06_edit_inside_block_is_a_conflict(self):
        with TempDir() as t:
            self.assertOK(install(t, "--instructions", "claude"))
            c = (t / "CLAUDE.md").read_text(encoding="utf-8")
            (t / "CLAUDE.md").write_text(c.replace("lintの成功だけを", "lintの成功を"), encoding="utf-8")
            before = snapshot(t)
            r = run_installer("uninstall", "--target", t)
            self.assertOK(r, 1)
            self.assertIn("edited by hand", r.stdout)
            self.assertEqual(snapshot(t), before)
            r = run_installer("update", "--target", t, "--force", "CLAUDE.md")
            self.assertOK(r)

    def test_I07_markers_duplicate_broken_or_in_code_fence(self):
        with TempDir() as t:
            example = f"# 説明\n\n```markdown\n{BEGIN}\n例\n<!-- END managed:{SID} -->\n```\n"
            write(t, "CLAUDE.md", example)
            self.assertOK(install(t, "--instructions", "claude"))
            c = (t / "CLAUDE.md").read_text(encoding="utf-8")
            self.assertTrue(c.startswith(example))  # the example is untouched, a real block appended
            self.assertEqual(c.count(BEGIN), 2)
        for broken in (f"{BEGIN}\nx\n", f"{BEGIN}\n<!-- END managed:{SID} -->\n{BEGIN}\n<!-- END managed:{SID} -->\n",
                       f"<!-- END managed:{SID} -->\n"):
            with TempDir() as t:
                write(t, "CLAUDE.md", broken)
                r = install(t, "--instructions", "claude")
                self.assertOK(r, 1)
                self.assertEqual((t / "CLAUDE.md").read_text(encoding="utf-8"), broken)
                self.assertFalse((t / "skills").exists())  # nothing written at all

    def test_I08_other_skill_blocks_and_unknown_files_kept(self):
        with TempDir() as t:
            other = "<!-- BEGIN managed:other-skill -->\nother\n<!-- END managed:other-skill -->\n"
            write(t, "CLAUDE.md", other)
            write(t, ".claude/skills/other-skill/SKILL.md", "---\nname: other-skill\n---\n")
            self.assertOK(install(t, "--instructions", "claude"))
            write(t, f".claude/skills/{SID}/notes-by-user.md", "メモ\n")
            r = run_installer("uninstall", "--target", t)
            self.assertOK(r)
            self.assertEqual((t / "CLAUDE.md").read_text(encoding="utf-8"), other)
            self.assertTrue((t / ".claude/skills/other-skill/SKILL.md").exists())
            self.assertTrue((t / f".claude/skills/{SID}/notes-by-user.md").exists())
            self.assertIn("unknown file", r.stdout)

    def test_I09_I10_uninstall_restores_bytes_crlf_bom_no_final_newline(self):
        cases = ["# A\nB\n", "﻿# A\r\nB\r\n", "# A\nno final newline", "", "﻿"]
        for content in cases:
            with TempDir() as t:
                (t / "CLAUDE.md").write_bytes(content.encode("utf-8"))
                write(t, "AGENTS.md", "keep\n")
                original = snapshot(t)
                self.assertOK(install(t, "--instructions", "claude,agents"))
                c = (t / "CLAUDE.md").read_bytes()
                if "\r\n" in content:
                    self.assertNotIn(b"\n", c.replace(b"\r\n", b""))  # EOL style preserved
                if content.startswith("﻿"):
                    self.assertTrue(c.startswith(b"\xef\xbb\xbf"))
                self.assertOK(run_installer("uninstall", "--target", t))
                self.assertEqual(snapshot(t), original, repr(content))

    def test_I11_dry_run_and_check_write_nothing(self):
        with TempDir() as t:
            write(t, "CLAUDE.md", "x\n")
            before = snapshot(t)
            self.assertOK(install(t, "--dry-run"))
            self.assertEqual(snapshot(t), before)
            self.assertOK(run_installer("check", "--target", t), 1)  # not installed
            self.assertEqual(snapshot(t), before)
            self.assertOK(install(t))
            after = snapshot(t)
            self.assertOK(run_installer("check", "--target", t))
            self.assertOK(run_installer("status", "--target", t))
            self.assertOK(run_installer("update", "--target", t, "--dry-run"))
            self.assertOK(run_installer("uninstall", "--target", t, "--dry-run"))
            self.assertEqual(snapshot(t), after)

    def test_I12_unmanaged_same_name_skill_and_broken_link(self):
        with TempDir() as t:
            write(t, f".claude/skills/{SID}/SKILL.md", "user's own\n")
            before = snapshot(t)
            r = install(t)
            self.assertOK(r, 1)
            self.assertIn("not managed", r.stdout)
            self.assertEqual(snapshot(t), before)
            # --force does not override files the installer never installed
            r = run_installer("install", "--target", t, "--client", "claude", "--force", f".claude/skills/{SID}/SKILL.md")
            self.assertOK(r, 1)
            self.assertIn("cannot be forced", r.stdout)
            self.assertEqual(snapshot(t), before)
        with TempDir() as t:
            (t / ".github/skills").mkdir(parents=True)
            (t / ".github/skills" / SID).symlink_to("../../nowhere")
            r = run_installer("install", "--target", t, "--client", "both", "--mode", "symlink")
            self.assertOK(r, 1)
            self.assertIn("broken symlink", r.stdout)

    def test_I13_traversal_external_link_and_bad_ledger(self):
        with TempDir() as t, TempDir() as outside:
            write(outside, "victim.txt", "keep")
            # parent directory is a symlink pointing outside: refuse to write through it
            (t / ".github").symlink_to(outside)
            r = install(t, "--instructions", "copilot")
            self.assertOK(r, 1)
            self.assertEqual(sorted(p.name for p in outside.iterdir()), ["victim.txt"])
        with TempDir() as t, TempDir() as outside:
            write(outside, "victim.txt", "keep")
            self.assertOK(install(t, "--instructions", "none"))
            lp = t / ".skill-installations" / f"{SID}.json"
            led = json.loads(lp.read_text(encoding="utf-8"))
            for bad in ({"../../outside/victim.txt": "sha256:x"}, {"/etc/passwd": "sha256:x"},
                        {"skills/other-skill/SKILL.md": "sha256:x"}):
                lp.write_text(json.dumps(dict(led, files=bad)), encoding="utf-8")
                r = run_installer("uninstall", "--target", t)
                self.assertOK(r, 2)
            lp.write_text(json.dumps(dict(led, links={f".claude/skills/{SID}": str(outside)})), encoding="utf-8")
            self.assertOK(run_installer("uninstall", "--target", t), 2)
            self.assertTrue((outside / "victim.txt").exists())
            lp.write_text("{broken", encoding="utf-8")
            r = run_installer("uninstall", "--target", t)
            self.assertOK(r, 2)
            self.assertIn("corrupt", r.stderr)

    def test_I14_write_failure_rolls_back(self):
        with TempDir() as t:
            write(t, "CLAUDE.md", "original\n")
            before = snapshot(t)
            r = install(t, "--instructions", "claude", env={"SKILL_INSTALLER_FAIL_AFTER": "5"})
            self.assertOK(r, 3)
            self.assertIn("rolled back", r.stderr)
            self.assertEqual(snapshot(t), before)
        with TempDir() as t:
            write(t, "CLAUDE.md", "original\n")
            write(t, ".github/copilot-instructions.md", "c\n")
            os.chmod(t / ".github", 0o555)
            try:
                before = snapshot(t)
                r = install(t, "--instructions", "claude,copilot")
                if os.geteuid() == 0:
                    self.skipTest("running as root: permissions are not enforced")
                self.assertOK(r, 3)
                self.assertEqual(snapshot(t), before)
            finally:
                os.chmod(t / ".github", 0o755)

    def test_I15_crash_leaves_journal_which_blocks_and_recovers(self):
        with TempDir() as t:
            write(t, "CLAUDE.md", "original\n")
            before = snapshot(t)
            r = install(t, "--instructions", "claude", env={"SKILL_INSTALLER_CRASH_AFTER": "4"})
            self.assertEqual(r.returncode, 99)
            self.assertTrue((t / ".skill-installations/.work/journal.json").exists())
            r = install(t)
            self.assertOK(r, 3)
            self.assertIn("recover", r.stderr)
            r = run_installer("recover", "--target", t)
            self.assertOK(r)
            self.assertEqual(snapshot(t), before)

    def test_I16_concurrent_change_and_lock(self):
        sys.path.insert(0, str(REPO / "tools"))
        from skill_installer.metadata import load_metadata
        from skill_installer.plan import Options, make_plan
        from skill_installer.txn import ConcurrentChange, apply_plan
        with TempDir() as t:
            write(t, "CLAUDE.md", "original\n")
            meta = load_metadata(REPO / "templates" / SID / "install.toml")
            plan = make_plan(t, meta, "install", Options("claude", "copy", ["claude"]), None)
            write(t, "CLAUDE.md", "user edited meanwhile\n")
            with self.assertRaises(ConcurrentChange):
                apply_plan(t, plan, SID)
            self.assertEqual((t / "CLAUDE.md").read_text(encoding="utf-8"), "user edited meanwhile\n")
            self.assertFalse((t / "skills").exists())
            (t / ".skill-installations/.work").mkdir(parents=True)
            (t / ".skill-installations/.work/lock").write_text("123")
            r = install(t)
            self.assertOK(r, 1)
            self.assertIn("lock", r.stderr)

    def test_I17_config_glossary_and_reviews_survive(self):
        with TempDir() as t:
            write(t, "docreview.toml", "schema_version = 1\n")
            write(t, "glossary.toml", "schema_version = 1\n")
            write(t, ".docreview/runs/x/manifest.json", "{}")
            r = install(t, "--init-config")
            self.assertOK(r)
            self.assertIn("not overwriting", r.stdout)
            self.assertOK(run_installer("uninstall", "--target", t))
            self.assertEqual((t / "docreview.toml").read_text(), "schema_version = 1\n")
            self.assertTrue((t / "glossary.toml").exists() and (t / ".docreview/runs/x/manifest.json").exists())
        with TempDir() as t:
            self.assertOK(install(t, "--init-config", "--instructions", "none"))
            self.assertTrue((t / "docreview.toml").exists())
            self.assertOK(run_installer("uninstall", "--target", t))
            self.assertTrue((t / "docreview.toml").exists())  # user-owned after creation

    def test_I18_copy_install_is_self_contained(self):
        with TempDir() as d:
            dist = self._dist_copy(d)
            t = d / "proj"
            write(t, "doc.md", "# 見出し\n\n割り込みを禁止しているため競合は発生しない。\n")
            self.assertOK(self._run(dist, "install", "--target", t, "--client", "shared", "--mode", "copy",
                                    "--instructions", "none"))
            shutil.rmtree(dist)
            script = t / ".claude/skills" / SID / "scripts/docreview.py"
            r = subprocess.run([sys.executable, str(script), "inventory", "--root", t, "--include", "*.md",
                                "--out", t / ".docreview/run"], capture_output=True, text=True)
            self.assertOK(r)
            r = subprocess.run([sys.executable, str(script), "lint", "--run", t / ".docreview/run"], capture_output=True, text=True)
            self.assertOK(r)
            self.assertIn("TECH-001/strong-claim", r.stdout)

    def test_I19_other_skill_without_installer_changes(self):
        with TempDir() as d:
            dist = d / "dist"
            write(dist, "skills/dummy-skill/SKILL.md",
                  "---\nname: dummy-skill\ndescription: dummy\nmetadata:\n  version: \"1.0.0\"\n---\n# Dummy\n")
            write(dist, "skills/dummy-skill/references/a.md", "# a\n")
            write(dist, "templates/dummy-skill/instructions.md", "dummy-skill を使うこと。\n")
            write(dist, "templates/dummy-skill/install.toml",
                  'schema_version = 1\nskill_id = "dummy-skill"\nsource = "skills/dummy-skill"\n'
                  'instructions_template = "templates/dummy-skill/instructions.md"\n')
            t = d / "proj"
            t.mkdir()
            meta = dist / "templates/dummy-skill/install.toml"
            self.assertOK(run_installer("install", "--target", t, "--metadata", meta, "--client", "claude"))
            self.assertIn("<!-- BEGIN managed:dummy-skill -->", (t / "CLAUDE.md").read_text(encoding="utf-8"))
            self.assertTrue((t / ".claude/skills/dummy-skill/references/a.md").exists())
            self.assertOK(run_installer("uninstall", "--target", t, "--metadata", meta))
            self.assertEqual(sorted(p.name for p in t.iterdir()), [])
            # traversal in metadata is refused
            write(dist, "templates/bad/install.toml", 'schema_version = 1\nskill_id = "bad"\nsource = "../x"\n')
            self.assertOK(run_installer("install", "--target", t, "--metadata", dist / "templates/bad/install.toml",
                                        "--client", "claude"), 2)

    def test_I20_switch_client_mode_and_instructions(self):
        with TempDir() as t:
            write(t, "AGENTS.md", "agents\n")
            self.assertOK(install(t, "--instructions", "claude,copilot"))
            # both -> shared, copy -> symlink, instructions -> agents only
            r = run_installer("update", "--target", t, "--client", "shared", "--mode", "symlink", "--instructions", "agents")
            self.assertOK(r)
            self.assertTrue((t / ".claude/skills" / SID).is_symlink())
            self.assertEqual(os.readlink(t / ".claude/skills" / SID), f"../../skills/{SID}")
            self.assertFalse((t / ".github/skills").exists())
            self.assertFalse((t / "CLAUDE.md").exists())  # created by the installer, now empty -> removed
            self.assertFalse((t / ".github").exists())
            self.assertIn(BEGIN, (t / "AGENTS.md").read_text(encoding="utf-8"))
            self.assertOK(run_installer("check", "--target", t))
            # back to copy mode
            self.assertOK(run_installer("update", "--target", t, "--mode", "copy", "--instructions", "none"))
            self.assertFalse((t / ".claude/skills" / SID).is_symlink())
            self.assertTrue((t / ".claude/skills" / SID / "SKILL.md").is_file())
            self.assertEqual((t / "AGENTS.md").read_text(encoding="utf-8"), "agents\n")
            self.assertOK(run_installer("uninstall", "--target", t))
            self.assertEqual(sorted(p.name for p in t.iterdir()), ["AGENTS.md"])


class DeploymentTest(unittest.TestCase):
    def test_repository_entries_in_sync(self):
        r = subprocess.run([sys.executable, str(REPO / "tools/verify_deployment.py")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_unsynced_copy_detected(self):
        with TempDir() as d:
            for part in ("skills", "templates", "tools", "vendor"):
                shutil.copytree(REPO / part, d / part, ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(REPO / "skills" / SID, d / ".github/skills" / SID, ignore=shutil.ignore_patterns("__pycache__"))
            ok = subprocess.run([sys.executable, str(d / "tools/verify_deployment.py"), "--repo", d], capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stdout)
            (d / "skills" / SID / "references/workflow.md").write_text("changed\n", encoding="utf-8")
            r = subprocess.run([sys.executable, str(d / "tools/verify_deployment.py"), "--repo", d], capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("copy differs", r.stdout)

    def test_portable_frontmatter_rules(self):
        with TempDir() as d:
            shutil.copytree(REPO / "skills", d / "skills", ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(REPO / "templates", d / "templates")
            md = d / "skills" / SID / "SKILL.md"
            md.write_text(md.read_text(encoding="utf-8").replace("license:", "context: fork\nlicense:"), encoding="utf-8")
            r = subprocess.run([sys.executable, str(REPO / "tools/verify_deployment.py"), "--repo", d], capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("client specific", r.stdout)


if __name__ == "__main__":
    unittest.main()
