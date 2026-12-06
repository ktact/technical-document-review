"""Planning: compute the operations that move a target repository from its
recorded state (ledger) to the desired state, and every conflict that must
stop the change.  Planning never writes."""
from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .blocks import BlockError, find_block, insert_block, remove_block, replace_block, render_block
from .metadata import SkillMeta
from .textfile import TextFile, TextFileError, sha256

LEDGER_DIR = ".skill-installations"
MANIFEST_NAME = ".skill-manifest.json"
CLIENT_ENTRIES = {
    "claude": [".claude/skills"],
    "copilot": [".github/skills"],
    "both": [".claude/skills", ".github/skills"],
    "shared": [".claude/skills"],
}
INSTRUCTION_FILES = {
    "claude": "CLAUDE.md",
    "copilot": ".github/copilot-instructions.md",
    "agents": "AGENTS.md",
}
DEFAULT_INSTRUCTIONS = {"claude": ["claude"], "copilot": ["copilot"], "both": ["claude", "copilot"], "shared": ["claude", "copilot"]}
PROTECTED_TOP = {".git"}


class PlanError(Exception):
    """Invalid request (exit 2)."""


@dataclass
class Options:
    client: str
    mode: str  # copy | symlink
    instructions: list[str]
    init_config: bool = False
    force: set[str] = field(default_factory=set)
    companions: bool = True


@dataclass
class Plan:
    action: str
    ops: list[dict] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ledger: dict | None = None  # new ledger (None = delete ledger)
    noop: bool = False

    def summary(self) -> list[str]:
        out = []
        for op in self.ops:
            kind = op["op"]
            extra = f" -> {op['link']}" if kind == "symlink" else ""
            out.append(f"{kind:8} {op['path']}{extra}")
        return out


# ------------------------------------------------------------------ helpers
def check_rel(rel: str) -> str:
    p = PurePosixPath(rel)
    if not rel or p.is_absolute() or ".." in p.parts or rel.startswith("~") or "\\" in rel:
        raise PlanError(f"unsafe path: {rel!r}")
    if p.parts[0] in PROTECTED_TOP:
        raise PlanError(f"refusing to touch {rel!r}")
    return p.as_posix()


def parent_symlink(target: Path, rel: str) -> str | None:
    """Return the first ancestor component of ``rel`` that is a symlink."""
    cur = target
    parts = PurePosixPath(rel).parts
    for part in parts[:-1]:
        cur = cur / part
        if cur.is_symlink():
            return PurePosixPath(*cur.relative_to(target).parts).as_posix()
    return None


def file_state(target: Path, rel: str) -> tuple[str, str | None]:
    """('absent'|'file'|'link'|'dir'|'other', hash-or-linktext)."""
    p = target / rel
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return "absent", None
    if stat.S_ISLNK(st.st_mode):
        return "link", os.readlink(p)
    if stat.S_ISDIR(st.st_mode):
        return "dir", None
    if stat.S_ISREG(st.st_mode):
        return "file", sha256(p.read_bytes())
    return "other", None


def unit_ids(meta: SkillMeta) -> list[str]:
    return [meta.skill_id] + [c.skill_id for c in meta.companions]


def validate_ledger(ledger: dict, meta: SkillMeta) -> None:
    """Never trust the ledger blindly: every recorded path must be safe and belong to this skill
    (or one of its declared companion skills)."""
    skill_id = meta.skill_id
    if ledger.get("schema_version") != 1 or ledger.get("skill_id") != skill_id:
        raise PlanError("ledger schema/skill id mismatch")
    ids = unit_ids(meta)
    allowed_prefixes = [f"skills/{i}" for i in ids] + [f"{e}/{i}" for i in ids for es in CLIENT_ENTRIES.values() for e in es]
    allowed_link_targets = {f"skills/{i}" for i in ids}
    for c in meta.companions:  # companion linked in place inside the distribution repository itself
        try:
            allowed_link_targets.add(c.source.relative_to(meta.root).as_posix())
        except ValueError:
            pass
    for rel in list(ledger.get("files", {})) + list(ledger.get("links", {})):
        check_rel(rel)
        if not any(rel == a or rel.startswith(a + "/") for a in allowed_prefixes):
            raise PlanError(f"ledger records a path outside this skill's area: {rel}")
    for rel, link in ledger.get("links", {}).items():
        if os.path.isabs(link):
            raise PlanError(f"ledger records an absolute link: {rel} -> {link}")
        resolved = PurePosixPath(rel).parent / link
        norm: list[str] = []
        for part in resolved.parts:
            if part == "..":
                if not norm:
                    raise PlanError(f"ledger link escapes the repository: {rel} -> {link}")
                norm.pop()
            elif part != ".":
                norm.append(part)
        if "/".join(norm) not in allowed_link_targets:
            raise PlanError(f"ledger link does not point at a skill body: {rel} -> {link}")
    for rel in ledger.get("blocks", {}):
        check_rel(rel)
        if rel not in INSTRUCTION_FILES.values():
            raise PlanError(f"ledger records an unknown instruction file: {rel}")
    for rel in ledger.get("dirs_created", []):
        check_rel(rel)


def manifest_bytes(skill_id: str, version: str, files: dict[str, bytes]) -> bytes:
    data = {"skill_id": skill_id, "version": version,
            "files": {k: sha256(v) for k, v in sorted(files.items())},
            "note": "Generated by tools/install_skill.py. The manifest itself is not hashed."}
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


# ------------------------------------------------------------------ desired state
def desired_state(target: Path, meta: SkillMeta, opts: Options | None) -> dict:
    """files: rel -> (bytes, mode); links: rel -> linktext; blocks: rel -> body."""
    state = {"files": {}, "links": {}, "blocks": {}, "self_source": False, "companions": {}, "bodies": []}
    if opts is None:
        return state
    in_distribution = target.resolve() == meta.root.resolve()
    units = [(meta.skill_id, meta.source, meta.version, meta.source_files(), True)]
    if opts.companions:
        units += [(c.skill_id, c.source, c.version, c.source_files(), False) for c in meta.companions]
    for sid, source, version, files, is_main in units:
        body = f"skills/{sid}"
        if is_main:
            self_source = (target / body).resolve() == source.resolve()
            state["self_source"] = self_source
        else:
            # inside the distribution repository a companion is used in place (e.g. vendor/<submodule>)
            self_source = in_distribution
            if self_source:
                body = source.resolve().relative_to(meta.root.resolve()).as_posix()
            state["companions"][sid] = {"version": version, "self_source": self_source}
        state["bodies"].append((sid, body, self_source))
        src = {rel: (p.read_bytes(), 0o755 if os.access(p, os.X_OK) else 0o644) for rel, p in files.items()}
        man = manifest_bytes(sid, version, {k: v[0] for k, v in src.items()})
        if not self_source:
            for rel, (data, mode) in src.items():
                state["files"][f"{body}/{rel}"] = (data, mode)
            state["files"][f"{body}/{MANIFEST_NAME}"] = (man, 0o644)
        for entry_root in CLIENT_ENTRIES[opts.client]:
            entry = f"{entry_root}/{sid}"
            if opts.mode == "symlink":
                state["links"][entry] = os.path.relpath(body, entry_root)
            else:
                for rel, (data, mode) in src.items():
                    state["files"][f"{entry}/{rel}"] = (data, mode)
                state["files"][f"{entry}/{MANIFEST_NAME}"] = (man, 0o644)
    body_text = meta.instructions_body()
    if body_text is not None:
        for name in opts.instructions:
            state["blocks"][INSTRUCTION_FILES[name]] = body_text
    return state


def _dirs_of(rel: str) -> list[str]:
    parts = PurePosixPath(rel).parts[:-1]
    return ["/".join(parts[: i + 1]) for i in range(len(parts))]


# ------------------------------------------------------------------ planner
def make_plan(target: Path, meta: SkillMeta, action: str, opts: Options | None, ledger: dict | None,
              force: set[str] | None = None) -> Plan:
    plan = Plan(action=action)
    old = ledger or {"files": {}, "links": {}, "blocks": {}, "dirs_created": []}
    if ledger:
        validate_ledger(ledger, meta)
    want = desired_state(target, meta, opts)
    force = set(force or ()) | (opts.force if opts else set())

    def conflict(rel: str, msg: str, forceable: bool = True) -> bool:
        # --force only overrides local edits to files this installer manages. Files it never
        # installed are not overwritten even when named: the user moves them away first.
        if not forceable:
            hint = " (cannot be forced: move it away first)" if rel in force else ""
            plan.conflicts.append(f"{rel}: {msg}{hint}")
            return True
        if rel in force:
            plan.warnings.append(f"forced: {rel}: {msg}")
            return False
        plan.conflicts.append(f"{rel}: {msg}")
        return True

    deletes, unlinks, writes, links = [], [], [], []
    new_files: dict[str, str] = {}
    new_links: dict[str, str] = {}

    # ---- files that should exist
    for rel, (data, mode) in sorted(want["files"].items()):
        check_rel(rel)
        h = sha256(data)
        ps = parent_symlink(target, rel)
        if ps and ps not in old["links"]:
            conflict(rel, f"parent {ps} is a symlink not managed by this installer; refusing to write through it")
            continue
        if ps and ps in old["links"] and ps not in want["links"]:
            pass  # the link will be removed first (mode switch)
        elif ps:
            conflict(rel, f"parent {ps} is a managed symlink but also a copy target")
            continue
        kind, cur = file_state(target, rel) if not ps else ("absent", None)
        new_files[rel] = h
        if kind == "absent":
            writes.append({"op": "write", "path": rel, "data": data, "mode": mode, "expect": None, "hash": h})
        elif kind == "file":
            if cur == h:
                if rel not in old["files"] and conflict(rel, "same content exists but is not managed (unmanaged skill with the same name?)", forceable=False):
                    continue
                continue
            if rel not in old["files"]:
                if conflict(rel, "exists and is not managed by this installer", forceable=False):
                    continue
            elif old["files"][rel] != cur:
                if conflict(rel, "managed file was modified locally"):
                    continue
            writes.append({"op": "write", "path": rel, "data": data, "mode": mode, "expect": cur, "hash": h})
        else:
            conflict(rel, f"exists as {kind}; expected a regular file")
    # ---- links that should exist
    for rel, link in sorted(want["links"].items()):
        check_rel(rel)
        ps = parent_symlink(target, rel)
        if ps:
            conflict(rel, f"parent {ps} is a symlink")
            continue
        kind, cur = file_state(target, rel)
        new_links[rel] = link
        if kind == "link" and cur == link:
            if rel not in old["links"]:
                conflict(rel, "an identical symlink exists but is not managed", forceable=False)
            continue
        if kind == "absent":
            links.append({"op": "symlink", "path": rel, "link": link, "expect": None})
        elif kind == "dir" and any(f.startswith(rel + "/") for f in old["files"]):
            # managed copy being switched to a link: files are removed below, then the dir
            links.append({"op": "symlink", "path": rel, "link": link, "expect": None})
        elif kind == "link":
            if rel in old["links"] and old["links"][rel] == cur:
                unlinks.append({"op": "unlink", "path": rel, "expect": cur})
                links.append({"op": "symlink", "path": rel, "link": link, "expect": None})
            else:
                exists = (target / rel).exists()
                conflict(rel, f"unmanaged {'broken ' if not exists else ''}symlink -> {cur}", forceable=False)
        else:
            conflict(rel, f"exists as {kind} and is not managed by this installer", forceable=False)
    # ---- managed files no longer wanted
    for rel, h in sorted(old["files"].items()):
        if rel in want["files"]:
            continue
        ps = parent_symlink(target, rel)
        if ps:
            plan.warnings.append(f"{rel}: parent {ps} is now a symlink; record dropped")
            continue
        kind, cur = file_state(target, rel)
        if kind == "absent":
            plan.warnings.append(f"{rel}: managed file already missing")
        elif kind == "file" and cur == h:
            deletes.append({"op": "delete", "path": rel, "expect": cur})
        elif kind == "file":
            if not conflict(rel, "managed file was modified locally; not deleting"):
                deletes.append({"op": "delete", "path": rel, "expect": cur})
        else:
            conflict(rel, f"expected managed file, found {kind}")
    for rel, link in sorted(old["links"].items()):
        if rel in want["links"]:
            continue
        kind, cur = file_state(target, rel)
        if kind == "link" and cur == link:
            unlinks.append({"op": "unlink", "path": rel, "expect": cur})
        elif kind == "absent":
            plan.warnings.append(f"{rel}: managed symlink already missing")
        else:
            conflict(rel, f"managed symlink changed (now {kind} {cur or ''})")

    # ---- directories
    needed: set[str] = set()
    for rel in list(new_files) + list(new_links):
        needed.update(_dirs_of(rel))
    created = list(old.get("dirs_created", []))
    mkdirs = []
    removed_links = set(old["links"]) - set(want["links"])
    for d in sorted(needed, key=lambda x: x.count("/")):
        kind, _ = file_state(target, d)
        if any(d.startswith(l + "/") for l in removed_links):
            kind = "absent"  # currently reached through a symlink that is about to be removed
        if kind == "absent" and not any(d == m["path"] for m in mkdirs):
            if any(d.startswith(l + "/") or d == l for l in new_links):
                continue
            mkdirs.append({"op": "mkdir", "path": d})
            created.append(d)
        elif kind not in ("absent", "dir"):
            if kind == "link" and (d in old["links"] and d not in want["links"]):
                mkdirs.append({"op": "mkdir", "path": d})  # link replaced by a copy dir
                if d not in created:
                    created.append(d)
            else:
                conflict(d, f"expected a directory, found {kind}")
    rmdirs = []
    for d in sorted(set(created) - needed, key=lambda x: -x.count("/")):
        rmdirs.append({"op": "rmdir", "path": d})
    created = sorted(set(created) & needed)
    for l in new_links:
        if l in created:
            created.remove(l)
    # entries switched from copy to link: their directory must be removed before linking
    for lk in links:
        if lk["path"] in [r["path"] for r in rmdirs]:
            continue
        kind, _ = file_state(target, lk["path"])
        if kind == "dir":
            rmdirs.append({"op": "rmdir", "path": lk["path"]})
    rmdirs.sort(key=lambda r: -r["path"].count("/"))

    # ---- unknown files inside managed directories (left untouched)
    scan_roots = {f"{e}/{i}" for i in unit_ids(meta) for es in CLIENT_ENTRIES.values() for e in es}
    if not want["self_source"]:
        scan_roots.add(f"skills/{meta.skill_id}")
    for c in meta.companions:
        if not (want["companions"].get(c.skill_id) or {}).get("self_source"):
            scan_roots.add(f"skills/{c.skill_id}")
    for root in sorted(scan_roots):
        p = target / root
        if p.is_dir() and not p.is_symlink():
            for f in p.rglob("*"):
                if f.is_file() and not f.is_symlink():
                    rel = f.relative_to(target).as_posix()
                    if rel not in old["files"] and rel not in want["files"] and "__pycache__" not in rel:
                        plan.warnings.append(f"{rel}: unknown file inside a managed directory (left untouched)")

    # ---- instruction blocks
    blocks_new: dict[str, dict] = {}
    block_ops = []
    for rel in sorted(set(want["blocks"]) | set(old.get("blocks", {}))):
        check_rel(rel)
        rec = old.get("blocks", {}).get(rel)
        body = want["blocks"].get(rel)
        ps = parent_symlink(target, rel)
        if ps:
            conflict(rel, f"parent {ps} is a symlink")
            continue
        kind, cur = file_state(target, rel)
        if kind not in ("absent", "file"):
            conflict(rel, f"instruction file is a {kind}; not modifying")
            continue
        if kind == "absent":
            if body is None:
                plan.warnings.append(f"{rel}: instruction file missing; record dropped")
                continue
            if rec:
                if conflict(rel, "instruction file was deleted after installation"):
                    continue
            text = render_block(meta.skill_id, body, "\n")
            data = text.encode("utf-8")
            block_ops.append({"op": "write", "path": rel, "data": data, "mode": 0o644, "expect": None, "hash": sha256(data)})
            for d in _dirs_of(rel):
                if file_state(target, d)[0] == "absent" and not any(m["path"] == d for m in mkdirs):
                    mkdirs.append({"op": "mkdir", "path": d})
                    created.append(d)
            blocks_new[rel] = {"hash": sha256(data), "prefix": "", "created_file": True}
            continue
        raw = (target / rel).read_bytes()
        try:
            tf = TextFile.from_bytes(raw)
            loc = find_block(tf.text, meta.skill_id)
        except (TextFileError, BlockError) as e:
            plan.conflicts.append(f"{rel}: {e} (resolve manually; cannot be forced)")
            continue
        if body is not None:
            if loc is None:
                if rec and conflict(rel, "managed block was removed manually"):
                    continue
                ins = insert_block(tf, meta.skill_id, body)
                data = TextFile(tf.bom, tf.eol, ins.new_text).to_bytes()
                block_ops.append({"op": "write", "path": rel, "data": data, "mode": None, "expect": cur, "hash": sha256(data)})
                blocks_new[rel] = {"hash": ins.block_hash, "prefix": ins.prefix, "created_file": False}
                continue
            if not rec:
                if conflict(rel, "a managed block with this id exists but is not recorded in the ledger (unknown ownership)"):
                    continue
            elif loc.hash != rec["hash"] and conflict(rel, "managed block was edited by hand; not overwriting"):
                continue
            new_text, new_hash = replace_block(tf, meta.skill_id, body)
            blocks_new[rel] = {"hash": new_hash, "prefix": rec["prefix"] if rec else "",
                               "created_file": rec["created_file"] if rec else False}
            if new_text != tf.text:
                data = TextFile(tf.bom, tf.eol, new_text).to_bytes()
                block_ops.append({"op": "write", "path": rel, "data": data, "mode": None, "expect": cur, "hash": sha256(data)})
        else:  # remove
            if loc is None:
                plan.warnings.append(f"{rel}: managed block already absent; record dropped")
                continue
            if loc.hash != rec["hash"] and conflict(rel, "managed block was edited by hand; not removing"):
                blocks_new[rel] = rec
                continue
            new_text = remove_block(tf, meta.skill_id, rec["prefix"])
            if rec.get("created_file") and new_text.strip() == "":
                block_ops.append({"op": "delete", "path": rel, "expect": cur})
                for d in _dirs_of(rel):
                    if d in created:
                        rmdirs.append({"op": "rmdir", "path": d})
            else:
                data = TextFile(tf.bom, tf.eol, new_text).to_bytes()
                block_ops.append({"op": "write", "path": rel, "data": data, "mode": None, "expect": cur, "hash": sha256(data)})

    # ---- duplicate reading through imports (warning only)
    if "CLAUDE.md" in want["blocks"] and "AGENTS.md" in want["blocks"]:
        cm = target / "CLAUDE.md"
        if cm.is_file() and "@AGENTS.md" in cm.read_text(encoding="utf-8", errors="replace"):
            plan.warnings.append("CLAUDE.md imports @AGENTS.md: the instruction would be read twice by Claude Code")
    for name in ("CLAUDE.md", ".github/copilot-instructions.md", "AGENTS.md"):
        p = target / name
        if p.is_file():
            txt = p.read_text(encoding="utf-8", errors="replace")
            if "textlint" in txt or "校正" in txt and meta.skill_id not in txt:
                plan.warnings.append(f"{name}: mentions another proofreading method; review the instructions for conflicts manually")

    # ---- project config (user-owned; created only on explicit request, never overwritten)
    config_rec = old.get("config")
    if opts and opts.init_config:
        if not meta.project_config_path or not meta.project_config_template:
            raise PlanError("this skill declares no project config")
        rel = check_rel(meta.project_config_path)
        kind, _ = file_state(target, rel)
        if kind == "absent":
            data = meta.project_config_template.read_bytes()
            block_ops.append({"op": "write", "path": rel, "data": data, "mode": 0o644, "expect": None, "hash": sha256(data)})
            config_rec = {"path": rel, "created_by_installer": True}
        else:
            plan.warnings.append(f"{rel} exists; not overwriting the project configuration")

    plan.ops = deletes + unlinks + [o for o in block_ops if o["op"] == "delete"] + rmdirs + \
        sorted(mkdirs, key=lambda m: m["path"].count("/")) + writes + links + [o for o in block_ops if o["op"] != "delete"]
    if opts is None:
        plan.ledger = None
    else:
        plan.ledger = {
            "schema_version": 1, "skill_id": meta.skill_id, "version": meta.version,
            "distribution": {"skill_id": meta.skill_id, "version": meta.version},
            "client": opts.client, "mode": opts.mode, "instructions": sorted(opts.instructions),
            "self_source": want["self_source"],
            "companions": dict(sorted(want["companions"].items())),
            "files": dict(sorted(new_files.items())), "links": dict(sorted(new_links.items())),
            "blocks": dict(sorted(blocks_new.items())), "dirs_created": sorted(set(created)),
            **({"config": config_rec} if config_rec else {}),
        }
    unchanged_ledger = ledger is not None and plan.ledger is not None and \
        {k: v for k, v in ledger.items() if k != "installed_at"} == plan.ledger
    plan.noop = not plan.ops and (unchanged_ledger or (ledger is None and plan.ledger is None))
    return plan
