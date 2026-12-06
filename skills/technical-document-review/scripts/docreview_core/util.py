"""Small shared helpers: hashing, JSON/JSONL I/O, path safety and globbing."""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Iterator

SKILL_DIR = Path(__file__).resolve().parent.parent.parent  # .../technical-document-review
ASSETS_DIR = SKILL_DIR / "assets"
REFERENCES_DIR = SKILL_DIR / "references"



def _skill_version() -> str:
    """Single source of the version: SKILL.md frontmatter metadata.version."""
    try:
        text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        m = re.search(r"^\s+version:\s*['\"]?([^'\"\n]+)['\"]?\s*$", text.split("\n---", 1)[0], re.M)
        return m.group(1).strip() if m else "unknown"
    except OSError:
        return "unknown"


TOOL_VERSION = _skill_version()
RUN_MARKER = ".docreview-run"


class DocReviewError(Exception):
    """Argument, configuration, schema or environment error (exit code 2)."""


class Undecidable(Exception):
    """Inputs changed / review incomplete such that a verdict is impossible (exit 3)."""


def sha256_bytes(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def block_id(path: str, start: int, end: int, kind: str) -> str:
    """Deterministic identifier of a block inside one snapshot."""
    h = hashlib.sha256(f"{path}\0{start}\0{end}\0{kind}".encode("utf-8")).hexdigest()
    return "b-" + h[:16]


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False, default=str) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise DocReviewError(f"file not found: {path}")
    except json.JSONDecodeError as e:
        raise DocReviewError(f"invalid JSON in {path}: {e}")


def write_jsonl(path: Path, rows: Iterable[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=False, default=str) + "\n")
    os.replace(tmp, path)


def iter_jsonl(path: Path) -> Iterator[tuple[int, dict | None, str | None]]:
    """Yield (line_no, obj, error).  Blank lines are skipped."""
    with path.open(encoding="utf-8") as f:
        for no, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as e:
                yield no, None, f"invalid JSON: {e}"
                continue
            if not isinstance(obj, dict):
                yield no, None, "record must be a JSON object"
                continue
            yield no, obj, None


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    for no, obj, err in iter_jsonl(path):
        if err:
            raise DocReviewError(f"{path}:{no}: {err}")
        rows.append(obj)
    return rows


def glob_to_regex(pattern: str) -> re.Pattern:
    """Translate a gitignore-like glob (supports ``**``) to a regex on POSIX paths."""
    i, out = 0, []
    while i < len(pattern):
        c = pattern[i]
        if c == "*":
            if pattern[i:i + 3] == "**/":
                out.append("(?:.*/)?")
                i += 3
                continue
            if pattern[i:i + 2] == "**":
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            j = pattern.find("]", i)
            if j == -1:
                out.append(re.escape(c))
            else:
                out.append("[" + pattern[i + 1:j].replace("\\", "\\\\") + "]")
                i = j
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile("^" + "".join(out) + "$")


def match_any(rel: str, patterns: Iterable[str]) -> str | None:
    for p in patterns:
        if glob_to_regex(p).match(rel):
            return p
    return None


def is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def rel_posix(path: Path, root: Path) -> str:
    return PurePosixPath(path.resolve().relative_to(root.resolve())).as_posix()


def discover_files(root: Path, include: list[str], exclude: list[str]) -> tuple[list[str], list[dict]]:
    """Return (included relative paths, excluded entries with reasons).

    Symlinked directories are not followed and symlinked files that resolve
    outside ``root`` are skipped, so a review never reads files the project
    did not declare.
    """
    root = root.resolve()
    included: list[str] = []
    excluded: list[dict] = []
    regs = [glob_to_regex(p) for p in include]
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        d = Path(dirpath)
        rel_dir = PurePosixPath(d.relative_to(root)).as_posix()
        # never descend into VCS / tool output directories
        dirnames[:] = sorted(x for x in dirnames if x not in (".git", ".docreview", "node_modules", "__pycache__")
                             and not (d / x / RUN_MARKER).exists())  # never review our own run output
        # Installed skills (a directory with SKILL.md: this skill, its companions, their copies under
        # .claude/skills/) are not the project's documents. They are read only when an include
        # pattern names that directory explicitly.
        kept = []
        for x in dirnames:
            sub = x if rel_dir == "." else f"{rel_dir}/{x}"
            if (d / x / "SKILL.md").is_file() and not any(p.startswith(sub + "/") for p in include):
                excluded.append({"path": sub + "/", "reason": "installed skill (contains SKILL.md); name it in include to review it"})
                continue
            kept.append(x)
        dirnames[:] = kept
        for fn in sorted(filenames):
            rel = fn if rel_dir == "." else f"{rel_dir}/{fn}"
            if not any(r.match(rel) for r in regs):
                continue
            p = d / fn
            if p.is_symlink() and not is_within(p, root):
                excluded.append({"path": rel, "reason": "symlink resolves outside root"})
                continue
            pat = match_any(rel, exclude)
            if pat:
                excluded.append({"path": rel, "reason": f"exclude pattern: {pat}"})
                continue
            included.append(rel)
    return sorted(included), excluded


def short(h: str, n: int = 12) -> str:
    return h.split(":", 1)[-1][:n]
