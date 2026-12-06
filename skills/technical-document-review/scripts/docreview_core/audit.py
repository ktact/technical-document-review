"""Cross-check the review ledger against the inventory and compute coverage.

``reviewed`` only means the block was examined for its applicable axes; it
never means the block is correct.  Technical verification is tracked
separately through claims and evidence.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from .findings import Records, load_records
from .inventory import current_file_state, load_run
from .rules import load_catalog, normalize_ws
from .util import read_json, read_jsonl, write_json

STANDARD_PREFIXES = {"TXT", "TERM", "SENT", "PARA", "STRUCT", "TECH", "EVID", "FIG", "COMPLETE", "REV"}


def _rate(num: int, den: int) -> float | None:
    return None if den == 0 else round(num / den, 4)


def run_audit(run: Path) -> dict:
    manifest, inventory = load_run(run)
    catalog = load_catalog()
    rec = load_records(run)
    errors: list[dict] = list(rec.errors)
    warnings: list[dict] = []
    by_id = {b["block_id"]: b for b in inventory}
    file_changes = current_file_state(manifest)
    unchanged_files = {f["path"] for f in manifest["files"]} - {p["path"] for p in file_changes}

    lint_ids: set[str] = set()
    lint_rows: list[dict] = []
    lint_meta = None
    if (run / "lint.json").exists():
        lint_meta = read_json(run / "lint.json")
        lint_rows = read_jsonl(run / "lint.jsonl")
        lint_ids = {r["id"] for r in lint_rows}

    source_cache: dict[str, list[str]] = {}

    def block_source(b: dict) -> str:
        if b["path"] not in unchanged_files:
            return ""
        if b["path"] not in source_cache:
            source_cache[b["path"]] = (Path(manifest["root"]) / b["path"]).read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(source_cache[b["path"]][b["start_line"] - 1:b["end_line"]])

    # ------------------------------------------------------------ findings
    for fid, f in rec.findings.items():
        for bid in f["block_ids"]:
            if bid not in by_id:
                errors.append({"code": "unknown_block", "where": f["_where"], "message": f"{fid}: block {bid} not in inventory"})
        blocks = [by_id[b] for b in f["block_ids"] if b in by_id]
        if blocks and not any(b["kind"] == "corpus" for b in blocks):
            hay = normalize_ws("".join(b["text"] + block_source(b) for b in blocks if b["kind"] != "document"))
            if any(b["kind"] == "document" for b in blocks):
                hay += normalize_ws("".join(x["text"] for x in inventory if x["path"] == blocks[0]["path"]))
            if normalize_ws(f["original"]) not in hay:
                errors.append({"code": "original_mismatch", "where": f["_where"],
                               "message": f"{fid}: 'original' does not occur in the referenced block(s)"})
        prefix = f["rule_id"].split("-")[0]
        if not catalog.rule_exists(f["rule_id"]):
            (errors if prefix in STANDARD_PREFIXES else warnings).append(
                {"code": "unknown_rule", "where": f["_where"], "message": f"{fid}: rule {f['rule_id']} not in catalog"})
        for e in f["evidence_ids"]:
            if e not in rec.evidence:
                errors.append({"code": "unknown_evidence", "where": f["_where"], "message": f"{fid}: evidence {e} missing"})
        for c in f.get("claim_ids", []):
            if c not in rec.claims:
                errors.append({"code": "unknown_claim", "where": f["_where"], "message": f"{fid}: claim {c} missing"})
        for lid in f.get("lint_ids", []):
            if lid not in lint_ids:
                errors.append({"code": "unknown_lint", "where": f["_where"], "message": f"{fid}: lint result {lid} missing"})
        if f["status"] in ("accepted", "rejected", "deferred") and f.get("decided_by") and f.get("decided_by") == f.get("reviewer"):
            warnings.append({"code": "self_decision", "where": f["_where"],
                             "message": f"{fid}: decided_by equals reviewer; an agent must not substitute for the author's decision"})

    # ------------------------------------------------------------ claims
    claimed_by_finding = {c for f in rec.findings.values() for c in f.get("claim_ids", [])}
    for cid, c in rec.claims.items():
        if c["block_id"] not in by_id:
            errors.append({"code": "unknown_block", "where": c["_where"], "message": f"{cid}: block {c['block_id']} not in inventory"})
        for e in c["evidence_ids"]:
            if e not in rec.evidence:
                errors.append({"code": "unknown_evidence", "where": c["_where"], "message": f"{cid}: evidence {e} missing"})
        if c["verification_status"] == "verified":
            rels = {rec.evidence[e]["relation_to_claim"] for e in c["evidence_ids"] if e in rec.evidence}
            if rels and not rels & {"supports", "partially_supports"}:
                errors.append({"code": "evidence_does_not_support", "where": c["_where"],
                               "message": f"{cid}: verified but no evidence has relation supports/partially_supports"})
        if c["verification_status"] == "contradicted" and cid not in claimed_by_finding and not c.get("finding_ids"):
            errors.append({"code": "contradicted_without_finding", "where": c["_where"],
                           "message": f"{cid}: contradicted claim must be linked to a finding"})

    # ------------------------------------------------------------ reviews
    grouped: dict[str, list[dict]] = {}
    for r in rec.reviews:
        grouped.setdefault(r["block_id"], []).append(r)
    state: dict[str, str] = {}
    stale: list[dict] = []
    axis_blocked: list[str] = []
    reviewers: dict[str, int] = {}
    valid_by: dict[str, dict] = {}
    for bid, rs in grouped.items():
        b = by_id.get(bid)
        if b is None:
            for r in rs:
                errors.append({"code": "unknown_block", "where": r["_where"], "message": f"review for unknown block {bid}"})
            continue
        if b["applicability"] == "container":
            for r in rs:
                errors.append({"code": "container_review", "where": r["_where"],
                               "message": f"{bid} is a container; review its leaf blocks"})
            continue
        valid, reasons = [], []
        for r in rs:
            why = []
            if r["content_hash"] != b["content_hash"]:
                why.append("content changed")
            if r["context_hash"] != b["context_hash"]:
                why.append("context changed")
            if r["policy_version"] != manifest["policy_version"]:
                why.append(f"policy {r['policy_version']} != {manifest['policy_version']}")
            (reasons.append((r, why)) if why else valid.append(r))
        if len(valid) > 1:
            errors.append({"code": "duplicate_review", "block_id": bid,
                           "where": ", ".join(r["_where"] for r in valid), "message": f"{bid}: more than one valid review"})
            state[bid] = "invalid"
            continue
        if not valid:
            state[bid] = "stale"
            stale.append({"block_id": bid, "path": b["path"], "line": b["start_line"],
                          "reasons": sorted({w for _, why in reasons for w in why})})
            continue
        r = valid[0]
        valid_by[bid] = r
        reviewers[r["reviewer"]] = reviewers.get(r["reviewer"], 0) + 1
        st = r["status"]
        if st == "pending":
            state[bid] = "pending"
            continue
        if st == "not_applicable":
            if b["applicability"] == "applicable":
                state[bid] = "not_applicable"
            else:
                state[bid] = "not_applicable"
            continue
        if st == "blocked":
            state[bid] = "blocked"
            continue
        # reviewed
        problems = []
        for ax in b["applicable_axes"]:
            v = r["axes"].get(ax)
            if v is None or v == "pending":
                problems.append(f"axis {ax} not recorded")
        for ax, v in r["axes"].items():
            if ax not in b["applicable_axes"] and v not in ("not_applicable",):
                warnings.append({"code": "extra_axis", "where": r["_where"], "message": f"{bid}: axis {ax} is not applicable to {b['kind']}"})
            if v == "blocked":
                if not r["notes"].strip():
                    problems.append(f"axis {ax} blocked without notes")
                axis_blocked.append(bid)
            if v == "finding":
                linked = [rec.findings[f] for f in r["finding_ids"] if f in rec.findings]
                if not any(f["rule_id"].split("-")[0] == ax for f in linked):
                    problems.append(f"axis {ax}=finding but no linked finding with a {ax}-* rule")
        for fid in r["finding_ids"]:
            f = rec.findings.get(fid)
            if f is None:
                problems.append(f"finding {fid} missing")
            elif bid not in f["block_ids"]:
                problems.append(f"finding {fid} does not reference this block")
        for cid in r["claim_ids"]:
            c = rec.claims.get(cid)
            if c is None:
                problems.append(f"claim {cid} missing")
            elif c["block_id"] != bid:
                problems.append(f"claim {cid} belongs to {c['block_id']}")
        if problems:
            errors.append({"code": "invalid_review", "block_id": bid, "where": r["_where"], "message": "; ".join(problems)})
            state[bid] = "invalid"
        else:
            state[bid] = "reviewed"
    for f in rec.findings.values():
        for bid in f["block_ids"]:
            if bid in grouped and state.get(bid) == "reviewed":
                r = next((x for x in grouped[bid]), None)
                if r and f["id"] not in r["finding_ids"] and by_id.get(bid, {}).get("kind") not in ("corpus", "document"):
                    warnings.append({"code": "finding_not_in_review", "where": f["_where"],
                                     "message": f"{f['id']} references {bid} but the block's review does not list it"})

    # ------------------------------------------------------------ bulk "pass" records
    # A ledger proves that every block has a record, not that it was read. Many all-pass
    # records with empty or identical notes suggest records generated in bulk.
    all_pass = []
    for bid, st_ in state.items():
        if st_ != "reviewed" or by_id.get(bid, {}).get("kind") in ("document", "corpus"):
            continue
        r = valid_by[bid]
        if not r["finding_ids"] and all(v in ("pass", "not_applicable") for v in r["axes"].values()):
            all_pass.append(r["notes"].strip())
    note_counts: dict[str, int] = {}
    for n in all_pass:
        note_counts[n] = note_counts.get(n, 0) + 1
    templated = sum(c for n, c in note_counts.items() if n == "" or c >= 10)
    review_quality = {"all_pass_records": len(all_pass), "empty_or_repeated_notes": templated,
                      "bulk_suspected": len(all_pass) >= 20 and templated >= 0.8 * len(all_pass)}
    if review_quality["bulk_suspected"]:
        warnings.append({"code": "bulk_pass_suspected", "where": "reviews/",
                         "message": f"{templated}/{len(all_pass)} 件の pass 記録が空または同じ notes。"
                                    "一括で生成した記録の疑いがある。各ブロックで確かめた内容を notes に書く"})

    # ------------------------------------------------------------ coverage
    leaves = [b for b in inventory if b["leaf"] and b["kind"] not in ("document", "corpus")]
    applicable = [b for b in leaves if b["applicability"] == "applicable"]
    in_scope = [b for b in applicable if b.get("in_scope")]

    def tally(blocks: list[dict]) -> dict:
        t = {"applicable": len(blocks), "reviewed": 0, "pending": 0, "blocked": 0, "stale": 0,
             "not_applicable": 0, "invalid": 0}
        for b in blocks:
            s = state.get(b["block_id"], "pending")
            t[s] += 1
        den = t["applicable"] - t["not_applicable"]
        t["inspection_rate"] = _rate(t["reviewed"], den)
        t["unconfirmed_rate"] = _rate(t["pending"] + t["blocked"] + t["stale"] + t["invalid"], den)
        return t

    coverage = tally(in_scope)
    coverage.update({
        "leaf_blocks": len(leaves),
        "inventory_not_applicable": len(leaves) - len(applicable),
        "out_of_scope": len(applicable) - len(in_scope),
        "reviewed_with_blocked_axis": len(set(axis_blocked)),
    })
    per_file: dict[str, dict] = {}
    for path in sorted({b["path"] for b in leaves}):
        per_file[path] = tally([b for b in in_scope if b["path"] == path])
    per_section: dict[str, dict] = {}
    for b in in_scope:
        key = f"{b['path']} § {b['heading_path'][0] if b['heading_path'] else '(冒頭)'}"
        per_section.setdefault(key, []).append(b)  # type: ignore[arg-type]
    per_section = {k: tally(v) for k, v in per_section.items()}  # type: ignore[arg-type]
    units = [b for b in inventory if b["kind"] in ("document", "corpus") and b["applicability"] == "applicable" and b.get("in_scope")]
    doc_level = tally(units)

    # ------------------------------------------------------------ claims & findings summary
    claims = list(rec.claims.values())
    need = [c for c in claims if c["verification_status"] != "not_applicable"]
    claim_summary = {
        "total": len(claims),
        "requiring_verification": len(need),
        "verified": sum(c["verification_status"] == "verified" for c in claims),
        "contradicted": sum(c["verification_status"] == "contradicted" for c in claims),
        "unverified": sum(c["verification_status"] == "unverified" for c in claims),
        "not_applicable": len(claims) - len(need),
        "high_risk_unverified": sorted(c["id"] for c in claims if c["risk"] == "high" and c["verification_status"] == "unverified"),
    }
    claim_summary["verification_rate"] = _rate(claim_summary["verified"], len(need))
    finding_summary: dict[str, dict] = {}
    for f in rec.findings.values():
        finding_summary.setdefault(f["severity"], {}).setdefault(f["status"], 0)
        finding_summary[f["severity"]][f["status"]] += 1

    lint_summary = {"ran": lint_meta is not None}
    if lint_meta:
        linked = {lid for f in rec.findings.values() for lid in f.get("lint_ids", [])}
        lint_summary.update({
            "policy_hash_matches": lint_meta.get("policy_hash") == manifest["policy_hash"],
            "snapshot_matches": lint_meta.get("snapshot_id") == manifest["snapshot_id"],
            "candidates": lint_meta["summary"]["candidates"],
            "violations": lint_meta["summary"]["violations"],
            "violations_unlinked": sorted(r["id"] for r in lint_rows if r["kind"] == "violation" and r["id"] not in linked),
            "candidates_linked": sum(1 for r in lint_rows if r["kind"] == "candidate" and r["id"] in linked),
        })
    visual = [b for b in in_scope if b["kind"] in ("diagram", "image")]
    pending_ids = [b["block_id"] for b in in_scope if state.get(b["block_id"], "pending") == "pending"]
    blocked_ids = [b["block_id"] for b in in_scope if state.get(b["block_id"]) == "blocked"]

    if errors:
        status = "invalid"
    elif not in_scope:
        status = "empty"
    elif coverage["pending"] or coverage["stale"] or coverage["blocked"] or doc_level["pending"] or doc_level["stale"] or doc_level["blocked"]:
        status = "partial"
    else:
        status = "complete"
    audit = {
        "snapshot_id": manifest["snapshot_id"],
        "policy_version": manifest["policy_version"],
        "scope": manifest["scope"],
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": status,
        "input_changed": file_changes,
        "errors": errors,
        "warnings": warnings,
        "coverage": coverage,
        "document_level": doc_level,
        "per_file": per_file,
        "per_section": per_section,
        "claims": claim_summary,
        "findings": finding_summary,
        "lint": lint_summary,
        "reviewers": reviewers,
        "review_quality": review_quality,
        "visual_blocks": len(visual),
        "pending_blocks": pending_ids,
        "blocked_blocks": blocked_ids,
        "stale_blocks": stale,
        "record_files": rec.files,
    }
    write_json(run / "audit.json", audit)
    return audit


def records_for(run: Path) -> Records:
    return load_records(run)
