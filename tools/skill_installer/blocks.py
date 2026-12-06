"""Managed blocks inside instruction files (CLAUDE.md, AGENTS.md, ...).

A block is delimited by whole-line markers::

    <!-- BEGIN managed:<id> -->
    ...
    <!-- END managed:<id> -->

Markers inside fenced code blocks are examples and are ignored.  Duplicate,
nested, reversed or one-sided markers make the file ambiguous; callers must
then stop instead of guessing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .textfile import TextFile, sha256

FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
ANY_MARKER = re.compile(r"^\s*<!--\s*(BEGIN|END)\s+managed:([A-Za-z0-9._-]+)\s*-->\s*$")


class BlockError(Exception):
    pass


def begin_marker(block_id: str) -> str:
    return f"<!-- BEGIN managed:{block_id} -->"


def end_marker(block_id: str) -> str:
    return f"<!-- END managed:{block_id} -->"


@dataclass
class Located:
    start: int  # char offset of the BEGIN line
    end: int  # char offset just after the END line's EOL (or end of text)
    text: str  # exact block text including both markers and the END line EOL

    @property
    def hash(self) -> str:
        return sha256(self.text.encode("utf-8"))


def _lines_with_offsets(text: str):
    pos = 0
    for line in text.splitlines(keepends=True):
        yield pos, line
        pos += len(line)


def find_block(text: str, block_id: str) -> Located | None:
    in_fence: str | None = None
    begins, ends = [], []
    stack: list[tuple[str, int]] = []  # (id, offset) of open blocks, any id
    for off, line in _lines_with_offsets(text):
        content = line.rstrip("\r\n")
        fm = FENCE.match(content)
        if fm:
            mark = fm.group(1)
            if in_fence is None:
                in_fence = mark
            elif mark[0] == in_fence[0] and len(mark) >= len(in_fence) and not content.strip()[len(mark):].strip():
                in_fence = None
            continue
        if in_fence:
            continue
        m = ANY_MARKER.match(content)
        if not m:
            continue
        kind, mid = m.group(1), m.group(2)
        if kind == "BEGIN":
            if stack:
                raise BlockError(f"nested managed marker {mid!r} inside {stack[-1][0]!r}")
            stack.append((mid, off))
            if mid == block_id:
                begins.append(off)
        else:
            if not stack or stack[-1][0] != mid:
                raise BlockError(f"END marker for {mid!r} without matching BEGIN")
            stack.pop()
            if mid == block_id:
                ends.append(off + len(line))
    if stack:
        raise BlockError(f"BEGIN marker for {stack[-1][0]!r} without END")
    if in_fence:
        # An unterminated fence makes marker detection unreliable.
        if begin_marker(block_id) in text:
            raise BlockError("unterminated code fence; cannot locate managed block safely")
    if len(begins) > 1 or len(ends) > 1:
        raise BlockError(f"managed block {block_id!r} occurs more than once")
    if not begins:
        return None
    return Located(begins[0], ends[0], text[begins[0]:ends[0]])


def render_block(block_id: str, body: str, eol: str) -> str:
    body = body.replace("\r\n", "\n").strip("\n")
    lines = [begin_marker(block_id), "", *body.split("\n"), "", end_marker(block_id)]
    return eol.join(lines) + eol


@dataclass
class Insertion:
    new_text: str
    prefix: str  # separator inserted before the block (recorded for exact removal)
    block_hash: str


def insert_block(tf: TextFile, block_id: str, body: str) -> Insertion:
    if find_block(tf.text, block_id) is not None:
        raise BlockError("block already present")
    block = render_block(block_id, body, tf.eol)
    t = tf.text
    if t == "":
        prefix = ""
    elif t.endswith("\n"):
        prefix = tf.eol  # one blank line between existing content and the block
    else:
        prefix = tf.eol + tf.eol  # terminate the last line, then one blank line
    return Insertion(t + prefix + block, prefix, sha256(block.encode("utf-8")))


def replace_block(tf: TextFile, block_id: str, body: str) -> tuple[str, str]:
    loc = find_block(tf.text, block_id)
    if loc is None:
        raise BlockError("block not present")
    block = render_block(block_id, body, tf.eol)
    if not loc.text.endswith(("\n",)):
        block = block[: -len(tf.eol)]  # block was at EOF without newline; keep that
    return tf.text[: loc.start] + block + tf.text[loc.end:], sha256(block.encode("utf-8"))


def remove_block(tf: TextFile, block_id: str, prefix: str) -> str:
    loc = find_block(tf.text, block_id)
    if loc is None:
        raise BlockError("block not present")
    before, after = tf.text[: loc.start], tf.text[loc.end:]
    if prefix and before.endswith(prefix):
        if after == "":
            before = before[: -len(prefix)]  # block was last: restore the original tail exactly
        elif after.startswith(tf.eol):
            before = before[: -len(tf.eol)]  # avoid leaving a double blank line between user text
    return before + after
