"""Command line for the generic Agent Skill installer.

Exit codes: 0 success / consistent, 1 check mismatch or conflict,
2 invalid arguments or metadata, 3 I/O or transaction failure.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .metadata import MetadataError, load_metadata
from .plan import CLIENT_ENTRIES, DEFAULT_INSTRUCTIONS, INSTRUCTION_FILES, Options, PlanError, file_state, make_plan, validate_ledger
from .txn import ConcurrentChange, TxnError, apply_plan, ledger_path, pending_journal, recover

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_SKILL = "technical-document-review"


def _emit(args, human: list[str], data: dict) -> None:
    if getattr(args, "json", False):
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    else:
        print("\n".join(human))


def _meta(args):
    path = Path(args.metadata) if args.metadata else REPO_ROOT / "templates" / args.skill / "install.toml"
    return load_metadata(path)


def _read_ledger(target: Path, skill_id: str) -> dict | None:
    lp = ledger_path(target, skill_id)
    if not lp.exists():
        return None
    try:
        return json.loads(lp.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        raise PlanError(f"ledger {lp} is corrupt; restore it from version control or remove the managed files manually "
                        "(the installer will not take ownership of existing files automatically)")


def _parse_instr(value: str | None, client: str) -> list[str]:
    if value is None:
        return list(DEFAULT_INSTRUCTIONS[client])
    items = [v.strip() for v in value.split(",") if v.strip()]
    if items == ["none"]:
        return []
    bad = [v for v in items if v not in INSTRUCTION_FILES]
    if bad or "none" in items:
        raise PlanError(f"--instructions accepts claude, copilot, agents or none: {value}")
    return sorted(set(items))


def _target(args) -> Path:
    t = Path(args.target).expanduser().resolve()
    if not t.is_dir():
        raise PlanError(f"target is not a directory: {t}")
    return t


def _report_plan(args, plan, target: Path, applied: bool, notes=None) -> int:
    human = []
    verb = "planned" if not applied else "applied"
    if plan.noop:
        human.append("no changes (already in the requested state)")
    else:
        human += [f"[{verb}] {line}" for line in plan.summary()]
    human += [f"WARNING: {w}" for w in plan.warnings]
    human += [f"CONFLICT: {c}" for c in plan.conflicts]
    human += [f"note: {n}" for n in (notes or [])]
    if plan.conflicts:
        human.append("nothing was written; resolve the conflicts (or use --force PATH for a specific managed file)")
    _emit(args, human, {"action": plan.action, "applied": applied and not plan.conflicts, "noop": plan.noop,
                        "ops": [{k: v for k, v in o.items() if k != "data"} for o in plan.ops],
                        "warnings": plan.warnings, "conflicts": plan.conflicts, "notes": notes or [],
                        "target": str(target)})
    return 1 if plan.conflicts else 0


def _guard_journal(target: Path) -> None:
    if pending_journal(target):
        raise TxnError("an unfinished installer journal exists (interrupted run). Run `recover --target ...` first")


def _companions_choice(args, ledger: dict) -> bool:
    if getattr(args, "no_companions", False):
        return False
    if getattr(args, "with_companions", False):
        return True
    return "companions" not in ledger or bool(ledger["companions"])


def cmd_install(args, action: str = "install") -> int:
    target = _target(args)
    _guard_journal(target)
    meta = _meta(args)
    ledger = _read_ledger(target, meta.skill_id)
    if action == "install":
        if not args.client:
            raise PlanError("--client is required (claude, copilot, both, shared)")
        opts = Options(client=args.client, mode=args.mode or "copy", instructions=_parse_instr(args.instructions, args.client),
                       init_config=args.init_config, force=set(args.force or []), companions=not args.no_companions)
        if ledger:
            probe = make_plan(target, meta, "install", opts, ledger)
            if not probe.noop:
                raise PlanError("already installed with a different state or version; use `update` (it keeps or changes the recorded choices)")
            return _report_plan(args, probe, target, applied=False)
    else:  # update
        if not ledger:
            raise PlanError("not installed (no ledger); use `install`")
        client = args.client or ledger["client"]
        opts = Options(client=client, mode=args.mode or ledger["mode"],
                       instructions=_parse_instr(args.instructions, client) if args.instructions else list(ledger["instructions"]),
                       init_config=args.init_config, force=set(args.force or []),
                       companions=_companions_choice(args, ledger))
    plan = make_plan(target, meta, action, opts, ledger)
    if args.dry_run or plan.conflicts or plan.noop:
        return _report_plan(args, plan, target, applied=False)
    notes = apply_plan(target, plan, meta.skill_id)
    return _report_plan(args, plan, target, applied=True, notes=notes)


def cmd_uninstall(args) -> int:
    target = _target(args)
    _guard_journal(target)
    meta = _meta(args)
    ledger = _read_ledger(target, meta.skill_id)
    if not ledger:
        raise PlanError("not installed (no ledger). Nothing is removed without a ledger")
    plan = make_plan(target, meta, "uninstall", None, ledger, force=set(args.force or []))
    if args.dry_run or plan.conflicts:
        return _report_plan(args, plan, target, applied=False)
    notes = apply_plan(target, plan, meta.skill_id)
    notes.append("project configuration, glossary and review results were not touched")
    return _report_plan(args, plan, target, applied=True, notes=notes)


def _check(target: Path, meta, ledger: dict) -> tuple[list[str], list[str]]:
    from .blocks import BlockError, find_block
    from .textfile import TextFile, TextFileError
    problems, info = [], []
    validate_ledger(ledger, meta)
    for rel, h in ledger["files"].items():
        kind, cur = file_state(target, rel)
        if kind != "file":
            problems.append(f"{rel}: missing or not a file ({kind})")
        elif cur != h:
            problems.append(f"{rel}: modified (hash differs from ledger)")
    for rel, link in ledger["links"].items():
        kind, cur = file_state(target, rel)
        if kind != "link" or cur != link:
            problems.append(f"{rel}: symlink missing or changed")
        elif not (target / rel).exists():
            problems.append(f"{rel}: broken symlink")
    for rel, rec in ledger["blocks"].items():
        p = target / rel
        if not p.is_file():
            problems.append(f"{rel}: instruction file missing")
            continue
        try:
            loc = find_block(TextFile.from_bytes(p.read_bytes()).text, meta.skill_id)
        except (TextFileError, BlockError) as e:
            problems.append(f"{rel}: {e}")
            continue
        if loc is None:
            problems.append(f"{rel}: managed block missing")
        elif loc.hash != rec["hash"]:
            problems.append(f"{rel}: managed block edited")
    if pending_journal(target):
        problems.append("unfinished installer journal present (run recover)")
    if ledger["version"] != meta.version:
        info.append(f"installed {ledger['version']}, distribution offers {meta.version} (update available)")
    else:
        plan = make_plan(target, meta, "update", Options(ledger["client"], ledger["mode"], ledger["instructions"], companions=bool(ledger.get("companions"))), ledger)
        if not plan.noop and not plan.conflicts:
            info.append("distribution content differs from the installed copy (update available)")
    return problems, info


def cmd_check(args) -> int:
    target = _target(args)
    meta = _meta(args)
    ledger = _read_ledger(target, meta.skill_id)
    if not ledger:
        _emit(args, ["not installed"], {"installed": False})
        return 1
    problems, info = _check(target, meta, ledger)
    _emit(args, (problems or ["consistent with the ledger"]) + [f"info: {i}" for i in info],
          {"installed": True, "problems": problems, "info": info})
    return 1 if problems or (args.against_source and info) else 0


def cmd_status(args) -> int:
    target = _target(args)
    meta = _meta(args)
    ledger = _read_ledger(target, meta.skill_id)
    if not ledger:
        _emit(args, [f"{meta.skill_id}: not installed in {target}"], {"installed": False})
        return 0
    problems, info = _check(target, meta, ledger)
    entries = [f"{e}/{meta.skill_id}" for e in CLIENT_ENTRIES[ledger["client"]]]
    human = [f"{meta.skill_id} {ledger['version']} (client={ledger['client']}, mode={ledger['mode']})",
             f"body: skills/{meta.skill_id}{' (distribution source itself)' if ledger.get('self_source') else ''}",
             f"entries: {', '.join(entries)}",
             "companions: " + (", ".join(f"{k} {v['version']}" for k, v in (ledger.get("companions") or {}).items()) or "none"),
             f"instructions: {', '.join(INSTRUCTION_FILES[i] for i in ledger['instructions']) or 'none'}",
             f"managed files: {len(ledger['files'])}, links: {len(ledger['links'])}"]
    human += [f"problem: {p}" for p in problems] + [f"info: {i}" for i in info]
    if not problems:
        human.append("state: consistent")
    _emit(args, human, {"installed": True, "ledger": ledger, "problems": problems, "info": info})
    return 0


def cmd_recover(args) -> int:
    target = _target(args)
    r = recover(target)
    _emit(args, [f"recover: {r['status']}"] + [f"restored {p}" for p in r["restored"]] + [f"FAILED {p}" for p in r["failed"]], r)
    return 0 if r["status"] in ("clean", "recovered") else 3


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="install_skill.py", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, write=True):
        sp.add_argument("--target", required=True, help="repository to install into")
        sp.add_argument("--skill", default=DEFAULT_SKILL, help="templates/<skill>/install.toml in this repository")
        sp.add_argument("--metadata", help="explicit install.toml (generic use with other skills)")
        sp.add_argument("--json", action="store_true")
        if write:
            sp.add_argument("--dry-run", action="store_true", help="show the plan; write nothing")
            sp.add_argument("--force", action="append", metavar="PATH",
                            help="allow replacing this specific managed path despite local edits (repeatable)")

    for name in ("install", "update"):
        sp = sub.add_parser(name)
        common(sp)
        sp.add_argument("--client", choices=sorted(CLIENT_ENTRIES))
        sp.add_argument("--mode", choices=["copy", "symlink"])
        sp.add_argument("--instructions", help="comma separated: claude,copilot,agents | none")
        sp.add_argument("--init-config", action="store_true", help="create the project config if absent (never overwrites)")
        sp.add_argument("--no-companions", action="store_true", help="do not install the companion skills declared in install.toml")
        if name == "update":
            sp.add_argument("--with-companions", action="store_true", help="install companion skills again after --no-companions")
        sp.set_defaults(fn=(lambda a, n=name: cmd_install(a, n)))
    sp = sub.add_parser("uninstall")
    common(sp)
    sp.set_defaults(fn=cmd_uninstall)
    sp = sub.add_parser("status")
    common(sp, write=False)
    sp.set_defaults(fn=cmd_status)
    sp = sub.add_parser("check")
    common(sp, write=False)
    sp.add_argument("--against-source", action="store_true", help="also fail when the distribution has a newer version/content")
    sp.set_defaults(fn=cmd_check)
    sp = sub.add_parser("recover")
    common(sp, write=False)
    sp.set_defaults(fn=cmd_recover)
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code in (0, None) else 2
    try:
        return args.fn(args)
    except (MetadataError, PlanError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except ConcurrentChange as e:
        print(f"conflict: {e}", file=sys.stderr)
        return 1
    except (TxnError, OSError) as e:
        print(f"I/O error: {e}", file=sys.stderr)
        return 3
