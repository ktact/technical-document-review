"""Snapshot + block inventory (the review ledger's denominator)."""
from __future__ import annotations

import hashlib
import subprocess
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from .config import config_hash, resolve_relative
from .parser import parse_markdown, split_lines
from .rules import BUILTIN_GLOSSARY, RULES_FILE, load_catalog
from .util import (ASSETS_DIR, REFERENCES_DIR, RUN_MARKER, TOOL_VERSION, DocReviewError, block_id, discover_files,
                   sha256_bytes, sha256_text, write_json, write_jsonl)

AXES_BY_KIND = {
    "heading": ["TXT", "TERM", "STRUCT"],
    "paragraph": ["TXT", "TERM", "SENT", "PARA", "TECH", "EVID"],
    "table": ["TXT", "TERM", "FIG", "TECH"],
    "footnote_def": ["TXT", "TERM", "EVID"],
    "code": ["TECH"],
    "diagram": ["FIG", "TERM", "TECH"],
    "image": ["FIG"],
    "math": ["TECH"],
    "html": ["STRUCT"],
    "include": ["STRUCT", "TECH"],
    "unsupported": ["TXT", "STRUCT"],
    "document": ["STRUCT", "COMPLETE"],
    "corpus": ["TERM", "STRUCT", "COMPLETE"],
}
NOT_APPLICABLE_KINDS = {
    "front_matter": "メタデータ（文書本文ではない）",
    "thematic_break": "区切り線（内容を持たない）",
    "link_definition": "リンク参照定義（リンク検査で機械的に確認）",
}
QUOTE_AXES = ["TECH", "EVID"]  # quoted source text: check use and attribution, never reword

RUN_SUBDIRS = ("batches", "reviews", "findings", "claims", "evidence", "revision_checks")


def policy_hash() -> str:
    h = hashlib.sha256()
    files = [RULES_FILE, BUILTIN_GLOSSARY, ASSETS_DIR / "profiles.toml"]
    files += sorted(REFERENCES_DIR.glob("*.md"))
    for f in files:
        h.update(f.name.encode() + b"\0" + f.read_bytes() + b"\0")
    return "sha256:" + h.hexdigest()


def glossary_hash(cfg: dict, root: Path) -> str:
    parts = []
    if cfg["style"].get("use_builtin_glossary", True):
        parts.append(BUILTIN_GLOSSARY.read_bytes())
    if cfg["style"].get("term_policy"):
        p = resolve_relative(cfg, cfg["style"]["term_policy"], root)
        if p.exists():
            parts.append(p.read_bytes())
    return sha256_bytes(b"\0".join(parts))


def git_state(root: Path) -> dict:
    def run(*args):
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=30)
    try:
        r = run("rev-parse", "HEAD")
        if r.returncode != 0:
            return {"available": False}
        dirty = run("status", "--porcelain").stdout.strip() != ""
        return {"available": True, "commit": r.stdout.strip(), "dirty": dirty}
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return {"available": False}


def changed_lines(root: Path, base: str, files: list[str]) -> dict[str, set[int] | None]:
    """Map path -> set of changed line numbers (None = whole file new/untracked)."""
    import re
    try:
        r = subprocess.run(["git", "-C", str(root), "diff", "--unified=0", base, "--", *files],
                           capture_output=True, text=True, timeout=60)
        u = subprocess.run(["git", "-C", str(root), "ls-files", "--others", "--exclude-standard", "--", *files],
                           capture_output=True, text=True, timeout=60)
    except FileNotFoundError:
        raise DocReviewError("scope=changed requires git")
    if r.returncode != 0:
        raise DocReviewError(f"git diff failed: {r.stderr.strip()}")
    out: dict[str, set[int] | None] = {}
    cur = None
    for line in r.stdout.splitlines():
        if line.startswith("+++ "):
            p = line[4:]
            cur = p[2:] if p.startswith("b/") else None
            if cur:
                out.setdefault(cur, set())
        m = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", line)
        if m and cur:
            start, count = int(m.group(1)), int(m.group(2) or 1)
            s = out[cur]
            assert s is not None
            if count == 0:
                s.add(max(start, 1))  # pure deletion: mark the following line
            else:
                s.update(range(start, start + count))
    for p in u.stdout.splitlines():
        out[p] = None
    return out


def build_inventory(root: Path, cfg: dict, origin: dict, out: Path, scope: str = "full",
                    paths: list[str] | None = None, base: str = "HEAD") -> dict:
    root = root.resolve()
    if not root.is_dir():
        raise DocReviewError(f"root is not a directory: {root}")
    files, excluded = discover_files(root, cfg["include"], cfg["exclude"])
    if paths:
        norm = {PurePosixPath(p).as_posix().lstrip("./") for p in paths}
        unknown = norm - set(files)
        if unknown:
            raise DocReviewError(f"--paths not in include set: {', '.join(sorted(unknown))}")
    catalog = load_catalog()
    rows: list[dict] = []
    file_entries: list[dict] = []
    for rel in files:
        raw = (root / rel).read_bytes()
        try:
            text_lines, raw_lines = split_lines(raw)
            blocks = parse_markdown(text_lines)
            unreadable = None
        except UnicodeDecodeError as e:
            raw_lines = raw.splitlines(keepends=True)
            text_lines = [""] * len(raw_lines)
            blocks = []
            unreadable = f"not valid UTF-8: {e.reason} at byte {e.start}"
        file_rows = _blocks_to_rows(rel, blocks, raw_lines, text_lines, root)
        if unreadable:
            file_rows = [{
                "block_id": block_id(rel, 1, max(len(raw_lines), 1), "unsupported"), "path": rel,
                "start_line": 1, "end_line": max(len(raw_lines), 1), "kind": "unsupported", "leaf": True,
                "heading_path": [], "content_hash": sha256_bytes(raw), "text": "", "issues": [unreadable],
                "applicable_axes": AXES_BY_KIND["unsupported"], "applicability": "applicable",
            }]
        doc = {
            "block_id": block_id(rel, 1, max(len(raw_lines), 1), "document"), "path": rel,
            "start_line": 1, "end_line": max(len(raw_lines), 1), "kind": "document", "leaf": False,
            "heading_path": [], "content_hash": sha256_bytes(raw), "text": "",
            "applicable_axes": AXES_BY_KIND["document"],
            "applicability": "applicable" if cfg["review"]["document_level"] else "not_applicable",
        }
        if not cfg["review"]["document_level"]:
            doc["na_reason"] = "review.document_level = false"
        rows.append(doc)
        rows.extend(file_rows)
        file_entries.append({"path": rel, "sha256": sha256_bytes(raw), "bytes": len(raw),
                             "lines": len(raw_lines), "blocks": sum(1 for r in file_rows if r["leaf"]),
                             **({"unreadable": unreadable} if unreadable else {})})
    corpus_hash = sha256_text("\n".join(f"{f['path']}\0{f['sha256']}" for f in file_entries))
    rows.append({
        "block_id": block_id("(corpus)", 0, 0, "corpus"), "path": "(corpus)", "start_line": 0, "end_line": 0,
        "kind": "corpus", "leaf": False, "heading_path": [], "content_hash": corpus_hash, "text": "",
        "applicable_axes": AXES_BY_KIND["corpus"],
        "applicability": "applicable" if cfg["review"]["document_level"] else "not_applicable",
        **({} if cfg["review"]["document_level"] else {"na_reason": "review.document_level = false"}),
    })
    _assign_context_hashes(rows, cfg, root)
    _assign_scope(rows, root, scope, paths, base, files)

    snapshot_basis = "\n".join([corpus_hash, config_hash(cfg), policy_hash(), glossary_hash(cfg, root), scope,
                                ",".join(sorted(paths or []))])
    manifest = {
        "schema_version": 1,
        "tool_version": TOOL_VERSION,
        "policy_version": catalog.version,
        "policy_hash": policy_hash(),
        "config_hash": config_hash(cfg),
        "glossary_hash": glossary_hash(cfg, root),
        "snapshot_id": "S-" + sha256_text(snapshot_basis).split(":")[1][:16],
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "root": str(root),
        "scope": {"mode": scope, "paths": sorted(paths or []), "base": base if scope == "changed" else None},
        "git": git_state(root),
        "files": file_entries,
        "excluded": excluded,
        "counts": _counts(rows),
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / RUN_MARKER).write_text("docreview run directory; excluded from document discovery\n", encoding="utf-8")
    for d in RUN_SUBDIRS:
        (out / d).mkdir(exist_ok=True)
    write_jsonl(out / "inventory.jsonl", rows)
    write_json(out / "config.effective.json",
               {"config": {k: v for k, v in cfg.items() if not k.startswith("_")}, "origin": origin,
                "config_dir": cfg.get("_config_dir")})
    write_json(out / "manifest.json", manifest)
    return manifest


def _blocks_to_rows(rel: str, blocks, raw_lines: list[bytes], text_lines: list[str], root: Path) -> list[dict]:
    rows: list[dict] = []
    ids: list[str] = []
    heading_stack: list[tuple[int, str]] = []
    for idx, b in enumerate(blocks):
        bid = block_id(rel, b.start_line, b.end_line, b.kind)
        ids.append(bid)
        if b.kind == "heading" and b.parent is None:
            while heading_stack and heading_stack[-1][0] >= (b.level or 1):
                heading_stack.pop()
            heading_stack.append((b.level or 1, b.text))
            hpath = [h for _, h in heading_stack]
        else:
            hpath = [h for _, h in heading_stack]
        raw = b"".join(raw_lines[b.start_line - 1:b.end_line])
        in_quote, alert = False, None
        p = b.parent
        while p is not None:
            if blocks[p].kind == "blockquote":
                in_quote = True
                alert = blocks[p].attrs.get("alert") or alert
            p = blocks[p].parent
        row = {
            "block_id": bid, "path": rel, "start_line": b.start_line, "end_line": b.end_line,
            "kind": b.kind, "leaf": b.is_leaf, "heading_path": hpath,
            "content_hash": sha256_bytes(raw), "text": b.text,
            "parent_id": ids[b.parent] if b.parent is not None else None,
        }
        if b.level:
            row["level"] = b.level
        if b.issues:
            row["issues"] = list(b.issues)
        if b.attrs.get("lang"):
            row["lang"] = b.attrs["lang"]
        if in_quote:
            row["in_quote"] = not bool(alert)
            if alert:
                row["alert"] = alert
        if b.kind == "include":
            arg = (b.info or "").split()[0] if b.info else ""
            target_file = arg.split(":")[0]
            resolved = (PurePosixPath(rel).parent / target_file)
            parts: list[str] = []
            ok = True
            for part in resolved.parts:
                if part == "..":
                    if not parts:
                        ok = False
                        break
                    parts.pop()
                elif part != ".":
                    parts.append(part)
            row["include"] = {"directive": b.attrs.get("directive"), "argument": arg,
                              "resolved": "/".join(parts) if ok else None}
        if not b.is_leaf:
            row["applicable_axes"] = []
            row["applicability"] = "container"
        elif b.kind in NOT_APPLICABLE_KINDS:
            row["applicable_axes"] = []
            row["applicability"] = "not_applicable"
            row["na_reason"] = NOT_APPLICABLE_KINDS[b.kind]
        elif b.kind == "html" and b.attrs.get("comment"):
            row["applicable_axes"] = []
            row["applicability"] = "not_applicable"
            row["na_reason"] = "HTMLコメント（出力されない）。内容は著者メモとして別途扱う"
        else:
            axes = list(AXES_BY_KIND.get(b.kind, ["TXT", "STRUCT"]))
            if row.get("in_quote"):
                axes = list(QUOTE_AXES)
            row["applicable_axes"] = axes
            row["applicability"] = "applicable"
        rows.append(row)
    for i, r in enumerate(rows):
        r["seq"] = i
    return rows


def _assign_context_hashes(rows: list[dict], cfg: dict, root: Path) -> None:
    """Context = heading path + neighbouring leaf hashes + glossary.

    A review becomes stale if the block itself, its section title, the
    neighbouring blocks or the glossary change.
    """
    g = glossary_hash(cfg, root)
    by_file: dict[str, list[dict]] = {}
    for r in rows:
        if r["kind"] not in ("document", "corpus") and r["leaf"]:
            by_file.setdefault(r["path"], []).append(r)
    for path, leaves in by_file.items():
        for i, r in enumerate(leaves):
            prev_h = leaves[i - 1]["content_hash"] if i > 0 else ""
            next_h = leaves[i + 1]["content_hash"] if i + 1 < len(leaves) else ""
            r["context_hash"] = sha256_text("\0".join(["/".join(r["heading_path"]), prev_h, next_h, g]))
    for r in rows:
        if "context_hash" not in r:
            r["context_hash"] = sha256_text("\0".join([r["kind"], r["content_hash"], g, cfg["profile"]]))


def _assign_scope(rows: list[dict], root: Path, scope: str, paths: list[str] | None, base: str,
                  files: list[str]) -> None:
    if scope not in ("full", "changed", "paths"):
        raise DocReviewError(f"unknown scope {scope}")
    if scope == "full":
        for r in rows:
            r["in_scope"] = True
        return
    if scope == "paths":
        if not paths:
            raise DocReviewError("scope=paths requires --paths")
        sel = {PurePosixPath(p).as_posix().lstrip("./") for p in paths}
        for r in rows:
            r["in_scope"] = r["path"] in sel or r["kind"] == "corpus"
        return
    changed = changed_lines(root, base, files)
    ctx_n = 2
    for r in rows:
        r["in_scope"] = False
    by_file: dict[str, list[dict]] = {}
    for r in rows:
        if r["leaf"] and r["kind"] not in ("document", "corpus"):
            by_file.setdefault(r["path"], []).append(r)
    for path, lines in changed.items():
        leaves = by_file.get(path, [])
        for i, r in enumerate(leaves):
            if lines is None or any(r["start_line"] <= ln <= r["end_line"] for ln in lines):
                for j in range(max(0, i - ctx_n), min(len(leaves), i + ctx_n + 1)):
                    leaves[j]["in_scope"] = True
        for r in rows:
            if r["path"] == path and r["kind"] == "document":
                r["in_scope"] = True
    for r in rows:
        if r["kind"] == "corpus":
            r["in_scope"] = bool(changed)


def _counts(rows: list[dict]) -> dict:
    leaves = [r for r in rows if r["leaf"]]
    return {
        "leaf_blocks": len(leaves),
        "applicable": sum(1 for r in leaves if r["applicability"] == "applicable"),
        "not_applicable": sum(1 for r in leaves if r["applicability"] == "not_applicable"),
        "in_scope_applicable": sum(1 for r in leaves if r["applicability"] == "applicable" and r.get("in_scope")),
        "document_units": sum(1 for r in rows if r["kind"] in ("document", "corpus")),
    }


def load_run(run: Path) -> tuple[dict, list[dict]]:
    from .util import read_json, read_jsonl
    if not (run / "manifest.json").exists():
        raise DocReviewError(f"not a run directory (manifest.json missing): {run}")
    return read_json(run / "manifest.json"), read_jsonl(run / "inventory.jsonl")


def current_file_state(manifest: dict, root: Path | None = None) -> list[dict]:
    """Compare the snapshot with files on disk.  Returns mismatches."""
    root = Path(root or manifest["root"])
    problems = []
    for f in manifest["files"]:
        p = root / f["path"]
        if not p.exists():
            problems.append({"path": f["path"], "problem": "missing"})
        elif sha256_bytes(p.read_bytes()) != f["sha256"]:
            problems.append({"path": f["path"], "problem": "changed"})
    return problems
