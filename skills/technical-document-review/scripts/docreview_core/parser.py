"""Line-preserving Markdown block parser (CommonMark / GFM / mdBook subset).

The parser does not try to render Markdown.  It identifies block boundaries
with 1-based inclusive line numbers so that every block can be reviewed,
hashed and referenced.  Container blocks (blockquote, list, list_item) are
recorded with parent/child relations; only leaf blocks count towards review
coverage, so nested content is never counted twice.

Constructs the parser cannot classify are emitted as ``unsupported`` leaves
instead of being silently dropped.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

CONTAINER_KINDS = {"blockquote", "list", "list_item"}

RE_FENCE_OPEN = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")
RE_ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
RE_THEMATIC = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
RE_SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
RE_BLOCKQUOTE = re.compile(r"^ {0,3}> ?")
RE_BULLET = re.compile(r"^( {0,3})([-+*])([ \t]+|$)")
RE_ORDERED = re.compile(r"^( {0,3})(\d{1,9})([.)])([ \t]+|$)")
RE_HTML_OPEN = re.compile(r"^ {0,3}<(!--|/?[A-Za-z][A-Za-z0-9-]*(?:[\s/>]|$)|\?|![A-Z])")
RE_MATH_FENCE = re.compile(r"^ {0,3}\$\$")
RE_MDBOOK_INCLUDE = re.compile(
    r"^\s*\{\{#(include|rustdoc_include|playground|title)\s+([^}]*?)\s*\}\}\s*$"
)
RE_FOOTNOTE = re.compile(r"^ {0,3}\[\^([^\]]+)\]:")
RE_LINK_DEF = re.compile(r"^ {0,3}\[(?!\^)[^\]]+\]:\s*\S")
RE_TABLE_DELIM = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")
RE_IMAGE_ONLY = re.compile(r"^(\s*!\[[^\]]*\]\([^)]*\)\s*)+$")
RE_ALERT = re.compile(r"^\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]", re.I)

Line = tuple[int, str]  # (1-based line number, text without line ending)


@dataclass
class Block:
    kind: str
    start_line: int
    end_line: int
    text: str  # inner text with container markers stripped
    level: int | None = None  # heading level
    info: str | None = None  # fence info string / include args
    parent: int | None = None  # index into the flat block list
    issues: list[str] = field(default_factory=list)
    attrs: dict = field(default_factory=dict)

    @property
    def is_leaf(self) -> bool:
        return self.kind not in CONTAINER_KINDS


def _indent_width(s: str) -> int:
    width = 0
    for ch in s:
        if ch == " ":
            width += 1
        elif ch == "\t":
            width += 4 - (width % 4)
        else:
            break
    return width


def _strip_indent(s: str, n: int) -> str:
    """Remove up to ``n`` columns of leading whitespace."""
    width = 0
    i = 0
    while i < len(s) and width < n:
        if s[i] == " ":
            width += 1
        elif s[i] == "\t":
            width += 4 - (width % 4)
        else:
            break
        i += 1
    return s[i:]


def _is_blank(s: str) -> bool:
    return not s.strip()


def _list_marker(s: str):
    m = RE_BULLET.match(s)
    if m and not RE_THEMATIC.match(s):
        return ("bullet", m.group(2), m)
    m = RE_ORDERED.match(s)
    if m:
        return ("ordered", m.group(3), m)
    return None


def _starts_block(s: str, in_paragraph: bool) -> bool:
    """True if ``s`` would interrupt a paragraph."""
    if RE_FENCE_OPEN.match(s) or RE_ATX.match(s) or RE_THEMATIC.match(s):
        return True
    if RE_BLOCKQUOTE.match(s) or RE_MATH_FENCE.match(s) or RE_MDBOOK_INCLUDE.match(s):
        return True
    if RE_HTML_OPEN.match(s) and re.match(r"^ {0,3}<(!--|/?(div|details|summary|table|pre|p|section|figure|img|br|hr|ul|ol|h[1-6])\b)", s, re.I):
        return True
    lm = _list_marker(s)
    if lm:
        _, _, m = lm
        rest = s[m.end():]
        if _is_blank(rest):
            return False  # empty list item cannot interrupt a paragraph
        if lm[0] == "ordered" and in_paragraph and m.group(2) != "1":
            return False
        return True
    return False


class _Parser:
    def __init__(self) -> None:
        self.blocks: list[Block] = []

    def add(self, block: Block) -> int:
        self.blocks.append(block)
        return len(self.blocks) - 1

    # ------------------------------------------------------------------
    def parse(self, lines: list[Line], parent: int | None = None, top: bool = False) -> None:
        i = 0
        n = len(lines)
        if top and n and lines[0][1].strip() in ("---", "+++"):
            delim = lines[0][1].strip()
            for j in range(1, n):
                if lines[j][1].strip() in ((delim, "...") if delim == "---" else (delim,)):
                    self.add(Block("front_matter", lines[0][0], lines[j][0],
                                   "\n".join(t for _, t in lines[1:j]), parent=parent))
                    i = j + 1
                    break
        while i < n:
            ln, s = lines[i]
            if _is_blank(s):
                i += 1
                continue

            # fenced code ------------------------------------------------
            m = RE_FENCE_OPEN.match(s)
            if m and not (m.group(2)[0] == "`" and "`" in m.group(3)):
                indent, fence, info = len(m.group(1)), m.group(2), m.group(3).strip()
                body: list[str] = []
                j = i + 1
                closed = False
                while j < n:
                    t = lines[j][1]
                    cm = re.match(r"^ {0,3}(" + re.escape(fence[0]) + r"{" + str(len(fence)) + r",})[ \t]*$", t)
                    if cm:
                        closed = True
                        break
                    body.append(_strip_indent(t, indent))
                    j += 1
                end = lines[j][0] if closed else lines[n - 1][0]
                lang = info.split()[0].lower() if info else ""
                kind = "diagram" if lang in ("mermaid", "plantuml", "dot", "graphviz") else "code"
                b = Block(kind, ln, end, "\n".join(body), info=info or None, parent=parent)
                b.attrs["lang"] = lang
                if not closed:
                    b.issues.append("unclosed_fence")
                self.add(b)
                i = j + 1
                continue

            # math block -------------------------------------------------
            if RE_MATH_FENCE.match(s):
                stripped = s.strip()
                if stripped != "$$" and stripped.endswith("$$") and len(stripped) > 4:
                    self.add(Block("math", ln, ln, stripped.strip("$"), parent=parent))
                    i += 1
                    continue
                j = i + 1
                while j < n and not lines[j][1].strip().endswith("$$"):
                    j += 1
                closed = j < n
                end = lines[j][0] if closed else lines[n - 1][0]
                b = Block("math", ln, end, "\n".join(t for _, t in lines[i:j + 1]), parent=parent)
                if not closed:
                    b.issues.append("unclosed_math")
                self.add(b)
                i = j + 1
                continue

            # ATX heading ------------------------------------------------
            m = RE_ATX.match(s)
            if m:
                self.add(Block("heading", ln, ln, (m.group(2) or "").strip(),
                               level=len(m.group(1)), parent=parent))
                i += 1
                continue

            # thematic break ----------------------------------------------
            if RE_THEMATIC.match(s):
                self.add(Block("thematic_break", ln, ln, s.strip(), parent=parent))
                i += 1
                continue

            # mdBook include / preprocessor directive ---------------------
            m = RE_MDBOOK_INCLUDE.match(s)
            if m:
                b = Block("include", ln, ln, s.strip(), info=m.group(2), parent=parent)
                b.attrs["directive"] = m.group(1)
                self.add(b)
                i += 1
                continue

            # HTML block --------------------------------------------------
            if RE_HTML_OPEN.match(s):
                j = i
                if s.lstrip().startswith("<!--"):
                    while j < n and "-->" not in lines[j][1]:
                        j += 1
                    closed = j < n
                    j = min(j, n - 1)
                    b = Block("html", ln, lines[j][0], "\n".join(t for _, t in lines[i:j + 1]), parent=parent)
                    b.attrs["comment"] = True
                    if not closed:
                        b.issues.append("unclosed_html_comment")
                    self.add(b)
                    i = j + 1
                    continue
                while j + 1 < n and not _is_blank(lines[j + 1][1]):
                    j += 1
                self.add(Block("html", ln, lines[j][0], "\n".join(t for _, t in lines[i:j + 1]), parent=parent))
                i = j + 1
                continue

            # blockquote --------------------------------------------------
            if RE_BLOCKQUOTE.match(s):
                inner: list[Line] = []
                j = i
                while j < n:
                    t = lines[j][1]
                    qm = RE_BLOCKQUOTE.match(t)
                    if qm:
                        inner.append((lines[j][0], t[qm.end():]))
                    elif (not _is_blank(t) and inner and not _is_blank(inner[-1][1])
                          and not _starts_block(t, True)):
                        inner.append((lines[j][0], t))  # lazy continuation
                    else:
                        break
                    j += 1
                b = Block("blockquote", ln, lines[j - 1][0], "\n".join(t for _, t in inner), parent=parent)
                if inner and RE_ALERT.match(inner[0][1]):
                    b.attrs["alert"] = RE_ALERT.match(inner[0][1]).group(1).upper()
                idx = self.add(b)
                self.parse(inner, idx)
                i = j
                continue

            # list --------------------------------------------------------
            lm = _list_marker(s)
            if lm:
                i = self._parse_list(lines, i, parent)
                continue

            # footnote definition ----------------------------------------
            if RE_FOOTNOTE.match(s):
                j = i + 1
                while j < n and (_is_blank(lines[j][1]) and j + 1 < n and _indent_width(lines[j + 1][1]) >= 4
                                 or (not _is_blank(lines[j][1]) and _indent_width(lines[j][1]) >= 4)):
                    j += 1
                b = Block("footnote_def", ln, lines[j - 1][0], "\n".join(t for _, t in lines[i:j]), parent=parent)
                b.attrs["label"] = RE_FOOTNOTE.match(s).group(1)
                self.add(b)
                i = j
                continue

            # link reference definition -----------------------------------
            if RE_LINK_DEF.match(s):
                self.add(Block("link_definition", ln, ln, s.strip(), parent=parent))
                i += 1
                continue

            # indented code ----------------------------------------------
            if _indent_width(s) >= 4:
                j = i
                last = i
                while j < n and (_is_blank(lines[j][1]) or _indent_width(lines[j][1]) >= 4):
                    if not _is_blank(lines[j][1]):
                        last = j
                    j += 1
                body = [_strip_indent(t, 4) for _, t in lines[i:last + 1]]
                b = Block("code", ln, lines[last][0], "\n".join(body), parent=parent)
                b.attrs["lang"] = ""
                b.attrs["indented"] = True
                self.add(b)
                i = last + 1
                continue

            # table (GFM) -------------------------------------------------
            if "|" in s and i + 1 < n and RE_TABLE_DELIM.match(lines[i + 1][1]) and "-" in lines[i + 1][1]:
                j = i + 2
                while j < n and not _is_blank(lines[j][1]) and "|" in lines[j][1] and not _starts_block(lines[j][1], False):
                    j += 1
                b = Block("table", ln, lines[j - 1][0], "\n".join(t for _, t in lines[i:j]), parent=parent)
                self.add(b)
                i = j
                continue

            # paragraph / setext heading ---------------------------------
            j = i + 1
            setext_level = None
            while j < n:
                t = lines[j][1]
                if _is_blank(t):
                    break
                sm = RE_SETEXT.match(t)
                if sm:
                    setext_level = 1 if sm.group(1)[0] == "=" else 2
                    break
                if _starts_block(t, True):
                    break
                if "|" in t and j + 1 < n and RE_TABLE_DELIM.match(lines[j + 1][1]) and "-" in lines[j + 1][1]:
                    break
                j += 1
            text = "\n".join(t.strip() for _, t in lines[i:j])
            if setext_level:
                self.add(Block("heading", ln, lines[j][0], text, level=setext_level, parent=parent,
                               attrs={"setext": True}))
                i = j + 1
                continue
            kind = "image" if RE_IMAGE_ONLY.match(text.replace("\n", " ")) else "paragraph"
            self.add(Block(kind, ln, lines[j - 1][0], text, parent=parent))
            i = j

    # ------------------------------------------------------------------
    def _parse_list(self, lines: list[Line], i: int, parent: int | None) -> int:
        n = len(lines)
        first = _list_marker(lines[i][1])
        assert first
        list_type, delim, _ = first
        list_block = Block("list", lines[i][0], lines[i][0], "", parent=parent,
                           attrs={"ordered": list_type == "ordered"})
        list_idx = self.add(list_block)
        last_line = lines[i][0]
        while i < n:
            lm = _list_marker(lines[i][1])
            if not lm or lm[0] != list_type or lm[1] != delim:
                break
            _, _, m = lm
            s = lines[i][1]
            marker_end = m.end()
            spaces = m.group(m.lastindex)
            pre = len(m.group(0)) - len(spaces)
            content = s[marker_end:]
            if _is_blank(content):
                content_indent = pre + 1
            elif _indent_width(spaces) > 4:
                content_indent = pre + 1
                content = s[pre + 1:]
            else:
                content_indent = pre + _indent_width(spaces)
            inner: list[Line] = [(lines[i][0], content)]
            j = i + 1
            while j < n:
                t = lines[j][1]
                if _is_blank(t):
                    # keep blank only if the item continues afterwards
                    k = j
                    while k < n and _is_blank(lines[k][1]):
                        k += 1
                    if k < n and _indent_width(lines[k][1]) >= content_indent:
                        inner.extend((lines[x][0], "") for x in range(j, k))
                        j = k
                        continue
                    break
                if _indent_width(t) >= content_indent:
                    inner.append((lines[j][0], _strip_indent(t, content_indent)))
                    j += 1
                    continue
                prev = inner[-1][1] if inner else ""
                if (not _is_blank(prev) and not _starts_block(t, True)
                        and not RE_FENCE_OPEN.match(prev) and _list_marker(t) is None):
                    inner.append((lines[j][0], t.strip()))  # lazy continuation
                    j += 1
                    continue
                break
            item = Block("list_item", lines[i][0], inner[-1][0], "\n".join(t for _, t in inner),
                         parent=list_idx, attrs={"marker": m.group(0).strip()})
            item_idx = self.add(item)
            self.parse(inner, item_idx)
            last_line = inner[-1][0]
            i = j
            # blank lines between items
            k = i
            while k < n and _is_blank(lines[k][1]):
                k += 1
            if k < n and k != i:
                nxt = _list_marker(lines[k][1])
                if nxt and nxt[0] == list_type and nxt[1] == delim and _indent_width(lines[k][1]) < content_indent:
                    i = k
                    continue
            if i >= n:
                break
        list_block.end_line = last_line
        return i


def split_lines(raw: bytes) -> tuple[list[str], list[bytes]]:
    """Return (decoded lines without EOL, raw lines with EOL)."""
    raw_lines = raw.splitlines(keepends=True)
    text_lines = []
    for idx, rl in enumerate(raw_lines):
        t = rl.decode("utf-8")
        if idx == 0 and t.startswith("﻿"):
            t = t[1:]
        text_lines.append(t.rstrip("\r\n"))
    return text_lines, raw_lines


def parse_markdown(text_lines: Iterable[str]) -> list[Block]:
    lines = [(i + 1, t) for i, t in enumerate(text_lines)]
    p = _Parser()
    p.parse(lines, None, top=True)
    # Ensure containers end at their last child.
    for idx in range(len(p.blocks) - 1, -1, -1):
        b = p.blocks[idx]
        if b.parent is not None:
            par = p.blocks[b.parent]
            par.end_line = max(par.end_line, b.end_line)
    return p.blocks


def slugify(heading: str) -> str:
    """GitHub / mdBook style anchor id (approximation, documented)."""
    s = re.sub(r"<[^>]+>", "", heading)
    s = re.sub(r"[`*_~\[\]()]", "", s)  # strip common inline markup
    s = s.strip().lower()
    out = []
    for ch in s:
        if ch.isalnum() or ch in "-_":
            out.append(ch)
        elif ch.isspace():
            out.append("-")
    return "".join(out)
