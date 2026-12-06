"""Human-readable report generated from audit, lint, records and gate."""
from __future__ import annotations

from pathlib import Path

from .audit import run_audit
from .findings import load_records
from .inventory import load_run
from .util import ASSETS_DIR, read_json, read_jsonl

SEV_ORDER = {"P1": 0, "P2": 1, "P3": 2, "P4": 3}


def _pct(v) -> str:
    return "n/a（対象0件）" if v is None else f"{v * 100:.1f}%"


def _esc(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def build_report(run: Path) -> str:
    manifest, inventory = load_run(run)
    audit = run_audit(run)
    rec = load_records(run)
    by_id = {b["block_id"]: b for b in inventory}
    gate = read_json(run / "gate.json") if (run / "gate.json").exists() else None
    lint = read_jsonl(run / "lint.jsonl") if (run / "lint.jsonl").exists() else []
    cov = audit["coverage"]

    summary = [
        f"- 監査状態: **{audit['status']}**（complete / partial / invalid / empty）",
        f"- 判定: **{gate['status']}**（評価 {gate['evaluated_at']}）" if gate else "- 判定: 未評価",
        f"- 検査実施率: {_pct(cov['inspection_rate'])}（reviewed {cov['reviewed']} / 適用対象 {cov['applicable'] - cov['not_applicable']}）",
        f"- 未確認率: {_pct(cov['unconfirmed_rate'])}（pending {cov['pending']}, blocked {cov['blocked']}, stale {cov['stale']}, invalid {cov['invalid']}）",
        f"- 全ブロック {cov['leaf_blocks']} / 範囲外 {cov['out_of_scope']} / 構造上の対象外 {cov['inventory_not_applicable']} / レビューで対象外 {cov['not_applicable']}",
        f"- 根拠確認率: {_pct(audit['claims']['verification_rate'])}（verified {audit['claims']['verified']}, contradicted {audit['claims']['contradicted']}, unverified {audit['claims']['unverified']}）",
        "- `reviewed` は定められた観点で検査したことを表し、内容が正しいことを保証しない。",
    ]
    if manifest["scope"]["mode"] != "full":
        summary.append(f"- **部分範囲のレビュー**（scope={manifest['scope']['mode']}）。全面レビューではない。")

    per_file = ["| ファイル | 適用 | reviewed | pending | blocked | stale | N/A | 実施率 |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for p, t in audit["per_file"].items():
        per_file.append(f"| `{p}` | {t['applicable']} | {t['reviewed']} | {t['pending']} | {t['blocked']} | {t['stale']} | {t['not_applicable']} | {_pct(t['inspection_rate'])} |")
    per_section = ["| 章・節 | 適用 | reviewed | 未確認 |", "|---|---:|---:|---:|"]
    for k, t in audit["per_section"].items():
        per_section.append(f"| {_esc(k)} | {t['applicable']} | {t['reviewed']} | {t['pending'] + t['blocked'] + t['stale'] + t['invalid']} |")

    findings = sorted(rec.findings.values(), key=lambda f: (SEV_ORDER[f["severity"]], f["id"]))
    frows = []
    for f in findings:
        locs = []
        for bid in f["block_ids"]:
            b = by_id.get(bid)
            locs.append(f"`{b['path']}:{b['start_line']}`" if b else f"`{bid}`(不明)")
        frows.append(
            f"### {f['id']} [{f['severity']} / 確信度 {f['confidence']} / {f['status']}] {f['rule_id']}\n\n"
            f"- 位置: {', '.join(locs)}\n- 原文: 「{_esc(f['original'])}」\n- 問題: {f['problem']}\n- 理由: {f['reason']}\n"
            f"- 修正案: {f['suggestion']}\n- 技術検証: {f['verification_status']}"
            + (f"（根拠: {', '.join(f['evidence_ids'])}）" if f["evidence_ids"] else "")
            + ("\n- **著者の判断が必要**" if f["requires_author_decision"] else "")
            + (f"\n- 決裁: {f.get('decided_by')} — {f.get('decision_reason')}" if f.get("decided_by") else "")
        )
    claims = ["| ID | 位置 | 主張 | 種別 | リスク | 状態 | 根拠 |", "|---|---|---|---|---|---|---|"]
    for c in sorted(rec.claims.values(), key=lambda c: c["id"]):
        b = by_id.get(c["block_id"])
        claims.append(f"| {c['id']} | `{b['path']}:{b['start_line']}` | {_esc(c['statement'])} | {c['kind']} | {c['risk']} | {c['verification_status']} | {', '.join(c['evidence_ids']) or '-'} |" if b else
                      f"| {c['id']} | ? | {_esc(c['statement'])} | {c['kind']} | {c['risk']} | {c['verification_status']} | - |")
    evid = ["| ID | 種別 | 資料 | 版 | 位置 | 確認日 | 関係 |", "|---|---|---|---|---|---|---|"]
    for e in sorted(rec.evidence.values(), key=lambda e: e["id"]):
        evid.append(f"| {e['id']} | {e['kind']} | {_esc(e['title'])} | {_esc(e['version'])} | {_esc(e['locator'])} | {e['accessed_at']} | {e['relation_to_claim']} |")

    lint_lines = [f"- 候補 {audit['lint'].get('candidates', 0)} 件 / 違反 {audit['lint'].get('violations', 0)} 件"
                  + ("（未実行）" if not audit["lint"]["ran"] else "")]
    by_check: dict[str, int] = {}
    for r in lint:
        by_check[r["check_id"]] = by_check.get(r["check_id"], 0) + 1
    lint_lines += [f"  - {k}: {v}" for k, v in sorted(by_check.items())]
    lint_lines.append("- 候補は確定した誤りではない。違反は指摘（lint_ids）に紐付けて扱いを記録する。")
    if audit["lint"].get("violations_unlinked"):
        lint_lines.append(f"- 指摘に未紐付けの違反: {len(audit['lint']['violations_unlinked'])} 件")

    unresolved = []
    for bid in audit["pending_blocks"][:50]:
        b = by_id[bid]
        unresolved.append(f"- pending `{b['path']}:{b['start_line']}-{b['end_line']}` {b['kind']}")
    if len(audit["pending_blocks"]) > 50:
        unresolved.append(f"- … ほか {len(audit['pending_blocks']) - 50} 件")
    for s in audit["stale_blocks"]:
        unresolved.append(f"- stale `{s['path']}:{s['line']}` ({', '.join(s['reasons'])})")
    for bid in audit["blocked_blocks"]:
        b = by_id[bid]
        unresolved.append(f"- blocked `{b['path']}:{b['start_line']}`")
    for cid in audit["claims"]["high_risk_unverified"]:
        unresolved.append(f"- 高リスクの未検証の主張 {cid}")
    for f in findings:
        if f["status"] in ("open", "deferred"):
            unresolved.append(f"- 未解決の指摘 {f['id']} ({f['severity']})")
    for e in audit["errors"]:
        unresolved.append(f"- 台帳エラー [{e['code']}] {e.get('where', '')}: {e['message']}")

    gate_lines = []
    if gate:
        gate_lines.append(f"**{gate['status']}** — {gate['disclaimer']}")
        for label, key in (("fail の理由", "fail_reasons"), ("incomplete の理由", "incomplete_reasons"),
                           ("例外承認", "exceptions"), ("注記", "notes")):
            if gate[key]:
                gate_lines.append(f"\n{label}:\n" + "\n".join(f"- {x}" for x in gate[key]))
    else:
        gate_lines.append("gate コマンドは未実行。")

    reviewers = ", ".join(f"{k}（{v}件）" for k, v in audit["reviewers"].items()) or "なし"
    independence = ("レビュー担当が1名のみ。執筆者と同じエージェントであれば独立性はない。"
                    if len(audit["reviewers"]) <= 1 else "複数のレビュー担当が記録されている。独立性は記録の運用に依存する。")
    limitations = [
        f"- 図・画像 {audit['visual_blocks']} 件のレンダリング結果は、FIG 観点の notes に視認確認の記録がない限り未確認として扱う。",
        "- AI による実施記録は監査可能な自己申告であり、必要に応じて人間または独立したエージェントの再レビューを行う。",
        "- 判定が pass でも、それは定義された手続きと証拠に基づく判定で、未知の欠陥がないことを保証しない。",
    ]

    tpl = (ASSETS_DIR / "report-template.md").read_text(encoding="utf-8")
    values = {
        "snapshot_id": manifest["snapshot_id"],
        "created_at": manifest["created_at"],
        "policy_version": manifest["policy_version"],
        "scope": f"{manifest['scope']['mode']}" + (f" paths={manifest['scope']['paths']}" if manifest["scope"]["paths"] else ""),
        "git": (f"{manifest['git'].get('commit', '')[:12]}{' (dirty)' if manifest['git'].get('dirty') else ''}"
                if manifest["git"].get("available") else "git 情報なし"),
        "files": str(len(manifest["files"])),
        "excluded": "\n".join(f"- `{e['path']}`: {e['reason']}" for e in manifest["excluded"]) or "- なし",
        "summary": "\n".join(summary),
        "per_file": "\n".join(per_file),
        "per_section": "\n".join(per_section),
        "findings": "\n\n".join(frows) or "指摘なし（レビュー未完了の場合は指摘がないことを意味しない）。",
        "claims": "\n".join(claims) if rec.claims else "記録された主張なし。",
        "evidence": "\n".join(evid) if rec.evidence else "記録された根拠なし。",
        "lint": "\n".join(lint_lines),
        "unresolved": "\n".join(unresolved) or "- なし",
        "gate": "\n".join(gate_lines),
        "reviewers": f"{reviewers}。{independence}",
        "limitations": "\n".join(limitations),
    }
    for k, v in values.items():
        tpl = tpl.replace("{{" + k + "}}", v)
    (run / "report.md").write_text(tpl, encoding="utf-8")
    return tpl
