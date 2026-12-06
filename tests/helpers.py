"""Shared test helpers (stdlib unittest)."""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SKILL = REPO / "skills" / "technical-document-review"
SCRIPTS = SKILL / "scripts"
TOOLS = REPO / "tools"
FIXTURES = REPO / "tests" / "fixtures"
for p in (SCRIPTS, TOOLS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import docreview  # noqa: E402


def run_cli(*args: str) -> tuple[int, str, str]:
    """Run docreview in-process; returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = docreview.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


def run_installer(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    import os
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run([sys.executable, str(TOOLS / "install_skill.py"), *map(str, args)],
                          capture_output=True, text=True, env=e)


class TempDir:
    def __enter__(self) -> Path:
        self._d = tempfile.mkdtemp(prefix="docreview-test-")
        return Path(self._d)

    def __exit__(self, *exc):
        shutil.rmtree(self._d, ignore_errors=True)


def write(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


def review_all(run: Path, reviewer: str = "test-agent", skip: set[str] | None = None,
               axes_value: str = "pass") -> list[dict]:
    """Write 'reviewed' records for every applicable in-scope unit (test helper only)."""
    inv = jsonl(run / "inventory.jsonl")
    manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    rows = []
    for b in inv:
        if b["applicability"] != "applicable" or not b.get("in_scope"):
            continue
        if skip and b["block_id"] in skip:
            continue
        rows.append({"block_id": b["block_id"], "content_hash": b["content_hash"], "context_hash": b["context_hash"],
                     "status": "reviewed", "axes": {a: axes_value for a in b["applicable_axes"]},
                     "finding_ids": [], "claim_ids": [], "reviewer": reviewer,
                     "policy_version": manifest["policy_version"], "notes": "test"})
    write_jsonl(run / "reviews" / "all.jsonl", rows)
    return rows
