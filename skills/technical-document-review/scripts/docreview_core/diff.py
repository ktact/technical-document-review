"""Compare two runs: block matching, revision-regression candidates, carry-over."""
from __future__ import annotations

import difflib
import hashlib
import re
from collections import Counter
from pathlib import Path

from .findings import clean, load_records
from .inventory import load_run
from .util import DocReviewError, write_json, write_jsonl

PROSE = {"paragraph", "heading", "table", "footnote_def", "image"}

CATEGORIES: dict[str, tuple[str, re.Pattern]] = {
    "identifier": ("識別子", re.compile(
        r"`[^`\n]+`|\b[A-Za-z_][A-Za-z0-9_]*(?:_[A-Za-z0-9_]+|[a-z][A-Z][A-Za-z0-9]*)\b|\b[A-Z][A-Z0-9_]{2,}\b")),
    "number": ("数値・単位", re.compile(
        r"0x[0-9A-Fa-f]+|\d+(?:[.,]\d+)?\s*(?:[KMGT]i?B|bytes?|バイト|ビット|bits?|ms|us|µs|ns|秒|ミリ秒|[kMG]?Hz|%|個|回|行|ページ|倍)?")),
    "link": ("リンク・参照", re.compile(r"\]\([^)]+\)|https?://[^\s)]+|\[\^[^\]]+\]")),
    "condition": ("条件・限定", re.compile(
        r"場合|とき|時に|限り|限って|ただし|除き|除いて|以外|のみ|だけ|前提|条件|ならば|なら|\bunless\b|\bonly if\b|\bif\b|\bwhen\b|\bexcept\b")),
    "normative": ("規範性", re.compile(
        r"MUST NOT|MUST|SHALL NOT|SHALL|SHOULD NOT|SHOULD|REQUIRED|RECOMMENDED|\bMAY\b|OPTIONAL|しなければならない|してはならない|"
        r"必須|必ず|べきでない|べき|推奨|してもよい|任意|禁止")),
    "negation": ("否定", re.compile(r"ない|ません|ず(?=[、。])|\bnot\b|\bnever\b|\bno\b")),
    "uncertainty": ("不確実性", re.compile(
        r"可能性|かもしれ|と考えられ|推測|思われ|おそらく|はず|らしい|\bmay be\b|\bmight\b|\blikely\b|\bprobably\b")),
    "quantifier": ("量・範囲", re.compile(
        r"すべて|全て|常に|一部|多く|少なくとも|最大|最小|以上|以下|未満|超え|\balways\b|\ball\b|\bsome\b|\bat least\b|\bat most\b")),
}


def _leaves(inv: list[dict]) -> list[dict]:
    return [b for b in inv if b["leaf"] and b["kind"] not in ("document", "corpus")]


def match_blocks(before_inv: list[dict], after_inv: list[dict]) -> dict:
    bl, al = _leaves(before_inv), _leaves(after_inv)
    bf: dict[str, list[dict]] = {}
    af: dict[str, list[dict]] = {}
    for b in bl:
        bf.setdefault(b["path"], []).append(b)
    for b in al:
        af.setdefault(b["path"], []).append(b)
    unchanged, modified, added, removed = [], [], [], []
    for path in sorted(set(bf) | set(af)):
        xs, ys = bf.get(path, []), af.get(path, [])
        sm = difflib.SequenceMatcher(a=[x["content_hash"] for x in xs], b=[y["content_hash"] for y in ys], autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                unchanged += [(xs[i], ys[j]) for i, j in zip(range(i1, i2), range(j1, j2))]
            elif tag == "delete":
                removed += xs[i1:i2]
            elif tag == "insert":
                added += ys[j1:j2]
            else:
                olds, news = list(xs[i1:i2]), list(ys[j1:j2])
                used = set()
                for o in olds:
                    best, score = None, 0.0
                    for k, nb in enumerate(news):
                        if k in used or nb["kind"] != o["kind"]:
                            continue
                        r = difflib.SequenceMatcher(a=o["text"], b=nb["text"], autojunk=False).ratio()
                        if r > score:
                            best, score = k, r
                    if best is not None and score >= 0.4:
                        used.add(best)
                        modified.append((o, news[best], round(score, 3)))
                    else:
                        removed.append(o)
                added += [nb for k, nb in enumerate(news) if k not in used]
    # moved across files: unique identical content
    moved = []
    by_hash_added: dict[str, list[dict]] = {}
    for a in added:
        by_hash_added.setdefault(a["content_hash"], []).append(a)
    still_removed = []
    for r in removed:
        cands = by_hash_added.get(r["content_hash"], [])
        if len(cands) == 1 and sum(1 for x in removed if x["content_hash"] == r["content_hash"]) == 1:
            moved.append((r, cands[0]))
            added.remove(cands[0])
            by_hash_added[r["content_hash"]] = []
        else:
            still_removed.append(r)
    return {"unchanged": unchanged, "modified": modified, "added": added, "removed": still_removed, "moved": moved}


def _summ(b: dict) -> dict:
    return {"block_id": b["block_id"], "path": b["path"], "lines": [b["start_line"], b["end_line"]], "kind": b["kind"]}


def run_diff(before: Path, after: Path) -> dict:
    bm, binv = load_run(before)
    am, ainv = load_run(after)
    m = match_blocks(binv, ainv)
    return {
        "before_snapshot": bm["snapshot_id"], "after_snapshot": am["snapshot_id"],
        "counts": {k: len(v) for k, v in m.items()},
        "modified": [{"before": _summ(o), "after": _summ(n), "similarity": s} for o, n, s in m["modified"]],
        "added": [_summ(b) for b in m["added"]],
        "removed": [_summ(b) for b in m["removed"]],
        "moved": [{"before": _summ(o), "after": _summ(n)} for o, n in m["moved"]],
        "policy_changed": bm["policy_hash"] != am["policy_hash"],
        "config_changed": bm["config_hash"] != am["config_hash"],
        "glossary_changed": bm["glossary_hash"] != am["glossary_hash"],
    }


def _tokens(text: str, kind: str) -> dict[str, Counter]:
    src = text  # identifiers live in inline code, so prose is not masked here
    out = {}
    for cat, (_, rx) in CATEGORIES.items():
        out[cat] = Counter(m.group(0).strip() for m in rx.finditer(src))
    return out


def _cid(*parts: str) -> str:
    return "R-" + hashlib.sha256("\0".join(parts).encode()).hexdigest()[:12]


def verify_revision(before: Path, after: Path) -> dict:
    bm, binv = load_run(before)
    am, ainv = load_run(after)
    m = match_blocks(binv, ainv)
    cands: list[dict] = []
    for o, n, sim in m["modified"]:
        if o["kind"] in ("code", "diagram", "math"):
            cands.append({"id": _cid(o["block_id"], n["block_id"], "code"), "category": "code",
                          "label": "コード・図・式の変更", "before": _summ(o), "after": _summ(n),
                          "removed": [], "added": [],
                          "message": "コード／図／式が変更された。意図的な編集として扱い、テストやレンダリング確認の要否を記録する。",
                          "before_text": o["text"], "after_text": n["text"]})
            continue
        bt, at = _tokens(o["text"], o["kind"]), _tokens(n["text"], n["kind"])
        for cat, (label, _) in CATEGORIES.items():
            rem = sorted((bt[cat] - at[cat]).elements())
            add = sorted((at[cat] - bt[cat]).elements())
            if not rem and not add:
                continue
            cands.append({"id": _cid(o["block_id"], n["block_id"], cat), "category": cat, "label": label,
                          "before": _summ(o), "after": _summ(n), "removed": rem, "added": add,
                          "message": f"{label}の表現が変化した（削除: {rem or '-'} / 追加: {add or '-'}）。意味・条件・規範性が保たれているか判定する。",
                          "before_text": o["text"], "after_text": n["text"]})
        if o["heading_path"] != n["heading_path"] and o["kind"] != "heading":
            cands.append({"id": _cid(o["block_id"], n["block_id"], "context"), "category": "context", "label": "所属見出し",
                          "before": _summ(o), "after": _summ(n), "removed": o["heading_path"], "added": n["heading_path"],
                          "message": "ブロックの所属する見出しが変化した。文脈の変化で意味が変わらないか確認する。",
                          "before_text": o["text"], "after_text": n["text"]})
    for o in m["removed"]:
        if o["kind"] in PROSE | {"code", "diagram", "math"}:
            cands.append({"id": _cid(o["block_id"], "removed"), "category": "removed", "label": "削除されたブロック",
                          "before": _summ(o), "after": None, "removed": [o["text"][:80]], "added": [],
                          "message": "ブロックが削除された。条件・例外・根拠・定義が失われていないか確認する。",
                          "before_text": o["text"], "after_text": ""})
    for n in m["added"]:
        if n["kind"] in PROSE:
            cands.append({"id": _cid("added", n["block_id"]), "category": "added", "label": "追加されたブロック",
                          "before": None, "after": _summ(n), "removed": [], "added": [n["text"][:80]],
                          "message": "ブロックが追加された。新しい技術的主張なら根拠と承認を記録する（別の変更として報告）。",
                          "before_text": "", "after_text": n["text"]})
    shared_changes = []
    if bm["glossary_hash"] != am["glossary_hash"]:
        shared_changes.append("glossary")
    if bm["policy_hash"] != am["policy_hash"]:
        shared_changes.append("policy")
    result = {
        "before_snapshot": bm["snapshot_id"], "after_snapshot": am["snapshot_id"],
        "before_run": str(before), "counts": {k: len(v) for k, v in m.items()},
        "shared_changes": shared_changes,
        "candidates": cands,
    }
    write_json(after / "revision.json", result)
    return result


def carry_reviews(src: Path, dst: Path) -> dict:
    """Copy still-valid records from an older run into a newer one."""
    sm, sinv = load_run(src)
    dm, dinv = load_run(dst)
    if sm["policy_version"] != dm["policy_version"]:
        raise DocReviewError("policy version differs; reviews cannot be carried over, re-review instead")
    rec = load_records(src)
    if rec.errors:
        raise DocReviewError(f"source run has invalid records ({len(rec.errors)}); run audit on it first")
    key = lambda b: (b["path"] if b["kind"] in ("document", "corpus") else "", b["kind"], b["content_hash"], b["context_hash"])
    dst_by_key: dict[tuple, list[dict]] = {}
    for b in dinv:
        if b["applicability"] != "container":
            dst_by_key.setdefault(key(b), []).append(b)
    mapping: dict[str, str] = {}
    for b in sinv:
        c = dst_by_key.get(key(b), [])
        if len(c) == 1:
            mapping[b["block_id"]] = c[0]["block_id"]
    reviews, findings, claims = [], [], []
    not_carried_findings = []
    tag = sm["snapshot_id"]
    for f in rec.findings.values():
        if all(b in mapping for b in f["block_ids"]):
            nf = clean(f)
            nf["block_ids"] = [mapping[b] for b in f["block_ids"]]
            nf.pop("lint_ids", None)  # lint ids are snapshot specific
            nf["carried_from"] = tag
            findings.append(nf)
        else:
            not_carried_findings.append(f["id"])
    carried_f = {f["id"] for f in findings}
    for c in rec.claims.values():
        if c["block_id"] in mapping:
            nc = clean(c)
            nc["block_id"] = mapping[c["block_id"]]
            nc["carried_from"] = tag
            claims.append(nc)
    carried_c = {c["id"] for c in claims}
    for r in rec.reviews:
        if r["block_id"] not in mapping or r["status"] == "pending":
            continue
        if any(f not in carried_f for f in r["finding_ids"]) or any(c not in carried_c for c in r["claim_ids"]):
            continue
        nb = next(b for b in dinv if b["block_id"] == mapping[r["block_id"]])
        nr = clean(r)
        nr.update({"block_id": nb["block_id"], "content_hash": nb["content_hash"], "context_hash": nb["context_hash"],
                   "carried_from": tag})
        reviews.append(nr)
    evidence = [dict(clean(e), carried_from=tag) for e in rec.evidence.values()]
    write_jsonl(dst / "reviews" / "carried.jsonl", reviews)
    write_jsonl(dst / "findings" / "carried.jsonl", findings)
    write_jsonl(dst / "claims" / "carried.jsonl", claims)
    write_jsonl(dst / "evidence" / "carried.jsonl", evidence)
    return {"from": tag, "to": dm["snapshot_id"], "reviews": len(reviews), "findings": len(findings),
            "claims": len(claims), "evidence": len(evidence), "findings_not_carried": sorted(not_carried_findings)}
