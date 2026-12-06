"""Declarative distribution metadata (install.toml) for any Agent Skill."""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
EXCLUDED_NAMES = {"__pycache__", ".DS_Store", ".skill-manifest.json", ".git"}
EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".tmp")


class MetadataError(Exception):
    pass


def _collect(source: Path, exclude: tuple[str, ...] = ()) -> dict[str, Path]:
    """Relative POSIX path -> absolute path of every distributable file under ``source``."""
    out: dict[str, Path] = {}
    for p in sorted(source.rglob("*")):
        rel = p.relative_to(source)
        posix = PurePosixPath(rel).as_posix()
        if any(part in EXCLUDED_NAMES for part in rel.parts) or p.name.endswith(EXCLUDED_SUFFIXES):
            continue
        if any(posix == e or posix.startswith(e.rstrip("/") + "/") for e in exclude):
            continue
        if p.is_symlink():
            raise MetadataError(f"symlink inside skill source is not distributable: {source.name}/{rel}")
        if p.is_file():
            out[posix] = p
    return out


@dataclass
class CompanionMeta:
    """Another Agent Skill (typically a git submodule) installed next to the main skill."""
    skill_id: str
    source: Path
    version: str
    exclude: tuple[str, ...] = ()
    url: str = ""

    def source_files(self) -> dict[str, Path]:
        return _collect(self.source, self.exclude)


@dataclass
class SkillMeta:
    root: Path  # distribution repository root
    skill_id: str
    source: Path
    instructions_template: Path | None
    project_config_template: Path | None
    project_config_path: str | None
    version: str
    companions: list[CompanionMeta] = field(default_factory=list)

    def source_files(self) -> dict[str, Path]:
        """Relative POSIX path -> absolute path of every distributable file."""
        return _collect(self.source)

    def instructions_body(self) -> str | None:
        if self.instructions_template is None:
            return None
        return self.instructions_template.read_text(encoding="utf-8")


def _safe_rel(root: Path, value: str, key: str) -> Path:
    p = PurePosixPath(value)
    if p.is_absolute() or ".." in p.parts or value.startswith("~"):
        raise MetadataError(f"{key}: path must be relative to the distribution root without '..': {value}")
    full = (root / p).resolve()
    try:
        full.relative_to(root.resolve())
    except ValueError:
        raise MetadataError(f"{key}: resolves outside the distribution root: {value}")
    return full


def read_frontmatter(skill_md: Path) -> dict:
    text = skill_md.read_text(encoding="utf-8")
    if not text.startswith("---"):
        raise MetadataError(f"{skill_md}: missing YAML frontmatter")
    end = text.find("\n---", 3)
    if end == -1:
        raise MetadataError(f"{skill_md}: unterminated frontmatter")
    fm = text[3:end]
    data: dict = {}
    m = re.search(r"^name:\s*(\S+)\s*$", fm, re.M)
    if m:
        data["name"] = m.group(1).strip("'\"")
    m = re.search(r"^metadata:\s*\n((?:[ \t]+.*\n?)*)", fm, re.M)
    if m:
        vm = re.search(r"^\s+version:\s*['\"]?([^'\"\n]+)['\"]?\s*$", m.group(1), re.M)
        if vm:
            data["version"] = vm.group(1).strip()
    data["_raw"] = fm
    return data


def load_metadata(path: Path, root: Path | None = None) -> SkillMeta:
    path = path.resolve()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise MetadataError(f"metadata not found: {path}")
    except tomllib.TOMLDecodeError as e:
        raise MetadataError(f"invalid TOML in {path}: {e}")
    if data.get("schema_version") != 1:
        raise MetadataError("install.toml: schema_version must be 1")
    root = (root or path.parent.parent.parent).resolve()
    sid = data.get("skill_id", "")
    if not NAME_RE.match(sid) or len(sid) > 64:
        raise MetadataError(f"skill_id must be lowercase letters, digits and hyphens (<=64): {sid!r}")
    source = _safe_rel(root, data.get("source", ""), "source")
    if not (source / "SKILL.md").is_file():
        raise MetadataError(f"source has no SKILL.md: {source}")
    if source.name != sid:
        raise MetadataError(f"source directory name {source.name!r} must equal skill_id {sid!r}")
    fm = read_frontmatter(source / "SKILL.md")
    if fm.get("name") != sid:
        raise MetadataError(f"SKILL.md name {fm.get('name')!r} does not match skill_id {sid!r}")
    if not fm.get("version"):
        raise MetadataError("SKILL.md frontmatter needs metadata.version (single source of the version)")
    instr = _safe_rel(root, data["instructions_template"], "instructions_template") if data.get("instructions_template") else None
    if instr is not None and not instr.is_file():
        raise MetadataError(f"instructions_template not found: {instr}")
    cfg_t = _safe_rel(root, data["project_config_template"], "project_config_template") if data.get("project_config_template") else None
    cfg_p = data.get("project_config_path")
    if cfg_p:
        pp = PurePosixPath(cfg_p)
        if pp.is_absolute() or ".." in pp.parts:
            raise MetadataError("project_config_path must be relative without '..'")
    companions = [_load_companion(root, c, sid) for c in data.get("companion", [])]
    ids = [sid] + [c.skill_id for c in companions]
    if len(set(ids)) != len(ids):
        raise MetadataError("companion skill ids must be unique and differ from skill_id")
    return SkillMeta(root=root, skill_id=sid, source=source, instructions_template=instr,
                     project_config_template=cfg_t, project_config_path=cfg_p, version=fm["version"],
                     companions=companions)


def _load_companion(root: Path, data: dict, main_id: str) -> CompanionMeta:
    cid = data.get("skill_id", "")
    if not NAME_RE.match(cid) or len(cid) > 64:
        raise MetadataError(f"companion skill_id must be lowercase letters, digits and hyphens: {cid!r}")
    source = _safe_rel(root, data.get("source", ""), f"companion {cid} source")
    if not (source / "SKILL.md").is_file():
        hint = " (run `git submodule update --init` in the distribution repository)" if data.get("submodule") else ""
        raise MetadataError(f"companion {cid}: no SKILL.md in {source}{hint}")
    if source.name != cid:
        raise MetadataError(f"companion source directory name {source.name!r} must equal its skill_id {cid!r}")
    fm = read_frontmatter(source / "SKILL.md")
    if fm.get("name") != cid:
        raise MetadataError(f"companion SKILL.md name {fm.get('name')!r} does not match {cid!r}")
    exclude = tuple(data.get("exclude", []))
    for e in exclude:
        pe = PurePosixPath(e)
        if pe.is_absolute() or ".." in pe.parts:
            raise MetadataError(f"companion {cid}: exclude must be relative: {e}")
    return CompanionMeta(skill_id=cid, source=source, version=fm.get("version") or "unknown",
                         exclude=exclude, url=data.get("url", ""))
