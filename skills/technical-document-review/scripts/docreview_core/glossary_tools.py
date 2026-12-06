"""Generate a human glossary (GLOSSARY.md) and a textlint-rule-prh dictionary
from the single structured glossary (TOML), so the two never drift apart."""
from __future__ import annotations

import json

from .rules import Term

STATUS_JA = {"confirmed": "確定", "provisional": "暫定", "needs-review": "要確認", "example": "例示（未検証）"}
POLICY_JA = {"exact": "厳密（同一文脈なら違反）", "suggest": "提案のみ", "preserve": "原語・表記を保持"}


def export_markdown(terms: list[Term], title: str = "用語集") -> str:
    lines = [f"# {title}", "",
             "<!-- 生成物: 正本は glossary TOML。直接編集せず `docreview.py glossary export` で再生成する。 -->", "",
             "| ID | 原語 | 採用表記 | 概念・適用文脈 | 非推奨表記 | 方針 | 状態 | 根拠・理由 |",
             "|---|---|---|---|---|---|---|---|"]
    for t in sorted(terms, key=lambda t: t.id):
        ev = "; ".join(
            " ".join(x for x in (e.get("title", ""), e.get("locator", ""), e.get("url", ""), e.get("accessed_at", "")) if x)
            for e in t.evidence)
        reason = t.reason + (f"（根拠: {ev}）" if ev else "（根拠未記録）")
        cells = [t.id, t.source or "-", t.preferred, t.context, "、".join(t.variants) or "-",
                 POLICY_JA[t.policy], STATUS_JA.get(t.status, t.status), reason]
        lines.append("| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |")
    lines += ["", "保護対象（識別子・引用等）は glossary TOML の `protected` を参照。"]
    return "\n".join(lines) + "\n"


def export_prh(terms: list[Term], include_suggest: bool = False) -> str:
    """prh is a string->string mapper and cannot see context.

    Only ``exact`` terms are exported by default; ``suggest`` terms need
    contextual judgement and are left to the skill review unless
    ``include_suggest`` is set.
    """
    out = ["# 生成物: 正本は glossary TOML（docreview.py glossary export --format prh）。",
           "# prh は文脈を判定できないため、既定では policy=exact の用語のみ出力する。",
           "version: 1", "rules:"]
    n = 0
    for t in sorted(terms, key=lambda t: t.id):
        if t.policy == "preserve" or (t.policy == "suggest" and not include_suggest) or not t.variants:
            continue
        n += 1
        out.append(f"  - expected: {json.dumps(t.preferred, ensure_ascii=False)}")
        out.append("    patterns:")
        for v in t.variants:
            out.append(f"      - {json.dumps(v, ensure_ascii=False)}")
        if any(v.isascii() for v in t.variants):
            out.append("    options:")
            out.append("      wordBoundary: true")
        out.append(f"    prh: {json.dumps(f'{t.id}: {t.reason}', ensure_ascii=False)}")
    if n == 0:
        out[-1] = "rules: []"
    return "\n".join(out) + "\n"
