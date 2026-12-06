#!/usr/bin/env python3
"""Verify the distribution repository: canonical skill + generated entry points.

Checks
  * SKILL.md frontmatter against the Agent Skills specification (name rules,
    name == directory, description <= 1024 chars, compatibility <= 500 chars)
    and portability (no Claude-only fields such as `context`, no `!` dynamic
    command expansion, no `$ARGUMENTS`).
  * every relative `references/...`, `assets/...`, `scripts/...` path named in
    SKILL.md exists; references are one level deep.
  * SKILL.md is shorter than 500 lines.
  * every entry point (.claude/skills/<id>, .github/skills/<id>) is either a
    relative symlink to skills/<id> or a copy identical to it.
  * install.toml loads and matches SKILL.md (name, version single source).
Exit 0 = OK, 1 = problems found, 2 = usage error.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from skill_installer.metadata import EXCLUDED_NAMES, MetadataError, load_metadata  # noqa: E402

CLAUDE_ONLY_FIELDS = ("context", "agent", "disable-model-invocation", "user-invocable", "hooks", "arguments",
                      "argument-hint", "model", "effort", "allowed-tools")
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def tree_hashes(root: Path) -> dict[str, str]:
    out = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if any(part in EXCLUDED_NAMES for part in rel.parts) or p.suffix in (".pyc", ".pyo"):
            continue
        if p.is_file():
            out[rel.as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def check_skill(skill: Path) -> list[str]:
    problems = []
    md = skill / "SKILL.md"
    text = md.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return [f"{md}: frontmatter must start at line 1"]
    end = text.find("\n---", 4)
    fm, body = text[4:end], text[end + 4:]
    keys = re.findall(r"^([A-Za-z][\w-]*):", fm, re.M)
    name = re.search(r"^name:\s*(\S+)", fm, re.M)
    if not name or not NAME_RE.match(name.group(1)) or len(name.group(1)) > 64:
        problems.append("name: 1-64 chars of a-z, 0-9 and single hyphens")
    elif name.group(1) != skill.name:
        problems.append(f"name {name.group(1)!r} must equal directory {skill.name!r}")
    dm = re.search(r"^description:[ \t]*(>-?|\|-?)?[ \t]*\n((?:[ \t]+.*\n?)*)", fm, re.M)
    desc = " ".join(l.strip() for l in dm.group(2).splitlines()) if dm else ""
    if not desc:
        problems.append("description is required")
    elif len(desc) > 1024:
        problems.append(f"description is {len(desc)} chars (> 1024)")
    cm = re.search(r"^compatibility:\s*(.+)$", fm, re.M)
    if cm and len(cm.group(1)) > 500:
        problems.append("compatibility exceeds 500 chars")
    for k in keys:
        if k in CLAUDE_ONLY_FIELDS:
            problems.append(f"frontmatter field {k!r} is client specific; keep the shared skill portable")
    if re.search(r"!`[^`]+`", body):
        problems.append("dynamic command expansion (!`...`) is Claude-only")
    if "$ARGUMENTS" in body:
        problems.append("$ARGUMENTS substitution is Claude-only")
    if len(text.splitlines()) >= 500:
        problems.append("SKILL.md should stay under 500 lines")
    for ref in sorted(set(re.findall(r"`((?:references|assets|scripts)/[^`\s*]+)`", text))):
        if "*" in ref:
            continue
        if not (skill / ref).exists():
            problems.append(f"SKILL.md references missing file: {ref}")
        if ref.startswith("references/") and ref.count("/") > 1:
            problems.append(f"reference nested deeper than one level: {ref}")
    return problems


def check_entries(repo: Path, skill: Path) -> list[str]:
    problems = []
    canonical = tree_hashes(skill)
    for entry_root in (".claude/skills", ".github/skills"):
        entry = repo / entry_root / skill.name
        if not os.path.lexists(entry):
            continue
        if entry.is_symlink():
            link = os.readlink(entry)
            if os.path.isabs(link):
                problems.append(f"{entry_root}/{skill.name}: absolute symlink {link}")
            elif entry.resolve() != skill.resolve():
                problems.append(f"{entry_root}/{skill.name}: symlink points to {link}, not the canonical skill")
            continue
        got = tree_hashes(entry)
        if got != canonical:
            diff = sorted(set(got.items()) ^ set(canonical.items()))
            problems.append(f"{entry_root}/{skill.name}: copy differs from canonical skill "
                            f"({len(diff)} differing entries, e.g. {diff[0][0]})")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--skill", default="technical-document-review")
    args = ap.parse_args(argv)
    repo = Path(args.repo).resolve()
    skill = repo / "skills" / args.skill
    if not (skill / "SKILL.md").is_file():
        print(f"error: {skill}/SKILL.md not found", file=sys.stderr)
        return 2
    problems = check_skill(skill) + check_entries(repo, skill)
    try:
        meta = load_metadata(repo / "templates" / args.skill / "install.toml", repo)
    except MetadataError as e:
        problems.append(f"install.toml: {e}")
        meta = None
    for comp in (meta.companions if meta else []):
        # companion entries in this repository must point at the pinned submodule
        problems += check_entries(repo, comp.source)
        for lic in ("LICENSE", "LICENSE.md", "LICENSE.txt"):
            if (comp.source / lic).is_file():
                break
        else:
            problems.append(f"companion {comp.skill_id}: no LICENSE file in {comp.source.relative_to(repo)}")
    instr = repo / "templates" / args.skill / "instructions.md"
    if instr.is_file() and len(instr.read_text(encoding="utf-8")) > 3000:
        problems.append("instructions template is long; it must state usage conditions only, not copy the policy")
    for p in problems:
        print(f"PROBLEM: {p}")
    print("OK" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
