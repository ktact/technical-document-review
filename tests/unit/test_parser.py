import unittest

from tests.helpers import SCRIPTS  # noqa: F401  (sets sys.path)
from docreview_core.parser import parse_markdown, slugify, split_lines


def kinds(text: str):
    return [(b.kind, b.start_line, b.end_line) for b in parse_markdown(text.split("\n")) if b.is_leaf]


class ParserTest(unittest.TestCase):
    def test_empty_document(self):
        self.assertEqual(parse_markdown([]), [])
        self.assertEqual([b for b in parse_markdown(["", "  "])], [])

    def test_headings_and_paragraphs(self):
        self.assertEqual(kinds("# A\n\npara1\npara2\n\nSetext\n---"),
                         [("heading", 1, 1), ("paragraph", 3, 4), ("heading", 6, 7)])

    def test_fenced_code_protects_markdown_inside(self):
        ks = kinds("```md\n# not heading\n- not list\n```\ntext")
        self.assertEqual(ks, [("code", 1, 4), ("paragraph", 5, 5)])

    def test_tilde_fence_and_longer_closing(self):
        self.assertEqual(kinds("~~~~\n~~~\n~~~~~"), [("code", 1, 3)])

    def test_unclosed_fence_is_recorded(self):
        blocks = parse_markdown("```c\nint x;".split("\n"))
        self.assertEqual(blocks[0].issues, ["unclosed_fence"])

    def test_mermaid_is_diagram(self):
        self.assertEqual(kinds("```mermaid\ngraph TD\n```")[0][0], "diagram")

    def test_nested_list_leaves_not_double_counted(self):
        text = "- a\n  - b\n\n    b2\n- c\n  ```\n  code\n  ```"
        blocks = parse_markdown(text.split("\n"))
        leaves = [(b.kind, b.start_line, b.end_line) for b in blocks if b.is_leaf]
        self.assertEqual(leaves, [("paragraph", 1, 1), ("paragraph", 2, 2), ("paragraph", 4, 4),
                                  ("paragraph", 5, 5), ("code", 6, 8)])
        # every leaf has a container parent; line ranges of leaves do not overlap
        spans = sorted((s, e) for _, s, e in leaves)
        for (s1, e1), (s2, e2) in zip(spans, spans[1:]):
            self.assertLess(e1, s2)

    def test_blockquote_and_alert(self):
        blocks = parse_markdown("> quoted\n> line\n\n> [!NOTE]\n> note".split("\n"))
        bq = [b for b in blocks if b.kind == "blockquote"]
        self.assertEqual(len(bq), 2)
        self.assertEqual(bq[1].attrs.get("alert"), "NOTE")

    def test_table_footnote_linkdef_html_math_include(self):
        text = "| a | b |\n|---|---|\n| 1 | 2 |\n\n[^1]: note\n[x]: https://e.com\n\n<div>\nx\n</div>\n\n$$\nE=mc^2\n$$\n\n{{#include ../a.rs:1:3}}"
        self.assertEqual([k for k, _, _ in kinds(text)],
                         ["table", "footnote_def", "link_definition", "html", "math", "include"])

    def test_front_matter(self):
        self.assertEqual(kinds("---\ntitle: x\n---\n# H")[0], ("front_matter", 1, 3))

    def test_image_only_paragraph(self):
        self.assertEqual(kinds("![図](a.png)")[0][0], "image")

    def test_html_comment_multiline(self):
        self.assertEqual(kinds("<!-- a\nb -->\ntext")[0], ("html", 1, 2))

    def test_crlf_and_bom(self):
        texts, raws = split_lines("﻿# 見出し\r\n\r\n本文\r\n".encode("utf-8"))
        self.assertEqual(texts, ["# 見出し", "", "本文"])
        self.assertTrue(raws[0].endswith(b"\r\n"))
        self.assertEqual(kinds("\n".join(texts)), [("heading", 1, 1), ("paragraph", 3, 3)])

    def test_identical_paragraphs_have_distinct_positions(self):
        ks = kinds("同じ。\n\n同じ。")
        self.assertEqual(ks, [("paragraph", 1, 1), ("paragraph", 3, 3)])

    def test_long_document_line_ranges(self):
        text = "\n\n".join(f"段落{i}。" for i in range(500))
        ks = kinds(text)
        self.assertEqual(len(ks), 500)
        self.assertEqual(ks[-1], ("paragraph", 999, 999))

    def test_slugify(self):
        self.assertEqual(slugify("ディスクリプタ テーブル"), "ディスクリプタ-テーブル")
        self.assertEqual(slugify("`code` and *em*"), "code-and-em")

    def test_matches_markdown_it_block_starts_when_available(self):
        try:
            from markdown_it import MarkdownIt
        except ImportError:
            self.skipTest("markdown-it-py not installed (optional cross-check)")
        from tests.helpers import FIXTURES
        text = (FIXTURES / "structure.md").read_text(encoding="utf-8")
        md = MarkdownIt("commonmark").enable("table")
        tokens = md.parse(text)
        ref = sorted({(t.map[0] + 1) for t in tokens if t.map and t.type in
                      ("heading_open", "paragraph_open", "fence", "code_block", "table_open", "html_block", "hr")
                      and t.level == 0})
        ours = sorted({b.start_line for b in parse_markdown(text.split("\n"))
                       if b.parent is None and b.kind in ("heading", "paragraph", "code", "diagram", "table", "html",
                                                          "thematic_break", "image")})
        self.assertEqual(ours, ref)


if __name__ == "__main__":
    unittest.main()
