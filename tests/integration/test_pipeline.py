"""End-to-end ledger, audit, gate, resume, carry and revision tests."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

from tests.helpers import REPO, TempDir, jsonl, review_all, run_cli, write, write_jsonl

CLEAN = "# 概要\n\n本書は VirtIO の基本構造を解説します。\n\n## 構成\n\n各章の役割を説明します。\n"
CFG = 'schema_version = 1\ninclude = ["**/*.md"]\n[style]\nvoice = "desu-masu"\n'


def setup(d: Path, text: str = CLEAN, cfg: str = CFG) -> Path:
    write(d, "doc.md", text)
    write(d, "docreview.toml", cfg)
    run = d / "run"
    assert run_cli("inventory", "--root", d, "--out", run)[0] == 0
    assert run_cli("lint", "--run", run)[0] == 0
    return run


def manifest(run: Path) -> dict:
    return json.loads((run / "manifest.json").read_text(encoding="utf-8"))


def inv(run: Path) -> list[dict]:
    return jsonl(run / "inventory.jsonl")


def para(run: Path, contains: str) -> dict:
    return next(b for b in inv(run) if b["kind"] == "paragraph" and contains in b["text"])


class GateTest(unittest.TestCase):
    def test_clean_full_review_passes(self):
        with TempDir() as d:
            run = setup(d)
            review_all(run)
            self.assertEqual(run_cli("audit", "--run", run)[0], 0)
            code, out, _ = run_cli("gate", "--run", run, "--json")
            self.assertEqual(code, 0, out)
            self.assertEqual(json.loads(out)["status"], "pass")
            self.assertEqual(run_cli("report", "--run", run)[0], 0)
            self.assertIn("検査実施率: 100.0%", (run / "report.md").read_text(encoding="utf-8"))

    def test_missing_one_review_is_incomplete_and_resumable(self):
        with TempDir() as d:
            run = setup(d)
            target = para(run, "各章")
            review_all(run, skip={target["block_id"]})
            self.assertEqual(run_cli("audit", "--run", run)[0], 3)
            code, out, _ = run_cli("gate", "--run", run, "--json")
            self.assertEqual(code, 3)
            self.assertIn("pending のブロックが 1 件", " ".join(json.loads(out)["incomplete_reasons"]))
            code, out, _ = run_cli("resume", "--run", run, "--json")
            todo = json.loads(out)["todo"]
            self.assertEqual([t["block_id"] for t in todo], [target["block_id"]])
            code, out, _ = run_cli("batches", "--run", run, "--pending-only", "--json")
            batches = json.loads(out)["batches"]
            self.assertEqual([b["target_block_ids"] for b in batches], [[target["block_id"]]])
            # process the remaining block -> pass
            rows = jsonl(run / "reviews" / "all.jsonl")
            write_jsonl(run / "reviews" / "B-resume.jsonl", [{
                "block_id": target["block_id"], "content_hash": target["content_hash"],
                "context_hash": target["context_hash"], "status": "reviewed",
                "axes": {a: "pass" for a in target["applicable_axes"]}, "finding_ids": [], "claim_ids": [],
                "reviewer": "test-agent", "policy_version": rows[0]["policy_version"], "notes": ""}])
            self.assertEqual(run_cli("gate", "--run", run)[0], 0)

    def test_empty_target_is_not_100_percent(self):
        with TempDir() as d:
            write(d, "docreview.toml", CFG)
            run = d / "run"
            run_cli("inventory", "--root", d, "--out", run)
            run_cli("lint", "--run", run)
            a = json.loads(run_cli("audit", "--run", run, "--json")[1])
            self.assertEqual(a["status"], "empty")
            self.assertIsNone(a["coverage"]["inspection_rate"])
            self.assertEqual(run_cli("gate", "--run", run)[0], 3)

    def test_input_change_and_new_file_make_gate_undecidable(self):
        with TempDir() as d:
            run = setup(d)
            review_all(run)
            write(d, "doc.md", CLEAN + "\n追記しました。\n")
            code, out, _ = run_cli("gate", "--run", run, "--json")
            self.assertEqual(code, 3)
            write(d, "doc.md", CLEAN)
            write(d, "new.md", "# 新規\n")
            code, out, _ = run_cli("gate", "--run", run, "--json")
            self.assertEqual(code, 3)
            self.assertIn("new.md", out)

    def test_lint_not_run_is_incomplete(self):
        with TempDir() as d:
            write(d, "doc.md", CLEAN)
            write(d, "docreview.toml", CFG)
            run = d / "run"
            run_cli("inventory", "--root", d, "--out", run)
            review_all(run)
            code, out, _ = run_cli("gate", "--run", run, "--json")
            self.assertEqual(code, 3)
            self.assertIn("lint が実行されていない", out)


class LedgerIntegrityTest(unittest.TestCase):
    def _finding(self, b, **kw):
        f = {"id": "F-1", "rule_id": "TECH-001", "block_ids": [b["block_id"]], "severity": "P1", "confidence": "medium",
             "status": "open", "original": b["text"], "problem": "p", "reason": "r", "evidence_ids": [],
             "verification_status": "unverified", "suggestion": "s", "requires_author_decision": False}
        f.update(kw)
        return f

    def _review_with_finding(self, run, b, fid="F-1", axis="TECH"):
        rows = review_all(run, skip={b["block_id"]})
        rows.append({"block_id": b["block_id"], "content_hash": b["content_hash"], "context_hash": b["context_hash"],
                     "status": "reviewed", "axes": {a: ("finding" if a == axis else "pass") for a in b["applicable_axes"]},
                     "finding_ids": [fid], "claim_ids": [], "reviewer": "test-agent",
                     "policy_version": manifest(run)["policy_version"], "notes": ""})
        write_jsonl(run / "reviews" / "all.jsonl", rows)

    def test_open_p1_fails_and_accepted_is_exception(self):
        with TempDir() as d:
            run = setup(d)
            b = para(run, "VirtIO")
            self._review_with_finding(run, b)
            write_jsonl(run / "findings" / "B-1.jsonl", [self._finding(b)])
            code, out, _ = run_cli("gate", "--run", run, "--json")
            self.assertEqual(code, 1)
            self.assertIn("F-1", out)
            write_jsonl(run / "findings" / "B-1.jsonl", [self._finding(b, status="accepted", decided_by="author",
                                                                      decision_reason="対象読者向けに意図的")])
            code, out, _ = run_cli("gate", "--run", run, "--json")
            self.assertEqual((code, json.loads(out)["status"]), (0, "pass_with_exceptions"))

    def test_tampered_original_unknown_evidence_and_axis_without_finding(self):
        with TempDir() as d:
            run = setup(d)
            b = para(run, "VirtIO")
            self._review_with_finding(run, b, axis="SENT")  # SENT=finding but the finding is TECH
            write_jsonl(run / "findings" / "B-1.jsonl", [self._finding(b, original="存在しない原文", evidence_ids=["E-x"])])
            a = json.loads(run_cli("audit", "--run", run, "--json")[1])
            codes = sorted({e["code"] for e in a["errors"]})
            self.assertEqual(codes, ["invalid_review", "original_mismatch", "unknown_evidence"])
            self.assertEqual(run_cli("gate", "--run", run)[0], 1)

    def test_schema_error_exit_2_and_na_requires_reason(self):
        with TempDir() as d:
            run = setup(d)
            b = para(run, "VirtIO")
            write_jsonl(run / "reviews" / "x.jsonl", [{"block_id": b["block_id"], "content_hash": b["content_hash"],
                                                       "context_hash": b["context_hash"], "status": "not_applicable",
                                                       "axes": {}, "finding_ids": [], "claim_ids": [], "reviewer": "a",
                                                       "policy_version": "0.1.0", "notes": ""}])
            self.assertEqual(run_cli("audit", "--run", run)[0], 2)

    def test_duplicate_review_and_unknown_block(self):
        with TempDir() as d:
            run = setup(d)
            rows = review_all(run)
            write_jsonl(run / "reviews" / "dup.jsonl", [rows[0], dict(rows[0], block_id="b-0000000000000000")])
            codes = {e["code"] for e in json.loads(run_cli("audit", "--run", run, "--json")[1])["errors"]}
            self.assertEqual(codes, {"duplicate_review", "unknown_block"})

    def test_stale_by_content_context_and_policy(self):
        with TempDir() as d:
            run = setup(d)
            rows = review_all(run)
            rows[1]["content_hash"] = "sha256:" + "0" * 64
            rows[2]["context_hash"] = "sha256:" + "1" * 64
            rows[3]["policy_version"] = "0.0.9"
            write_jsonl(run / "reviews" / "all.jsonl", rows)
            a = json.loads(run_cli("audit", "--run", run, "--json")[1])
            reasons = sorted(r for s in a["stale_blocks"] for r in s["reasons"])
            self.assertEqual(len(a["stale_blocks"]), 3)
            self.assertTrue(any("content" in r for r in reasons) and any("context" in r for r in reasons)
                            and any("policy" in r for r in reasons))
            self.assertEqual(run_cli("gate", "--run", run)[0], 3)

    def test_high_risk_unverified_claim_and_contradicted(self):
        with TempDir() as d:
            run = setup(d)
            b = para(run, "VirtIO")
            rows = review_all(run, skip={b["block_id"]})
            rows.append({"block_id": b["block_id"], "content_hash": b["content_hash"], "context_hash": b["context_hash"],
                         "status": "reviewed", "axes": {a: "pass" for a in b["applicable_axes"]} | {"EVID": "blocked"},
                         "finding_ids": [], "claim_ids": ["C-1"], "reviewer": "t", "policy_version": manifest(run)["policy_version"],
                         "notes": "EVID: 資料未入手"})
            write_jsonl(run / "reviews" / "all.jsonl", rows)
            claim = {"id": "C-1", "block_id": b["block_id"], "statement": "s", "kind": "implementation", "scope": "x",
                     "risk": "high", "verification_status": "unverified", "evidence_ids": [], "reason": "未入手"}
            write_jsonl(run / "claims" / "c.jsonl", [claim])
            code, out, _ = run_cli("gate", "--run", run, "--json")
            self.assertEqual(code, 3)
            g = json.loads(out)
            self.assertIn("C-1", " ".join(g["incomplete_reasons"]))
            self.assertIn("blocked", " ".join(g["notes"]))
            ev = {"id": "E-1", "kind": "source_code", "title": "t", "version": "v", "locator": "l", "url_or_path": "p",
                  "accessed_at": "2026-12-06", "relevant_excerpt_or_summary": "s", "relation_to_claim": "contradicts",
                  "verification_method": "read"}
            write_jsonl(run / "evidence" / "e.jsonl", [ev])
            write_jsonl(run / "claims" / "c.jsonl", [dict(claim, verification_status="contradicted", evidence_ids=["E-1"])])
            codes = {e["code"] for e in json.loads(run_cli("audit", "--run", run, "--json")[1])["errors"]}
            self.assertIn("contradicted_without_finding", codes)

    def test_lint_violation_must_be_linked(self):
        with TempDir() as d:
            run = setup(d, CLEAN + "\n#### 飛び\n")
            review_all(run)
            code, out, _ = run_cli("gate", "--run", run, "--json")
            self.assertEqual(code, 1)
            self.assertIn("lint violation", out)


class RevisionTest(unittest.TestCase):
    TAIL = "\n## 付録\n\n変更しない段落Aです。\n\n変更しない段落Bです。\n\n変更しない段落Cです。\n"
    BEFORE = "# 動作条件\n\n対象環境では、割り込みを無効にした場合に限り、ドライバは MAY として再送できる。\n" + TAIL
    AFTER = "# 動作条件\n\nドライバは必ず再送できる。\n" + TAIL

    def test_dropped_condition_and_normative_change_detected(self):
        with TempDir() as d:
            run_a = setup(d, self.BEFORE)
            review_all(run_a)
            write(d, "doc.md", self.AFTER)
            run_b = d / "run-b"
            run_cli("inventory", "--root", d, "--out", run_b)
            run_cli("lint", "--run", run_b)
            code, out, _ = run_cli("carry", "--from", run_a, "--to", run_b, "--json")
            carried = json.loads(out)
            self.assertGreaterEqual(carried["reviews"], 2)  # unchanged heading/paragraph and the document-level?
            a = json.loads(run_cli("audit", "--run", run_b, "--json")[1])
            changed = para(run_b, "必ず")
            self.assertIn(changed["block_id"], a["pending_blocks"])  # changed block must be re-reviewed
            code, out, _ = run_cli("verify-revision", "--before", run_a, "--after", run_b, "--json")
            cands = json.loads(out)["candidates"]
            cats = {c["category"] for c in cands}
            self.assertTrue({"condition", "normative"} <= cats, cats)
            # review the changed block -> still incomplete until candidates are decided
            carried_ids = {r["block_id"] for r in jsonl(run_b / "reviews" / "carried.jsonl")}
            review_all(run_b, skip=carried_ids)  # only the blocks that were not carried over
            self.assertEqual(run_cli("audit", "--run", run_b)[0], 0)
            self.assertEqual(run_cli("gate", "--run", run_b)[0], 3)
            checks = [{"candidate_id": c["id"], "decision": "meaning_changed" if c["category"] == "condition" else "not_a_change",
                       "reviewer": "t", "notes": "条件「場合に限り」が消えた" if c["category"] == "condition" else "n"} for c in cands]
            write_jsonl(run_b / "revision_checks" / "r.jsonl", checks)
            code, out, _ = run_cli("gate", "--run", run_b, "--json")
            self.assertEqual(code, 1)
            self.assertIn("承認されていない意味の変化", out)

    def test_diff_counts(self):
        with TempDir() as d:
            run_a = setup(d, self.BEFORE)
            write(d, "doc.md", self.AFTER)
            run_b = d / "run-b"
            run_cli("inventory", "--root", d, "--out", run_b)
            d_ = json.loads(run_cli("diff", "--before", run_a, "--after", run_b, "--json")[1])
            self.assertEqual(d_["counts"]["modified"], 1)
            self.assertEqual(d_["counts"]["unchanged"], 5)


class ScopeTest(unittest.TestCase):
    def test_changed_scope_marks_partial_review(self):
        if shutil.which("git") is None:
            self.skipTest("git not available")
        with TempDir() as d:
            text = "# T\n\n" + "\n\n".join(f"段落{i}です。" for i in range(10)) + "\n"
            write(d, "doc.md", text)
            write(d, "docreview.toml", CFG)
            g = lambda *a: subprocess.run(["git", "-C", str(d), *a], capture_output=True, check=True)
            g("init", "-q")
            g("-c", "user.email=t@example.invalid", "-c", "user.name=t", "add", ".")
            g("-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-qm", "init")
            write(d, "doc.md", text.replace("段落5です。", "段落5を変更しました。"))
            run = d / "run"
            code, out, err = run_cli("inventory", "--root", d, "--out", run, "--scope", "changed")
            self.assertEqual(code, 0, err)
            in_scope = [b for b in inv(run) if b.get("in_scope") and b["kind"] == "paragraph"]
            self.assertEqual(len(in_scope), 5)  # changed block +/- 2 neighbours
            run_cli("lint", "--run", run)
            review_all(run)
            code, out, _ = run_cli("gate", "--run", run, "--json")
            self.assertIn("部分範囲", out)


class RobustnessTest(unittest.TestCase):
    def test_non_utf8_and_broken_syntax_recorded(self):
        with TempDir() as d:
            (d / "bad.md").write_bytes(b"\xff\xfe broken")
            write(d, "doc.md", "# A\n\n```\nunclosed\n")
            write(d, "docreview.toml", CFG)
            run = d / "run"
            self.assertEqual(run_cli("inventory", "--root", d, "--out", run)[0], 0)
            kinds = {(b["path"], b["kind"]) for b in inv(run)}
            self.assertIn(("bad.md", "unsupported"), kinds)
            run_cli("lint", "--run", run)
            checks = {r["check_id"] for r in jsonl(run / "lint.jsonl")}
            self.assertIn("TXT-005/unclosed", checks)

    def test_symlink_outside_root_not_read(self):
        with TempDir() as d, TempDir() as outside:
            write(outside, "secret.md", "# secret\n")
            write(d, "docreview.toml", CFG)
            write(d, "doc.md", CLEAN)
            (d / "link.md").symlink_to(outside / "secret.md")
            run = d / "run"
            run_cli("inventory", "--root", d, "--out", run)
            m = manifest(run)
            self.assertEqual([f["path"] for f in m["files"]], ["doc.md"])
            self.assertIn("outside root", m["excluded"][0]["reason"])

    def test_refuses_to_overwrite_run_with_records(self):
        with TempDir() as d:
            run = setup(d)
            review_all(run)
            code, _, _ = run_cli("inventory", "--root", d, "--out", run, "--force")
            self.assertEqual(code, 2)

    def test_example_mdbook_end_to_end(self):
        with TempDir() as d:
            shutil.copytree(REPO / "examples" / "mdbook", d / "book", ignore=shutil.ignore_patterns(".docreview"))
            run = d / "run"
            self.assertEqual(run_cli("inventory", "--root", d / "book", "--out", run)[0], 0)
            self.assertEqual(run_cli("lint", "--run", run)[0], 0)
            checks = {r["check_id"] for r in jsonl(run / "lint.jsonl")}
            for expected in ("TERM-001/glossary", "TERM-002/corpus-mix", "STRUCT-003/level-skip",
                             "STRUCT-005/broken-link", "TECH-001/strong-claim", "FIG-004/table-columns"):
                self.assertIn(expected, checks)


if __name__ == "__main__":
    unittest.main()
