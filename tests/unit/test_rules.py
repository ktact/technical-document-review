import json
import unittest

from tests.helpers import TempDir, jsonl, run_cli, write
from docreview_core.rules import check_glossary, load_catalog, mask_prose, run_check_tests, Term


def lint_of(root, files: dict[str, str], config: str = "", glossary: str | None = None):
    for rel, text in files.items():
        write(root, rel, text)
    cfg = 'schema_version = 1\ninclude = ["**/*.md"]\n' + config
    if glossary is not None:
        write(root, "glossary.toml", glossary)
        cfg += '\n[style]\nterm_policy = "glossary.toml"\n' if "[style]" not in config else ""
    write(root, "docreview.toml", cfg)
    run = root / "run"
    code, out, err = run_cli("inventory", "--root", root, "--out", run)
    assert code == 0, err
    code, out, err = run_cli("lint", "--run", run)
    assert code == 0, err
    return jsonl(run / "lint.jsonl")


GLOSSARY = '''schema_version = 1
[[term]]
id = "descriptor"
preferred = "ディスクリプタ"
variants = ["記述子"]
context = "virtqueue の要素"
policy = "exact"
status = "confirmed"
reason = "採用表記"
protected = ["記述子テーブル番号"]
evidence = [{title = "style", locator = "x", accessed_at = "2026-12-06"}]
'''


class CatalogTest(unittest.TestCase):
    def test_embedded_examples(self):
        self.assertEqual(run_check_tests(load_catalog()), [])

    def test_every_rule_has_required_fields_and_candidate_has_counterexample(self):
        cat = load_catalog()
        self.assertGreaterEqual(len(cat.rules), 30)
        for chk in cat.checks:
            if chk.type == "regex":
                self.assertTrue(any(t["expect"] == 0 for t in chk.tests), f"{chk.id} lacks a counterexample")
                self.assertTrue(any(t["expect"] == 1 for t in chk.tests), f"{chk.id} lacks a positive example")

    def test_rule_list_cli(self):
        code, out, _ = run_cli("rules", "list", "--json")
        self.assertEqual(code, 0)
        self.assertIn("TECH-001", {r["id"] for r in json.loads(out)["rules"]})


class MaskTest(unittest.TestCase):
    def test_mask_keeps_length_and_hides_code_urls(self):
        s = "文 `必ず` と https://ex.com/必ず と [リンク](a.md#必ず)。"
        m = mask_prose(s)
        self.assertEqual(len(m), len(s))
        self.assertNotIn("必ず", m)
        self.assertIn("リンク", m)


class LintTest(unittest.TestCase):
    def test_protected_regions_no_false_positive(self):
        with TempDir() as d:
            res = lint_of(d, {"a.md": "# 見出し\n\n`記述子` と `is_safe()` は識別子。\n\n```c\n// 記述子 必ず\n```\n\n> 記述子 は必ず引用。\n"},
                          glossary=GLOSSARY)
            self.assertEqual([r for r in res if r["check_id"] == "TERM-001/glossary"], [])
            # quotes keep TECH/EVID review (attribution and use), but code is never scanned
            self.assertEqual([r["line"] for r in res if r["check_id"] == "TECH-001/strong-claim"], [9])

    def test_glossary_exact_violation_and_quote_mention_candidate(self):
        with TempDir() as d:
            res = lint_of(d, {"a.md": "記述子を書き込む。\n\n「記述子」ではなく「ディスクリプタ」と書く。\n"}, glossary=GLOSSARY)
            g = [r for r in res if r["check_id"] == "TERM-001/glossary"]
            self.assertEqual([(r["line"], r["kind"]) for r in g], [(1, "violation"), (3, "candidate")])

    def test_protected_string_suppresses_only_inside(self):
        with TempDir() as d:
            res = lint_of(d, {"a.md": "記述子テーブル番号を参照する。記述子も使う。\n"}, glossary=GLOSSARY)
            g = [r for r in res if r["check_id"] == "TERM-001/glossary"]
            self.assertEqual(len(g), 1)
            self.assertEqual(g[0]["column"], 16)

    def test_cross_file_inconsistency(self):
        with TempDir() as d:
            res = lint_of(d, {"ch1.md": "ディスクリプタを使う。\n", "ch2.md": "記述子を使う。\n"}, glossary=GLOSSARY)
            mix = [r for r in res if r["check_id"] == "TERM-002/corpus-mix"]
            self.assertEqual(len(mix), 1)
            self.assertIn("2ファイル", mix[0]["message"])

    def test_queue_noun_and_verb_not_unified(self):
        # no glossary entry may force 'queue' into one translation; lint stays silent on it
        with TempDir() as d:
            res = lint_of(d, {"a.md": "リクエストを queue する。queue は FIFO である。\n"})
            self.assertEqual([r for r in res if r["rule_id"].startswith("TERM")], [])

    def test_structure_checks(self):
        with TempDir() as d:
            res = lint_of(d, {
                "a.md": "# A\n\n### skip\n\n[b](b.md#none) [ok](b.md#目的) [](b.md) [x](missing.md) [ext](https://e.com)\n\n| a | b |\n|---|---|\n| 1 |\n\n![](img.png)\n",
                "b.md": "# B\n\n## 目的\n"})
            ids = sorted({r["check_id"] for r in res if r["kind"] == "violation"})
            self.assertEqual(ids, ["FIG-004/table-columns", "STRUCT-003/level-skip", "STRUCT-005/broken-link",
                                   "STRUCT-006/empty-link-label"])
            broken = [r["match"] for r in res if r["check_id"] == "STRUCT-005/broken-link"]
            self.assertEqual(sorted(broken), ["b.md#none", "img.png", "missing.md"])

    def test_mdbook_html_link_maps_to_md(self):
        with TempDir() as d:
            res = lint_of(d, {"src/a.md": "[b](b.html)\n", "src/b.md": "# B\n"})
            self.assertEqual([r for r in res if r["check_id"] == "STRUCT-005/broken-link"], [])

    def test_voice_and_exceptions(self):
        with TempDir() as d:
            cfg = ('[style]\nvoice = "desu-masu"\n\n[[exception]]\nrule_id = "TECH-001/strong-claim"\n'
                   'paths = ["a.md"]\nreason = "test"\napproved_by = "author"\n')
            res = lint_of(d, {"a.md": "解説します。競合は発生しない。\n"}, config=cfg)
            self.assertIn("TXT-002/voice", {r["check_id"] for r in res})
            self.assertNotIn("TECH-001/strong-claim", {r["check_id"] for r in res})
            meta = json.loads((d / "run" / "lint.json").read_text(encoding="utf-8"))
            self.assertEqual(len(meta["summary"]["suppressed"]), 1)

    def test_identifier_containing_banned_word_untouched(self):  # E10
        with TempDir() as d:
            g = GLOSSARY.replace('variants = ["記述子"]', 'variants = ["記述子", "desc"]')
            res = lint_of(d, {"a.md": "フィールド virtq_desc と desc_table を使う。\n"}, glossary=g)
            self.assertEqual([r for r in res if r["check_id"] == "TERM-001/glossary"], [])


class GlossaryTest(unittest.TestCase):
    def test_check_glossary_problems(self):
        t = [Term("a", "X", ["Y"], "exact", "c", "r", "provisional"),
             Term("b", "Y", ["X"], "suggest", "c", "r", "confirmed")]
        msgs = " ".join(p["message"] for p in check_glossary(t))
        self.assertIn("non-confirmed", msgs)
        self.assertIn("without evidence", msgs)
        self.assertIn("preferred form of", msgs)

    def test_export_md_and_prh_from_single_source(self):
        with TempDir() as d:
            write(d, "glossary.toml", GLOSSARY)
            write(d, "docreview.toml", 'schema_version = 1\n[style]\nterm_policy = "glossary.toml"\nuse_builtin_glossary = false\n')
            code, out, _ = run_cli("glossary", "export", "--root", d, "--format", "md")
            self.assertEqual(code, 0)
            self.assertIn("| descriptor |", out)
            code, out, _ = run_cli("glossary", "export", "--root", d, "--format", "prh")
            self.assertIn('expected: "ディスクリプタ"', out)
            self.assertIn('- "記述子"', out)


if __name__ == "__main__":
    unittest.main()


class LongSentenceMaskTest(unittest.TestCase):
    def test_link_destinations_do_not_count_toward_length(self):
        from tests.helpers import TempDir
        url = "https://example.com/" + "a" * 200
        with TempDir() as d:
            res = lint_of(d, {"a.md": f"詳しくは[資料]({url})を読んでください。\n"})
            self.assertFalse([r for r in res if r["check_id"] == "TXT-004/long-sentence"])
