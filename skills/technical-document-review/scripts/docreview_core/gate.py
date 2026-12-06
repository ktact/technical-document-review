"""Quality gate.

Result is one of pass / pass_with_exceptions / fail / incomplete, with every
reason listed.  A pass is a statement about the recorded procedure and
evidence, not an absolute guarantee of document quality.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from .audit import run_audit
from .config import config_hash, load_config
from .findings import load_records
from .inventory import current_file_state, load_run, policy_hash
from .util import discover_files, read_json, write_json

EXIT = {"pass": 0, "pass_with_exceptions": 0, "fail": 1, "incomplete": 3}


def run_gate(run: Path, root: Path | None = None, config_path: Path | None = None) -> dict:
    manifest, inventory = load_run(run)
    eff = read_json(run / "config.effective.json")
    cfg = eff["config"]
    gate_cfg = cfg["gate"]
    fail: list[str] = []
    incomplete: list[str] = []
    exceptions: list[str] = []
    notes: list[str] = []

    # 1. snapshot integrity -------------------------------------------------
    if manifest["policy_hash"] != policy_hash():
        incomplete.append("規範（rules/references/glossary/profiles）がスナップショット作成後に変更された。inventory からやり直す")
    if config_path is not None:
        cur, _ = load_config(config_path)
        if config_hash(cur) != manifest["config_hash"]:
            incomplete.append("設定ファイルがスナップショット作成時と異なる")
    root = Path(root or manifest["root"])
    for p in current_file_state(manifest, root):
        incomplete.append(f"入力が変更された: {p['path']} ({p['problem']})")
    now_files, _ = discover_files(root, cfg["include"], cfg["exclude"])
    for extra in sorted(set(now_files) - {f["path"] for f in manifest["files"]}):
        incomplete.append(f"スナップショットにない対象ファイル: {extra}")

    # 2. ledger --------------------------------------------------------------
    audit = run_audit(run)
    for e in audit["errors"]:
        fail.append(f"台帳エラー [{e['code']}] {e.get('where', '')}: {e['message']}")
    cov = audit["coverage"]
    if audit["status"] == "empty":
        incomplete.append("適用対象ブロックが0件（100%とは扱わない）")
    if gate_cfg["require_full_coverage"]:
        for k in ("pending", "stale", "blocked"):
            if cov[k]:
                incomplete.append(f"{k} のブロックが {cov[k]} 件ある")
        dl = audit["document_level"]
        for k in ("pending", "stale", "blocked"):
            if dl[k]:
                incomplete.append(f"文書／コーパス単位レビューの {k} が {dl[k]} 件ある")
    if manifest["scope"]["mode"] != "full":
        notes.append(f"scope={manifest['scope']['mode']}: 部分範囲のレビューであり全面レビューではない")
    if cov["reviewed_with_blocked_axis"]:
        notes.append(f"一部の観点が blocked のまま reviewed とされたブロック: {cov['reviewed_with_blocked_axis']} 件")

    # 3. findings / claims ---------------------------------------------------
    rec = load_records(run)
    blocking = set(gate_cfg["fail_on"])
    for f in rec.findings.values():
        if f["severity"] not in blocking:
            continue
        if f["status"] in ("open", "deferred"):
            fail.append(f"未解決の {f['severity']} 指摘 {f['id']} ({f['rule_id']}, status={f['status']})")
        elif f["status"] == "accepted":
            exceptions.append(f"{f['id']} ({f['severity']}) は {f.get('decided_by')} が受容: {f.get('decision_reason')}")
    if gate_cfg["require_evidence_for_high_risk"]:
        for cid in audit["claims"]["high_risk_unverified"]:
            incomplete.append(f"高リスクの主張 {cid} が未検証")
    for c in rec.claims.values():
        if c["verification_status"] == "contradicted":
            linked = [f for f in rec.findings.values() if c["id"] in f.get("claim_ids", [])] + \
                     [rec.findings[x] for x in c.get("finding_ids", []) if x in rec.findings]
            if not any(f["status"] in ("fixed", "accepted") for f in linked):
                fail.append(f"反証された主張 {c['id']} が修正・受容されていない")

    # 4. revision ------------------------------------------------------------
    rev_path = run / "revision.json"
    if rev_path.exists():
        rev = read_json(rev_path)
        if rev["after_snapshot"] != manifest["snapshot_id"]:
            incomplete.append("revision.json が現在のスナップショットに対応しない")
        decided = rec.revision_checks
        missing = [c["id"] for c in rev["candidates"] if c["id"] not in decided]
        if missing and gate_cfg["require_revision_verification"]:
            incomplete.append(f"修正差分の判定が未記録の候補が {len(missing)} 件ある")
        for cid, d in decided.items():
            if d["decision"] == "meaning_changed":
                fail.append(f"承認されていない意味の変化: {cid} ({d['notes']})")
            elif d["decision"] == "intentional_correction":
                exceptions.append(f"{cid} は根拠付きの意図的訂正（承認: {d['approved_by']}）")
        unknown = set(decided) - {c["id"] for c in rev["candidates"]}
        for u in sorted(unknown):
            fail.append(f"revision_checks に存在しない候補 ID: {u}")
        for s in rev.get("shared_changes", []):
            notes.append(f"{s} が変更された。影響する本文の再確認が必要")
    elif gate_cfg["require_revision_verification"]:
        notes.append("修正差分の検証記録なし（修正を伴わないレビューなら問題ない）")

    # 5. deterministic checks -------------------------------------------------
    lint = audit["lint"]
    if not lint["ran"]:
        incomplete.append("lint が実行されていない")
    else:
        if not lint["policy_hash_matches"] or not lint["snapshot_matches"]:
            incomplete.append("lint 結果が現在のスナップショット／規範と一致しない")
        if gate_cfg["lint_violations_fail"] and lint["violations_unlinked"]:
            fail.append(f"指摘に紐付いていない lint violation が {len(lint['violations_unlinked'])} 件ある")
        lint_meta = read_json(run / "lint.json")
        for s in lint_meta["summary"]["suppressed"]:
            exceptions.append(f"lint {s['check_id']} {s['path']}:{s['line']} は設定の例外 #{s['exception_index']} で除外")
        for s in lint_meta["summary"]["expired_exceptions"]:
            notes.append(f"期限切れの例外 #{s['index']} ({s['rule_id']}) は適用していない")
        comps = lint_meta["summary"].get("companions", {})
        labels = {"ran": "実行した", "disabled": "設定で無効", "not_found": "見つからず未実行",
                  "no_config": "設定ファイル（.textlintrc）がなく未実行"}
        for name in ("yomiyasu", "textlint"):
            st = comps.get(name)
            if st:
                notes.append(f"{name}: {labels.get(st.get('status'), st.get('status'))}"
                             + (f"（取り込んだ候補 {st.get('imported', 0)} 件）" if st.get("status") == "ran" else ""))
                for e in st.get("errors", []):
                    notes.append(f"{name} の実行エラー: {e}")
    if audit.get("review_quality", {}).get("bulk_suspected"):
        q = audit["review_quality"]
        notes.append(f"一括記録の疑い: pass 記録 {q['all_pass_records']} 件のうち {q['empty_or_repeated_notes']} 件の notes が空または同じ。"
                     "精読の証拠として弱い。独立したレビューで確かめること")
    if audit["visual_blocks"]:
        notes.append(f"図・画像 {audit['visual_blocks']} 件: レンダリング結果の視認確認の有無を FIG 観点の notes で確認すること（構文検査は視認確認ではない）")
    notes.append("未実施の任意検査: 文書ビルド（mdbook build 等）とリンク先 URL の到達確認はこのツールでは実行していない")

    if fail:
        status = "fail"
    elif incomplete:
        status = "incomplete"
    elif exceptions:
        status = "pass_with_exceptions"
    else:
        status = "pass"
    result = {
        "status": status,
        "snapshot_id": manifest["snapshot_id"],
        "evaluated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "scope": manifest["scope"],
        "fail_reasons": fail,
        "incomplete_reasons": incomplete,
        "exceptions": exceptions,
        "notes": notes,
        "coverage": {k: cov[k] for k in ("applicable", "reviewed", "pending", "blocked", "stale", "not_applicable",
                                         "inspection_rate", "unconfirmed_rate")},
        "disclaimer": "定義された証拠と手続きに基づく判定であり、文書品質の絶対的な保証ではない。",
    }
    write_json(run / "gate.json", result)
    return result
