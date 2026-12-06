#!/usr/bin/env python3
"""docreview - deterministic support tooling for the technical-document-review skill.

Exit codes:
  0  command succeeded (for ``gate``: the configured gate is satisfied)
  1  quality gate failed, or lint violations in --strict mode
  2  argument / configuration / schema / environment error
  3  undecidable: review incomplete, inputs changed, stale results
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from docreview_core import util  # noqa: E402
from docreview_core.util import DocReviewError, Undecidable, read_json, write_json, write_jsonl  # noqa: E402


def _print(args, human: str, data) -> None:
    if getattr(args, "json", False):
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    else:
        print(human)


def _run_dir(p: str) -> Path:
    run = Path(p)
    if run.name == "latest" and run.is_file():
        run = Path(run.read_text(encoding="utf-8").strip())
    if not (run / "manifest.json").exists():
        raise DocReviewError(f"not a run directory: {run} (run `inventory` first)")
    return run


def _load_run_cfg(run: Path) -> dict:
    eff = read_json(run / "config.effective.json")
    cfg = eff["config"]
    cfg["_config_dir"] = eff.get("config_dir")
    return cfg


# ---------------------------------------------------------------- commands
def cmd_inventory(args) -> int:
    from docreview_core.config import load_config
    from docreview_core.inventory import build_inventory
    root = Path(args.root).resolve()
    cfg_path = Path(args.config) if args.config else (root / "docreview.toml" if (root / "docreview.toml").exists() else None)
    cli = {"profile": args.profile}
    if args.include:
        cli["include"] = args.include
    cfg, origin = load_config(cfg_path, cli)
    if args.out:
        out = Path(args.out)
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        out = root / cfg["output_dir"] / "runs" / stamp
    if (out / "manifest.json").exists() and not args.force:
        raise DocReviewError(f"{out} already contains a run; use another --out or --force to overwrite")
    if args.force and out.exists():
        for d in ("reviews", "findings", "claims", "evidence", "revision_checks"):
            if any((out / d).glob("*.jsonl")):
                raise DocReviewError(f"{out}/{d} contains records; refusing to overwrite a run with review data")
    scope = args.scope or ("paths" if args.paths else "full")
    m = build_inventory(root, cfg, origin, out, scope=scope, paths=args.paths, base=args.base)
    latest = root / cfg["output_dir"] / "latest"
    try:
        latest.parent.mkdir(parents=True, exist_ok=True)
        latest.write_text(str(out.resolve()) + "\n", encoding="utf-8")
    except OSError:
        pass
    c = m["counts"]
    _print(args, (f"snapshot {m['snapshot_id']} -> {out}\n"
                  f"files {len(m['files'])} (excluded {len(m['excluded'])}), leaf blocks {c['leaf_blocks']}, "
                  f"applicable {c['applicable']} (in scope {c['in_scope_applicable']}), not applicable {c['not_applicable']}, "
                  f"document-level units {c['document_units']}, scope={scope}"), {"run": str(out), **m})
    return 0


def cmd_lint(args) -> int:
    from docreview_core.inventory import glossary_hash, load_run, policy_hash
    from docreview_core.rules import LintContext, load_catalog, load_glossary, run_lint
    run = _run_dir(args.run)
    manifest, inventory = load_run(run)
    cfg = _load_run_cfg(run)
    root = Path(manifest["root"])
    if manifest["policy_hash"] != policy_hash():
        raise Undecidable("rules/references changed since the snapshot; create a new inventory")
    if glossary_hash(cfg, root) != manifest["glossary_hash"]:
        raise Undecidable("glossary changed since the snapshot; create a new inventory")
    from docreview_core.inventory import current_file_state
    changed = current_file_state(manifest)
    if changed:
        raise Undecidable(f"inputs changed since the snapshot: {changed}")
    file_lines = {}
    for f in manifest["files"]:
        if f.get("unreadable"):
            file_lines[f["path"]] = []
            continue
        from docreview_core.parser import split_lines
        file_lines[f["path"]] = split_lines((root / f["path"]).read_bytes())[0]
    ctx = LintContext(root=root, cfg=cfg, catalog=load_catalog(), terms=load_glossary(cfg, root),
                      inventory=inventory, file_lines=file_lines,
                      skill_dirs=[Path(sys.argv[0]).absolute().parent.parent, Path(__file__).resolve().parent.parent])
    results, summary = run_lint(ctx)
    comp = summary["companions"]["yomiyasu"]
    tl = summary["companions"]["textlint"]
    for st in (comp, tl):
        if st.get("error"):
            raise DocReviewError(st["error"])
    write_jsonl(run / "lint.jsonl", results)
    write_json(run / "lint.json", {"snapshot_id": manifest["snapshot_id"], "policy_hash": manifest["policy_hash"],
                                   "summary": summary, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    shown = [r for r in results if args.only in (None, r["kind"])] if not args.quiet else []
    lines = [f"{r['path']}:{r['line']}:{r['column']}: [{r['kind']}] {r['check_id']} 「{r['match']}」 {r['message']}"
             for r in shown]
    if comp["status"] == "ran":
        lines.append(f"-- yomiyasu {comp.get('version') or '?'} (doc-type={comp.get('doc_type') or 'none'}): "
                     f"{comp['imported']} candidate(s) imported, {comp['suppressed']} suppressed"
                     + (f", {len(comp['errors'])} error(s): {comp['errors'][0]}" if comp["errors"] else ""))
    elif comp["status"] == "not_found":
        lines.append("-- yomiyasu: not installed next to this skill (companion check skipped)")
    if tl["status"] == "ran":
        lines.append(f"-- textlint: {tl['imported']} candidate(s) imported, {tl['suppressed']} suppressed"
                     + (f", error: {tl['errors'][0]}" if tl["errors"] else ""))
    elif tl["status"] == "no_config":
        lines.append("-- textlint: installed but no .textlintrc (skipped)")
    lines.append(f"-- {summary['violations']} violation(s), {summary['candidates']} candidate(s), "
                 f"{len(summary['suppressed'])} suppressed by exceptions. Candidates are not confirmed defects.")
    _print(args, "\n".join(lines), {"summary": summary, "results": results})
    strict = args.strict or cfg["lint"]["strict"]
    return 1 if strict and summary["violations"] else 0


def cmd_batches(args) -> int:
    from docreview_core.batches import make_batches
    run = _run_dir(args.run)
    cfg = _load_run_cfg(run)
    only = None
    if args.pending_only:
        from docreview_core.audit import run_audit
        a = run_audit(run)
        only = set(a["pending_blocks"]) | {s["block_id"] for s in a["stale_blocks"]} | set(a["blocked_blocks"])
    bs = make_batches(run, args.max_blocks or cfg["review"]["max_blocks"], args.split_level or cfg["review"]["split_level"],
                      cfg["review"]["context_blocks"] if args.context is None else args.context, only)
    human = "\n".join(f"{b['batch_id']}: {b['path']} L{b['start_line']}-{b['end_line']} targets={len(b['target_block_ids'])}" for b in bs)
    human += f"\n-- {len(bs)} batch(es) in {run / 'batches'}; write reviews/<batch>.jsonl and findings/<batch>.jsonl"
    _print(args, human, {"batches": bs})
    return 0


def cmd_audit(args) -> int:
    from docreview_core.audit import run_audit
    run = _run_dir(args.run)
    a = run_audit(run)
    c = a["coverage"]
    rate = lambda v: "n/a" if v is None else f"{v * 100:.1f}%"
    human = [f"audit: {a['status']}  inspected {c['reviewed']}/{c['applicable'] - c['not_applicable']} ({rate(c['inspection_rate'])}), "
             f"pending {c['pending']}, blocked {c['blocked']}, stale {c['stale']}, invalid {c['invalid']}, N/A {c['not_applicable']}",
             f"document-level: reviewed {a['document_level']['reviewed']}/{a['document_level']['applicable']}",
             f"claims: verified {a['claims']['verified']}, contradicted {a['claims']['contradicted']}, unverified {a['claims']['unverified']}"]
    if a["input_changed"]:
        human.append(f"INPUT CHANGED since snapshot: {a['input_changed']}")
    for e in a["errors"]:
        human.append(f"ERROR [{e['code']}] {e.get('where', '')}: {e['message']}")
    for w in a["warnings"]:
        human.append(f"warning [{w['code']}] {w.get('where', '')}: {w['message']}")
    _print(args, "\n".join(human), a)
    if any(e["code"] in ("schema", "invalid_json") for e in a["errors"]):
        return 2
    if a["errors"]:
        return 1
    if a["status"] != "complete" or a["input_changed"]:
        return 3
    return 0


def cmd_report(args) -> int:
    from docreview_core.report import build_report
    run = _run_dir(args.run)
    text = build_report(run)
    _print(args, text if args.stdout else f"report written to {run / 'report.md'}", {"report": str(run / "report.md")})
    return 0


def cmd_gate(args) -> int:
    from docreview_core.gate import EXIT, run_gate
    run = _run_dir(args.run)
    g = run_gate(run, Path(args.root) if args.root else None, Path(args.config) if args.config else None)
    human = [f"gate: {g['status']}"]
    for label, key in (("FAIL", "fail_reasons"), ("INCOMPLETE", "incomplete_reasons"), ("EXCEPTION", "exceptions"), ("note", "notes")):
        human += [f"  {label}: {x}" for x in g[key]]
    human.append(g["disclaimer"])
    _print(args, "\n".join(human), g)
    return EXIT[g["status"]]


def cmd_diff(args) -> int:
    from docreview_core.diff import run_diff
    d = run_diff(Path(args.before), Path(args.after))
    _print(args, json.dumps(d["counts"], ensure_ascii=False) + "\n" + "\n".join(
        f"modified {m['before']['path']}:{m['before']['lines']} -> {m['after']['lines']} ({m['similarity']})" for m in d["modified"]), d)
    return 0


def cmd_verify_revision(args) -> int:
    from docreview_core.diff import verify_revision
    r = verify_revision(_run_dir(args.before), _run_dir(args.after))
    human = [f"{len(r['candidates'])} revision candidate(s) written to {Path(args.after) / 'revision.json'}"]
    for c in r["candidates"]:
        loc = c["after"] or c["before"]
        human.append(f"{c['id']} [{c['category']}] {loc['path']}:{loc['lines'][0]} {c['message']}")
    human.append("Record a decision per candidate in revision_checks/*.jsonl (see references/revision-verification.md).")
    _print(args, "\n".join(human), r)
    return 0


def cmd_carry(args) -> int:
    from docreview_core.diff import carry_reviews
    r = carry_reviews(_run_dir(args.src), _run_dir(args.dst))
    _print(args, json.dumps(r, ensure_ascii=False), r)
    return 0


def cmd_resume(args) -> int:
    from docreview_core.audit import run_audit
    from docreview_core.inventory import current_file_state, load_run, policy_hash
    run = _run_dir(args.run)
    manifest, inventory = load_run(run)
    problems = []
    if manifest["policy_hash"] != policy_hash():
        problems.append("規範が変更された: 新しい inventory を作成し、carry で有効なレビューを引き継ぐ")
    changed = current_file_state(manifest, Path(args.root) if args.root else None)
    if changed:
        problems.append(f"原稿が変更された: {changed}。新しい inventory を作成し carry を実行する")
    a = run_audit(run)
    by_id = {b["block_id"]: b for b in inventory}
    todo = [{"block_id": b, "state": "pending", "path": by_id[b]["path"], "line": by_id[b]["start_line"]} for b in a["pending_blocks"]]
    todo += [{"block_id": s["block_id"], "state": "stale", "path": s["path"], "line": s["line"], "reasons": s["reasons"]} for s in a["stale_blocks"]]
    todo += [{"block_id": b, "state": "blocked", "path": by_id[b]["path"], "line": by_id[b]["start_line"]} for b in a["blocked_blocks"]]
    units = [b for b in inventory if b["kind"] in ("document", "corpus") and b["applicability"] == "applicable" and b.get("in_scope")]
    data = {"problems": problems, "todo": todo, "audit_status": a["status"], "errors": a["errors"],
            "document_level": a["document_level"]}
    human = problems + [f"{t['state']:8} {t['path']}:{t['line']} {t['block_id']}" for t in todo]
    if a["document_level"]["pending"] or a["document_level"]["stale"]:
        human.append(f"document-level units pending/stale: {a['document_level']['pending'] + a['document_level']['stale']} of {len(units)}")
    if a["errors"]:
        human.append(f"{len(a['errors'])} ledger error(s); run audit for details")
    if not todo and not problems and not a["errors"] and not a["document_level"]["pending"]:
        human.append("nothing to resume")
    elif not problems:
        human.append("run `batches --pending-only` to regenerate batches for the remaining blocks")
    _print(args, "\n".join(human), data)
    return 3 if problems else 0


def cmd_glossary(args) -> int:
    from docreview_core.config import load_config
    from docreview_core.glossary_tools import export_markdown, export_prh
    from docreview_core.rules import check_glossary, load_glossary
    root = Path(args.root).resolve()
    cfg_path = Path(args.config) if args.config else (root / "docreview.toml" if (root / "docreview.toml").exists() else None)
    cfg, _ = load_config(cfg_path)
    # check/export describe the project's glossary: built-in examples only on request
    cfg["style"]["use_builtin_glossary"] = bool(args.with_builtin)
    terms = load_glossary(cfg, root)
    if not terms:
        raise DocReviewError("no glossary terms: set style.term_policy in docreview.toml "
                             "(or pass --with-builtin to see the built-in examples)")
    if args.action == "check":
        probs = check_glossary(terms)
        _print(args, "\n".join(f"{p['level']}: {p['term']}: {p['message']}" for p in probs) or f"{len(terms)} term(s), no problems", probs)
        return 1 if any(p["level"] == "error" for p in probs) else 0
    text = export_markdown(terms) if args.format == "md" else export_prh(terms, args.include_suggest)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"written {args.out}")
    else:
        print(text, end="")
    return 0


def cmd_rules(args) -> int:
    from docreview_core.rules import load_catalog, run_check_tests
    cat = load_catalog()
    if args.action == "test":
        fails = run_check_tests(cat)
        print("\n".join(fails) or f"all embedded rule examples passed ({sum(len(c.tests) for c in cat.checks)})")
        return 1 if fails else 0
    rows = [f"{r['id']:11} {r['axis']:8} {r['severity_default']} {r['automation']:9} {r['title']}" for r in cat.rules.values()]
    _print(args, f"policy {cat.version}\n" + "\n".join(rows), {"version": cat.version, "rules": list(cat.rules.values())})
    return 0


def cmd_validate(args) -> int:
    from docreview_core.schema import schema_names, validate_record
    if args.schema not in schema_names():
        raise DocReviewError(f"unknown schema {args.schema}; known: {schema_names()}")
    bad = 0
    for no, obj, err in util.iter_jsonl(Path(args.file)):
        errs = [err] if err else validate_record(args.schema, obj)
        for e in errs:
            bad += 1
            print(f"{args.file}:{no}: {e}")
    print(f"{'OK' if not bad else 'INVALID'}: {args.file}")
    return 2 if bad else 0


def cmd_init(args) -> int:
    dst = Path(args.out)
    if dst.exists():
        raise DocReviewError(f"{dst} exists; not overwriting")
    dst.write_text((util.ASSETS_DIR / "config.example.toml").read_text(encoding="utf-8"), encoding="utf-8")
    print(f"written {dst}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="docreview", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"docreview {util.TOOL_VERSION}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("--json", action="store_true", help="machine-readable output on stdout")
        sp.set_defaults(fn=fn)
        return sp

    sp = add("inventory", cmd_inventory, "snapshot the documents and build the block inventory")
    sp.add_argument("--root", default=".")
    sp.add_argument("--config")
    sp.add_argument("--out")
    sp.add_argument("--profile")
    sp.add_argument("--include", nargs="+")
    sp.add_argument("--scope", choices=["full", "changed", "paths"])
    sp.add_argument("--paths", nargs="+")
    sp.add_argument("--base", default="HEAD", help="git base for --scope changed")
    sp.add_argument("--force", action="store_true")
    sp = add("lint", cmd_lint, "deterministic checks (candidates and violations)")
    sp.add_argument("--run", required=True)
    sp.add_argument("--strict", action="store_true")
    sp.add_argument("--only", choices=["violation", "candidate"], help="print only this kind (lint.jsonl keeps all)")
    sp.add_argument("--quiet", action="store_true", help="print only the summary lines")
    sp = add("batches", cmd_batches, "split in-scope blocks into review batches")
    sp.add_argument("--run", required=True)
    sp.add_argument("--max-blocks", type=int)
    sp.add_argument("--split-level", type=int)
    sp.add_argument("--context", type=int)
    sp.add_argument("--pending-only", action="store_true")
    sp = add("audit", cmd_audit, "cross-check the ledger and compute coverage")
    sp.add_argument("--run", required=True)
    sp = add("report", cmd_report, "write report.md")
    sp.add_argument("--run", required=True)
    sp.add_argument("--stdout", action="store_true")
    sp = add("gate", cmd_gate, "evaluate the quality gate")
    sp.add_argument("--run", required=True)
    sp.add_argument("--root")
    sp.add_argument("--config")
    sp = add("diff", cmd_diff, "compare two runs")
    sp.add_argument("--before", required=True)
    sp.add_argument("--after", required=True)
    sp = add("verify-revision", cmd_verify_revision, "list meaning-change candidates between two runs")
    sp.add_argument("--before", required=True)
    sp.add_argument("--after", required=True)
    sp = add("carry", cmd_carry, "carry still-valid reviews from an older run into a newer one")
    sp.add_argument("--from", dest="src", required=True)
    sp.add_argument("--to", dest="dst", required=True)
    sp = add("resume", cmd_resume, "list pending / stale / blocked work of a run")
    sp.add_argument("--run", required=True)
    sp.add_argument("--root")
    sp = add("glossary", cmd_glossary, "check or export the glossary")
    sp.add_argument("action", choices=["check", "export"])
    sp.add_argument("--root", default=".")
    sp.add_argument("--config")
    sp.add_argument("--format", choices=["md", "prh"], default="md")
    sp.add_argument("--out")
    sp.add_argument("--include-suggest", action="store_true")
    sp.add_argument("--with-builtin", action="store_true", help="also include the built-in example terms")
    sp.add_argument("--no-builtin", action="store_true", help="(default; kept for compatibility)")
    sp = add("rules", cmd_rules, "list rules or run their embedded examples")
    sp.add_argument("action", choices=["list", "test"])
    sp = add("validate", cmd_validate, "validate a JSONL file against a bundled schema")
    sp.add_argument("schema")
    sp.add_argument("file")
    sp = add("init", cmd_init, "write an example docreview.toml")
    sp.add_argument("--out", default="docreview.toml")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code not in (0, None) else 0
    try:
        return args.fn(args)
    except DocReviewError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except Undecidable as e:
        print(f"undecidable: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
