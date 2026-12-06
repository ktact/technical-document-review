"""Adapters for companion tools: skills installed next to this skill, and the project's textlint.

yomiyasu (https://github.com/nanaism/yomiyasu, MIT) ships a deterministic
Japanese style linter (scripts/yomiyasu_lint.py).  When it is installed as a
sibling skill, ``docreview lint`` runs it on every target file and imports its
findings as TXT-006 *candidates*.  The output of the companion is data: it is
never treated as a confirmed defect and never overrides the glossary,
identifiers or quoted text (see references/companions.md).

textlint is used only when the target project already has it
(node_modules/.bin/textlint and a .textlintrc); its messages become TXT-007
candidates. Nothing is installed or downloaded.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ENTRY_ROOTS = (".claude/skills", ".github/skills", ".agents/skills", "skills")
SCRIPT = Path("yomiyasu") / "scripts" / "yomiyasu_lint.py"
# docreview profile -> yomiyasu --doc-type (rules that are normal for that document type are skipped)
DOC_TYPE_BY_PROFILE = {
    "book": "article", "tutorial": "article", "research": "paper", "adr": "article",
    "design": "formal", "specification": "formal", "api-reference": "formal",
    "runbook": "manual", "test-spec": "manual", "readme": "manual",
}
SEVERITY = {"error": "P3", "warn": "P3", "info": "P4"}
_QUOTED = re.compile(r"「([^」]{1,40})」")


def find_yomiyasu(root: Path, skill_dirs: list[Path]) -> Path | None:
    candidates = [d.parent / SCRIPT for d in skill_dirs]
    candidates += [root / e / SCRIPT for e in ENTRY_ROOTS]
    for c in candidates:
        if c.is_file():
            return c
    return None


def _protected_words(ctx) -> set[str]:
    words: set[str] = set(ctx.cfg.get("companions", {}).get("yomiyasu_allow", []))
    for t in ctx.terms:
        words.update(w for w in [t.preferred, t.source, *t.protected] if w)
    return words


def _leaves(ctx) -> dict[str, list[dict]]:
    leaves: dict[str, list[dict]] = {}
    for b in ctx.inventory:
        if b["kind"] not in ("document", "corpus") and b.get("leaf", True):
            leaves.setdefault(b["path"], []).append(b)
    return leaves


def _import(ctx, path, blocks, items, tool, rule_id, status, make_result, block_source, mask_prose,
            protected_block, words) -> list[dict]:
    """items: dicts with line, rule, severity (P3/P4), message, word. Returns lint results."""
    out = []
    for it in items:
        line = it.get("line")
        if not isinstance(line, int):
            continue
        block = next((b for b in blocks if b["start_line"] <= line <= b["end_line"]), None)
        if block is None or protected_block(block) or block["kind"] in ("code", "diagram", "math", "html"):
            status["suppressed"] += 1
            continue
        src = block_source(ctx, block)
        masked = mask_prose(src)
        word = it.get("word") or ""
        if word and (word in words or (word in src and word not in masked)):
            status["suppressed"] += 1  # glossary term, identifier or text inside code/URL
            continue
        rel_line = line - block["start_line"]
        offset = sum(len(x) + 1 for x in src.split("\n")[:rel_line])
        if it.get("column"):
            offset += max(0, it["column"] - 1)
        elif word:
            pos = masked.find(word, offset)
            offset = pos if pos >= 0 else offset
        out.append(make_result(f"{rule_id}/{tool}:{it['rule']}", rule_id, "candidate", it["severity"], block, src,
                               min(offset, max(0, len(src) - 1)), word or it["rule"], f"[{tool}] {it['message']}".strip(),
                               {"companion": tool, "companion_rule": it["rule"]}))
        status["imported"] += 1
    return out


def run_yomiyasu(ctx, skill_dirs: list[Path], make_result, block_source, mask_prose, protected_block) -> tuple[list[dict], dict]:
    conf = ctx.cfg.get("companions", {})
    mode = conf.get("yomiyasu", "auto")
    status: dict = {"mode": mode}
    if mode == "off":
        status["status"] = "disabled"
        return [], status
    script = find_yomiyasu(ctx.root, skill_dirs)
    if script is None:
        status["status"] = "not_found"
        if mode == "on":
            status["error"] = "companions.yomiyasu = \"on\" but yomiyasu is not installed next to this skill"
        return [], status
    doc_type = conf.get("yomiyasu_doc_type") or DOC_TYPE_BY_PROFILE.get(ctx.cfg.get("profile", ""), "")
    status.update({"status": "ran", "script": str(script), "doc_type": doc_type or None,
                   "files": 0, "imported": 0, "suppressed": 0, "errors": []})
    words = _protected_words(ctx)
    out: list[dict] = []
    for path, blocks in sorted(_leaves(ctx).items()):
        cmd = [sys.executable, "-I", str(script), "--json"] + (["--doc-type", doc_type] if doc_type else []) + ["-"]
        try:
            proc = subprocess.run(cmd, input=(ctx.root / path).read_bytes(), capture_output=True, cwd=ctx.root, timeout=120)
            if proc.returncode not in (0, 1):
                raise RuntimeError(proc.stderr.decode("utf-8", "replace").strip()[:300])
            report = json.loads(proc.stdout.decode("utf-8"))
            status["version"] = report.get("tool_version")
        except Exception as e:  # noqa: BLE001 - companion failures are reported, never fatal
            status["errors"].append(f"{path}: {e}")
            continue
        status["files"] += 1
        items = []
        for f in report.get("findings", []):
            quoted = [w.strip() for w in _QUOTED.findall(f.get("message", ""))]
            items.append({"line": f.get("line"), "rule": f.get("rule", "unknown"),
                          "severity": SEVERITY.get(f.get("severity"), "P4"), "message": f.get("message", ""),
                          "word": quoted[0] if quoted else (f.get("snippet") or "")[:20]})
        out += _import(ctx, path, blocks, items, "yomiyasu", "TXT-006", status, make_result, block_source,
                       mask_prose, protected_block, words)
    return out, status


TEXTLINT_CONFIGS = (".textlintrc", ".textlintrc.json", ".textlintrc.yml", ".textlintrc.yaml", ".textlintrc.js",
                    ".textlintrc.cjs")


def find_textlint(root: Path) -> Path | None:
    for name in ("textlint", "textlint.cmd"):
        p = root / "node_modules" / ".bin" / name
        if p.is_file():
            return p
    return None


def run_textlint(ctx, make_result, block_source, mask_prose, protected_block) -> tuple[list[dict], dict]:
    """Run the project's own textlint (node_modules/.bin/textlint and its .textlintrc). Never installs anything."""
    conf = ctx.cfg.get("companions", {})
    mode = conf.get("textlint", "auto")
    status: dict = {"mode": mode}
    if mode == "off":
        status["status"] = "disabled"
        return [], status
    exe = find_textlint(ctx.root)
    has_config = any((ctx.root / c).is_file() for c in TEXTLINT_CONFIGS)
    if exe is None or not has_config:
        status["status"] = "not_found" if exe is None else "no_config"
        if mode == "on":
            status["error"] = ("companions.textlint = \"on\" but " +
                               ("node_modules/.bin/textlint is missing" if exe is None else "no .textlintrc was found"))
        return [], status
    leaves = _leaves(ctx)
    status.update({"status": "ran", "files": 0, "imported": 0, "suppressed": 0, "errors": []})
    try:
        proc = subprocess.run([str(exe), "--format", "json", *sorted(leaves)], capture_output=True, cwd=ctx.root,
                              timeout=300)
        report = json.loads(proc.stdout.decode("utf-8") or "[]")
    except Exception as e:  # noqa: BLE001
        status["errors"].append(str(e))
        return [], status
    words = _protected_words(ctx)
    out: list[dict] = []
    for entry in report:
        try:
            path = Path(entry["filePath"]).resolve().relative_to(ctx.root.resolve()).as_posix()
        except (KeyError, ValueError):
            continue
        if path not in leaves:
            continue
        status["files"] += 1
        items = [{"line": m.get("line"), "column": m.get("column"), "rule": m.get("ruleId") or "unknown",
                  "severity": "P3" if m.get("severity") == 2 else "P4", "message": m.get("message", ""),
                  "word": (_QUOTED.findall(m.get("message", "")) or [""])[0]}
                 for m in entry.get("messages", [])]
        out += _import(ctx, path, leaves[path], items, "textlint", "TXT-007", status, make_result, block_source,
                       mask_prose, protected_block, words)
    return out, status
