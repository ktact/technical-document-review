"""Rule catalog, glossary and the deterministic lint engine.

Every lint result is a *candidate* or a *violation*:

* ``candidate``  - a location worth reading (e.g. a strong claim such as
  "必ず").  It is never a confirmed defect; the agent decides.
* ``violation``  - a condition that is decidable without context (broken
  link, heading level skip, exact glossary policy on prose text ...).

Prose checks run on a masked copy of the block where inline code, URLs,
link destinations, HTML tags and inline math are blanked out, so that
identifiers and URLs are never "corrected".
"""
from __future__ import annotations

import hashlib
import re
import tomllib
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from .config import resolve_relative
from .parser import slugify
from .util import ASSETS_DIR, DocReviewError, match_any

RULES_FILE = ASSETS_DIR / "rules.toml"
BUILTIN_GLOSSARY = ASSETS_DIR / "glossary.toml"

PROSE_KINDS = {"paragraph", "heading", "table", "footnote_def", "image"}


# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------
@dataclass
class Check:
    id: str
    rule_id: str
    type: str
    kind: str
    message: str
    severity: str
    pattern: re.Pattern | None = None
    not_pattern: re.Pattern | None = None
    block_kinds: tuple[str, ...] = ("paragraph",)
    min_count: int = 1
    tests: list[dict] = field(default_factory=list)


@dataclass
class Catalog:
    version: str
    rules: dict[str, dict]
    checks: list[Check]

    def rule_exists(self, rule_id: str) -> bool:
        return rule_id in self.rules


def load_catalog(path: Path = RULES_FILE) -> Catalog:
    with path.open("rb") as f:
        data = tomllib.load(f)
    rules: dict[str, dict] = {}
    checks: list[Check] = []
    required = ("id", "axis", "title", "purpose", "applicability", "criteria", "positive_examples",
                "negative_examples", "exceptions", "severity_default", "automation")
    for r in data.get("rule", []):
        missing = [k for k in required if k not in r]
        if missing:
            raise DocReviewError(f"rules.toml: rule {r.get('id')} misses {missing}")
        if r["id"] in rules:
            raise DocReviewError(f"rules.toml: duplicate rule id {r['id']}")
        rules[r["id"]] = r
        for c in r.get("check", []):
            pat = c.get("pattern")
            try:
                checks.append(Check(
                    id=c["id"], rule_id=r["id"], type=c.get("type", "regex"), kind=c.get("kind", "candidate"),
                    message=c["message"], severity=c.get("severity", r["severity_default"]),
                    pattern=re.compile(pat, re.M) if pat else None,
                    not_pattern=re.compile(c["not_pattern"]) if c.get("not_pattern") else None,
                    block_kinds=tuple(c.get("block_kinds", ["paragraph"])),
                    min_count=int(c.get("min_count", 1)),
                    tests=c.get("test", []),
                ))
            except re.error as e:
                raise DocReviewError(f"rules.toml: bad regex in {c.get('id')}: {e}")
    return Catalog(version=data["version"], rules=rules, checks=checks)


# ---------------------------------------------------------------------------
# Glossary
# ---------------------------------------------------------------------------
@dataclass
class Term:
    id: str
    preferred: str
    variants: list[str]
    policy: str
    context: str
    reason: str
    status: str
    source: str = ""
    protected: list[str] = field(default_factory=list)
    evidence: list[dict] = field(default_factory=list)
    origin: str = "builtin"
    unknown_keys: list[str] = field(default_factory=list)


GLOSSARY_POLICIES = ("exact", "suggest", "preserve")
GLOSSARY_STATUSES = ("confirmed", "provisional", "needs-review", "example")
GLOSSARY_TERM_KEYS = {"id", "source", "preferred", "variants", "context", "policy", "status", "reason",
                      "protected", "evidence"}
GLOSSARY_EVIDENCE_KEYS = {"title", "locator", "url", "accessed_at", "note"}


def _evidence_entry(e) -> tuple[dict, list[str]]:
    """TOML dates (accessed_at = 2026-12-06) become ISO strings; unknown keys are reported."""
    if not isinstance(e, dict):
        return {"title": str(e)}, ["evidence entry is not a table"]
    out = {k: (v.isoformat() if hasattr(v, "isoformat") else str(v)) for k, v in e.items()}
    return out, [f"evidence.{k}" for k in e if k not in GLOSSARY_EVIDENCE_KEYS]


def _load_glossary_file(path: Path, origin: str) -> tuple[list[Term], list[str]]:
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        raise DocReviewError(f"glossary not found: {path}")
    except tomllib.TOMLDecodeError as e:
        raise DocReviewError(f"invalid TOML in glossary {path}: {e}")
    terms = []
    for t in data.get("term", []):
        for req in ("id", "preferred", "policy", "context", "reason"):
            if not t.get(req):
                raise DocReviewError(f"{path}: term {t.get('id')!r} misses {req}")
        if t["policy"] not in GLOSSARY_POLICIES:
            raise DocReviewError(f"{path}: term {t['id']}: policy must be one of {GLOSSARY_POLICIES}")
        status = t.get("status", "provisional")
        if status not in GLOSSARY_STATUSES:
            raise DocReviewError(f"{path}: term {t['id']}: status must be one of {GLOSSARY_STATUSES}")
        evidence, unknown = [], [k for k in t if k not in GLOSSARY_TERM_KEYS]
        for e in t.get("evidence", []):
            entry, bad = _evidence_entry(e)
            evidence.append(entry)
            unknown += bad
        terms.append(Term(id=t["id"], preferred=t["preferred"], variants=list(t.get("variants", [])),
                          policy=t["policy"], context=t["context"], reason=t["reason"], status=status,
                          source=t.get("source", ""), protected=list(t.get("protected", [])),
                          evidence=evidence, origin=origin, unknown_keys=unknown))
    return terms, list(data.get("disable_builtin", []))


def load_glossary(cfg: dict, root: Path) -> list[Term]:
    terms: dict[str, Term] = {}
    disabled: list[str] = []
    project_terms: list[Term] = []
    if cfg["style"].get("term_policy"):
        path = resolve_relative(cfg, cfg["style"]["term_policy"], root)
        project_terms, disabled = _load_glossary_file(path, "project")
    if cfg["style"].get("use_builtin_glossary", True):
        for t in _load_glossary_file(BUILTIN_GLOSSARY, "builtin")[0]:
            if t.id not in disabled:
                terms[t.id] = t
    for t in project_terms:
        terms[t.id] = t  # project entry overrides the builtin with the same id
    return list(terms.values())


def check_glossary(terms: list[Term]) -> list[dict]:
    """Structural problems of the glossary itself (TERM-004)."""
    problems = []
    seen_pref: dict[str, str] = {}
    variant_owner: dict[str, str] = {}
    for t in terms:
        for k in t.unknown_keys:
            problems.append({"term": t.id, "level": "warning",
                             "message": f"unknown key {k!r} is ignored (not used by lint or export); "
                                        "move the information to context or reason"})
        if t.preferred in seen_pref and seen_pref[t.preferred] != t.id:
            problems.append({"term": t.id, "level": "warning",
                             "message": f"preferred form {t.preferred!r} also used by {seen_pref[t.preferred]} (same notation for different concepts?)"})
        seen_pref[t.preferred] = t.id
        for v in t.variants:
            if v == t.preferred:
                problems.append({"term": t.id, "level": "error", "message": f"variant equals preferred: {v!r}"})
            if v in variant_owner and variant_owner[v] != t.id:
                problems.append({"term": t.id, "level": "warning",
                                 "message": f"variant {v!r} also listed by {variant_owner[v]}; context must disambiguate"})
            variant_owner[v] = t.id
        if t.status == "confirmed" and not t.evidence:
            problems.append({"term": t.id, "level": "warning",
                             "message": "status=confirmed without evidence; record source, locator and reason (TERM-004)"})
        if t.policy == "exact" and t.status != "confirmed":
            problems.append({"term": t.id, "level": "warning",
                             "message": "policy=exact on a non-confirmed term produces deterministic errors from an unconfirmed decision"})
    for t in terms:
        for v in t.variants:
            if v in seen_pref and seen_pref[v] != t.id:
                problems.append({"term": t.id, "level": "warning",
                                 "message": f"variant {v!r} is the preferred form of {seen_pref[v]}"})
    return problems


# ---------------------------------------------------------------------------
# Masking
# ---------------------------------------------------------------------------
_MASKS = [
    re.compile(r"(`+)(?:(?!\1).)+?\1"),  # inline code
    re.compile(r"<https?://[^>\s]+>"),  # autolink
    re.compile(r"https?://[^\s)<>\]]+"),  # bare URL
    re.compile(r"(?<=\]\()[^)]*(?=\))"),  # link / image destination
    re.compile(r"(?<=\])\[[^\]]*\]"),  # reference label
    re.compile(r"\[\^[^\]]+\]"),  # footnote reference
    re.compile(r"</?[A-Za-z][^>\n]*>"),  # inline HTML tag
    re.compile(r"(?<![\\$])\$(?!\s)[^$\n]+?(?<!\s)\$(?!\d)"),  # inline math
    re.compile(r"\{#[^}]*\}"),  # heading attribute
]


def mask_prose(text: str) -> str:
    """Blank protected spans while keeping length and newlines."""
    chars = list(text)
    for rx in _MASKS:
        for m in rx.finditer(text):
            for i in range(m.start(), m.end()):
                if chars[i] != "\n":
                    chars[i] = " "
    return "".join(chars)


def in_kagikakko(text: str, pos: int) -> bool:
    """True if ``pos`` is inside 「」 or 『』 (mention rather than use)."""
    depth = 0
    for ch in text[:pos]:
        if ch in "「『":
            depth += 1
        elif ch in "」』" and depth:
            depth -= 1
    return depth > 0


# ---------------------------------------------------------------------------
# Lint engine
# ---------------------------------------------------------------------------
@dataclass
class LintContext:
    root: Path
    cfg: dict
    catalog: Catalog
    terms: list[Term]
    inventory: list[dict]
    file_lines: dict[str, list[str]]  # path -> lines without EOL
    skill_dirs: list = field(default_factory=list)  # where this skill is installed (to find companions)


def _lint_id(check_id: str, bid: str, offset: int, extra: str = "") -> str:
    return "L-" + hashlib.sha256(f"{check_id}\0{bid}\0{offset}\0{extra}".encode()).hexdigest()[:12]


def _pos(start_line: int, text: str, offset: int) -> tuple[int, int]:
    line = start_line + text.count("\n", 0, offset)
    col = offset - (text.rfind("\n", 0, offset) + 1) + 1
    return line, col


def _result(check_id, rule_id, kind, severity, block, text, offset, match, message, extra=None) -> dict:
    line, col = _pos(block["start_line"], text, offset) if text is not None else (block["start_line"], 1)
    r = {
        "id": _lint_id(check_id, block["block_id"], offset, match),
        "check_id": check_id, "rule_id": rule_id, "kind": kind, "severity": severity,
        "block_id": block["block_id"], "path": block["path"], "line": line, "column": col,
        "match": match, "message": message, "source": "lint",
    }
    if extra:
        r.update(extra)
    return r


def block_source(ctx: LintContext, block: dict) -> str:
    lines = ctx.file_lines[block["path"]]
    return "\n".join(lines[block["start_line"] - 1:block["end_line"]])


def _protected(block: dict, cfg: dict) -> bool:
    return bool(block.get("in_quote") and cfg["style"].get("protect_blockquotes", True))


def run_lint(ctx: LintContext) -> tuple[list[dict], dict]:
    disabled = set(ctx.cfg["lint"]["disable"])
    results: list[dict] = []
    leaves = [b for b in ctx.inventory if b["kind"] not in ("document", "corpus") and b.get("leaf", True)]
    for b in leaves:
        if b["kind"] not in PROSE_KINDS and b["kind"] != "unsupported":
            continue
        src = block_source(ctx, b)
        masked = mask_prose(src)
        if b["kind"] == "image":
            masked = re.sub(r"!\[", "  ", masked)
        protected = _protected(b, ctx.cfg)
        for chk in ctx.catalog.checks:
            if chk.type != "regex" or chk.id in disabled or b["kind"] not in chk.block_kinds:
                continue
            if protected and chk.rule_id.split("-")[0] in ("TXT", "TERM", "SENT"):
                continue
            matches = [m for m in chk.pattern.finditer(masked)
                       if not (chk.not_pattern and chk.not_pattern.search(_around(masked, m)))]
            if len(matches) < chk.min_count:
                continue
            if chk.min_count > 1:
                m = matches[0]
                results.append(_result(chk.id, chk.rule_id, chk.kind, chk.severity, b, src, m.start(),
                                       " / ".join(x.group(0) for x in matches), chk.message,
                                       {"count": len(matches)}))
            else:
                for m in matches:
                    results.append(_result(chk.id, chk.rule_id, chk.kind, chk.severity, b, src, m.start(),
                                           m.group(0), chk.message))
        if not protected:
            results.extend(_glossary_block(ctx, b, src, masked, disabled))
            results.extend(_sentence_checks(ctx, b, src, masked, disabled))
    results.extend(_structure_checks(ctx, disabled))
    results.extend(_style_file_checks(ctx, disabled))
    results.extend(_corpus_term_consistency(ctx, results, disabled))
    from .companions import run_textlint, run_yomiyasu
    prot = lambda b: _protected(b, ctx.cfg)  # noqa: E731
    ext, companion_status = run_yomiyasu(ctx, ctx.skill_dirs, _result, block_source, mask_prose, prot)
    ext2, textlint_status = run_textlint(ctx, _result, block_source, mask_prose, prot)
    results.extend(r for r in ext + ext2 if r["check_id"] not in disabled and r["rule_id"] not in disabled)
    results, suppressed, expired = _apply_exceptions(ctx.cfg, results)
    # stable order and de-duplication
    uniq: dict[str, dict] = {}
    for r in results:
        uniq.setdefault(r["id"], r)
    results = sorted(uniq.values(), key=lambda r: (r["path"], r["line"], r["column"], r["check_id"]))
    summary = {
        "candidates": sum(1 for r in results if r["kind"] == "candidate"),
        "violations": sum(1 for r in results if r["kind"] == "violation"),
        "suppressed": suppressed,
        "expired_exceptions": expired,
        "disabled_checks": sorted(disabled),
        "by_check": {},
        "companions": {"yomiyasu": companion_status, "textlint": textlint_status},
    }
    for r in results:
        summary["by_check"][r["check_id"]] = summary["by_check"].get(r["check_id"], 0) + 1
    return results, summary


def _around(text: str, m: re.Match, width: int = 12) -> str:
    return text[max(0, m.start() - width):m.end() + width]


def _term_regex(s: str) -> re.Pattern:
    esc = re.escape(s)
    if s.isascii():
        return re.compile(r"(?<![A-Za-z0-9_])" + esc + r"(?![A-Za-z0-9_])")
    return re.compile(esc)


def _glossary_block(ctx, b, src, masked, disabled) -> list[dict]:
    out = []
    if "TERM-001/glossary" in disabled:
        return out
    for t in ctx.terms:
        # spans of protected strings (identifiers etc.) in which a match is ignored
        spans = [(pm.start(), pm.end()) for p in t.protected for pm in re.finditer(re.escape(p), src)]
        for v in t.variants:
            for m in _term_regex(v).finditer(masked):
                if any(s <= m.start() and m.end() <= e for s, e in spans):
                    continue
                quoted = in_kagikakko(masked, m.start())
                kind = "violation" if (t.policy == "exact" and not quoted) else "candidate"
                msg = (f"用語 {t.id}: 「{v}」は採用表記「{t.preferred}」の変種として登録されている"
                       f"（policy={t.policy}, status={t.status}）。適用文脈: {t.context}。"
                       + ("「」内のため言及（引用）の可能性がある。" if quoted else "")
                       + "同じ概念か文脈で確認すること。")
                out.append(_result("TERM-001/glossary", "TERM-001", kind, "P3", b, src, m.start(), v, msg,
                                   {"term_id": t.id, "preferred": t.preferred, "term_policy": t.policy}))
    return out


_SENT_SPLIT = re.compile(r"[^。！？!?\n]+[。！？!?]?")


def _sentence_checks(ctx, b, src, masked, disabled) -> list[dict]:
    out = []
    limit = ctx.cfg["style"].get("max_sentence_chars", 0)
    if b["kind"] != "paragraph":
        return out
    joined = masked.replace("\n", "")  # Japanese lines wrap without spaces
    if limit and "TXT-004/long-sentence" not in disabled:
        offset_map = [i for i, ch in enumerate(masked) if ch != "\n"]
        for m in _SENT_SPLIT.finditer(joined):
            s = re.sub(r" {2,}", " ", m.group(0).strip())  # masked URLs/link targets are not read text
            if len(s) > limit:
                off = offset_map[m.start()] if m.start() < len(offset_map) else 0
                out.append(_result("TXT-004/long-sentence", "TXT-004", "candidate", "P4", b, src, off,
                                   s[:30] + "…", f"文が{len(s)}文字ある（上限 {limit}）。"
                                   "主体・条件・結論を分けると読みやすくなるか確認する。"))
    return out


_DESU = re.compile(r"(です|ます|でした|ました|ません|でしょう|ください)[。！？]")
# "した" must not match inside "ました" / "でした" (です・ます調), nor "ない" inside "ません" forms.
_DEARU = re.compile(r"(である|のだ|ではない|ならない|できる|できない|された|される|(?<![まで])した|しない|する|だ|ない)[。！？]")


def _style_file_checks(ctx: LintContext, disabled: set) -> list[dict]:
    out = []
    if "TXT-002/voice" in disabled:
        return out
    voice = ctx.cfg["style"]["voice"]
    # Bullets are often written in plain form inside a です・ます document; they are checked
    # only when style.list_voice = "same".
    check_lists = ctx.cfg["style"].get("list_voice", "independent") == "same"
    kind_of = {b["block_id"]: b["kind"] for b in ctx.inventory}
    parent_of = {b["block_id"]: b.get("parent_id") for b in ctx.inventory}

    def in_list(b: dict) -> bool:
        p = b.get("parent_id")
        while p:
            if kind_of.get(p) == "list_item":
                return True
            p = parent_of.get(p)
        return False

    by_file: dict[str, list[dict]] = {}
    for b in ctx.inventory:
        if b["kind"] == "paragraph" and not _protected(b, ctx.cfg) and (check_lists or not in_list(b)):
            by_file.setdefault(b["path"], []).append(b)
    for path, blocks in by_file.items():
        desu_hits, dearu_hits = [], []
        for b in blocks:
            src = block_source(ctx, b)
            masked = mask_prose(src)
            desu_hits += [(b, src, m) for m in _DESU.finditer(masked)]
            dearu_hits += [(b, src, m) for m in _DEARU.finditer(masked)]
        target = None
        if voice == "desu-masu":
            target = dearu_hits
            expected = "です・ます調"
        elif voice == "dearu":
            target = desu_hits
            expected = "である調"
        elif desu_hits and dearu_hits:
            minority = dearu_hits if len(dearu_hits) < len(desu_hits) else desu_hits
            if len(minority) >= 2:
                target = minority
                expected = "多数派の文体"
        for b, src, m in target or []:
            out.append(_result("TXT-002/voice", "TXT-002", "candidate", "P3", b, src, m.start(), m.group(0),
                               f"文体が{expected}と混在している可能性がある。引用・意図的な口調か確認する。"))
    return out


# --- structure ---------------------------------------------------------------
_LINK = re.compile(r"(!?)\[((?:[^\[\]]|\[[^\]]*\])*)\]\(\s*<?([^)\s>]*)>?(?:\s+\"[^\"]*\")?\s*\)")
_REFDEF = re.compile(r"^ {0,3}\[(?!\^)([^\]]+)\]:\s*<?(\S+?)>?(?:\s|$)", re.M)
_HTML_ID = re.compile(r"\bid\s*=\s*[\"']([^\"']+)[\"']")
_ATTR_ID = re.compile(r"\{#([A-Za-z0-9_:.-]+)[^}]*\}\s*$")


def anchors_for(ctx: LintContext, path: str) -> set[str]:
    anchors: set[str] = set()
    counts: dict[str, int] = {}
    for b in ctx.inventory:
        if b["path"] != path:
            continue
        if b["kind"] == "heading":
            text = b["text"]
            m = _ATTR_ID.search(text)
            if m:
                anchors.add(m.group(1))
                text = text[:m.start()].strip()
            slug = slugify(text)
            n = counts.get(slug, 0)
            anchors.add(slug if n == 0 else f"{slug}-{n}")
            counts[slug] = n + 1
        if b["kind"] in ("html", "paragraph"):
            anchors.update(_HTML_ID.findall(block_source(ctx, b)))
    return anchors


def _structure_checks(ctx: LintContext, disabled: set) -> list[dict]:
    out: list[dict] = []
    paths = sorted({b["path"] for b in ctx.inventory if b["kind"] not in ("corpus",)})
    in_scope = set(paths)
    anchor_cache: dict[str, set[str]] = {}

    def anchors(p: str) -> set[str]:
        if p not in anchor_cache:
            anchor_cache[p] = anchors_for(ctx, p)
        return anchor_cache[p]

    for path in paths:
        blocks = [b for b in ctx.inventory if b["path"] == path and b["kind"] not in ("document", "corpus")]
        prev_level = 0
        seen_slugs: dict[str, dict] = {}
        for b in blocks:
            src = block_source(ctx, b)
            for issue in b.get("issues", []):
                if "TXT-005/unclosed" not in disabled:
                    out.append(_result("TXT-005/unclosed", "TXT-005", "violation", "P2", b, src, 0, issue,
                                       f"構文が閉じていない（{issue}）。以降のブロック境界が誤っている可能性がある。"))
            if b["kind"] == "heading":
                lvl = b["level"]
                if prev_level and lvl > prev_level + 1 and "STRUCT-003/level-skip" not in disabled:
                    out.append(_result("STRUCT-003/level-skip", "STRUCT-003", "violation", "P3", b, src, 0,
                                       b["text"], f"見出しレベルが H{prev_level} から H{lvl} に飛んでいる。"))
                prev_level = lvl
                if not b["text"].strip() and "STRUCT-003/empty-heading" not in disabled:
                    out.append(_result("STRUCT-003/empty-heading", "STRUCT-003", "violation", "P3", b, src, 0,
                                       "", "見出しが空である。"))
                slug = slugify(_ATTR_ID.sub("", b["text"]).strip())
                if slug in seen_slugs and "STRUCT-003/duplicate-heading" not in disabled:
                    out.append(_result("STRUCT-003/duplicate-heading", "STRUCT-003", "candidate", "P4", b, src, 0,
                                       b["text"], f"同じファイル内に同じ見出し（行 {seen_slugs[slug]['start_line']}）がある。"
                                       "自動採番アンカー（-1 等）への依存や検索性を確認する。"))
                seen_slugs.setdefault(slug, b)
            if b["kind"] == "table" and "FIG-004/table-columns" not in disabled:
                rows = [r for r in src.split("\n") if r.strip()]

                def ncols(r: str) -> int:
                    r = re.sub(r"`[^`]*`", "x", r.replace("\\|", "x")).strip()
                    if r.startswith("|"):
                        r = r[1:]
                    if r.endswith("|"):
                        r = r[:-1]
                    return r.count("|") + 1

                if rows:
                    header = ncols(rows[0])
                    for k, r in enumerate(rows[1:], 1):
                        if ncols(r) != header:
                            off = sum(len(x) + 1 for x in src.split("\n")[:k])
                            out.append(_result("FIG-004/table-columns", "FIG-004", "violation", "P3", b, src, off,
                                               r.strip()[:40], f"表の列数がヘッダ（{header}列）と一致しない（{ncols(r)}列）。"))
            if b["kind"] == "include" and "STRUCT-007/include-missing" not in disabled:
                target = (b.get("include") or {}).get("resolved")
                if target is None or not (ctx.root / target).exists():
                    out.append(_result("STRUCT-007/include-missing", "STRUCT-007", "violation", "P2", b, src, 0,
                                       b["text"], "mdBook の include 先が存在しない、またはルート外を参照している。"))
            if b["kind"] in PROSE_KINDS and not b.get("in_code"):
                masked_code = re.sub(r"(`+)(?:(?!\1).)+?\1", lambda m: " " * len(m.group(0)), src)
                links = [(m.group(1), m.group(2), m.group(3), m.start()) for m in _LINK.finditer(masked_code)]
                links += [("", "ref", m.group(2), m.start()) for m in _REFDEF.finditer(masked_code)]
                for bang, label, dest, off in links:
                    if not bang and not label.strip() and "STRUCT-006/empty-link-label" not in disabled:
                        out.append(_result("STRUCT-006/empty-link-label", "STRUCT-006", "violation", "P3", b, src,
                                           off, dest, "リンクのラベルが空である。"))
                    if bang and not label.strip() and "FIG-006/image-alt" not in disabled:
                        out.append(_result("FIG-006/image-alt", "FIG-006", "candidate", "P4", b, src, off, dest,
                                           "画像に代替テキストがない。"))
                    problem = _check_link(ctx, path, dest, in_scope, anchors)
                    if problem and "STRUCT-005/broken-link" not in disabled:
                        out.append(_result("STRUCT-005/broken-link", "STRUCT-005", "violation", "P2", b, src, off,
                                           dest, problem))
            if b["kind"] == "link_definition":
                for m in _REFDEF.finditer(src):
                    problem = _check_link(ctx, path, m.group(2), in_scope, anchors)
                    if problem and "STRUCT-005/broken-link" not in disabled:
                        out.append(_result("STRUCT-005/broken-link", "STRUCT-005", "violation", "P2", b, src,
                                           m.start(), m.group(2), problem))
            if b["kind"] == "unsupported":
                out.append(_result("TXT-005/unsupported", "TXT-005", "candidate", "P3", b, src, 0, b["kind"],
                                   "解析できない構文。精読対象として扱い、必要ならパーサの対応を検討する。"))
    return out


def _check_link(ctx: LintContext, path: str, dest: str, in_scope: set[str], anchors) -> str | None:
    if not dest or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", dest) or dest.startswith("//"):
        return None  # external links are not checked offline
    target, _, frag = dest.partition("#")
    from urllib.parse import unquote
    target = unquote(target)
    frag = unquote(frag)
    if not target:
        if frag and frag not in anchors(path):
            return f"同じファイル内のアンカー #{frag} が見つからない。"
        return None
    base = PurePosixPath(path).parent
    rel = PurePosixPath(*(base / target).parts) if not target.startswith("/") else PurePosixPath(target.lstrip("/"))
    parts: list[str] = []
    for part in rel.parts:
        if part == "..":
            if not parts:
                return f"リンク先 {dest} がルート外を指している。"
            parts.pop()
        elif part != ".":
            parts.append(part)
    norm = "/".join(parts)
    candidates = [norm]
    if norm.endswith(".html"):
        candidates.append(norm[:-5] + ".md")  # mdBook renders .md as .html
    if norm.endswith("/") or norm == "":
        candidates += [norm + "index.md", norm + "README.md"]
    found = next((c for c in candidates if (ctx.root / c).exists()), None)
    if not found:
        return f"リンク先 {dest} が存在しない。"
    if frag and found.endswith(".md"):
        if found in in_scope:
            if frag not in anchors(found):
                return f"リンク先 {found} にアンカー #{frag} が見つからない。"
    return None


def _corpus_term_consistency(ctx: LintContext, results: list[dict], disabled: set) -> list[dict]:
    """TERM-002: preferred and variant forms of one concept both used in the corpus."""
    if "TERM-002/corpus-mix" in disabled:
        return []
    corpus = next((b for b in ctx.inventory if b["kind"] == "corpus"), None)
    if corpus is None:
        return []
    variant_hits: dict[str, list[dict]] = {}
    for r in results:
        if r["check_id"] == "TERM-001/glossary":
            variant_hits.setdefault(r["term_id"], []).append(r)
    out = []
    for t in ctx.terms:
        hits = variant_hits.get(t.id, [])
        if not hits:
            continue
        rx = _term_regex(t.preferred)
        pref_locs = []
        for b in ctx.inventory:
            if b["kind"] in PROSE_KINDS and not _protected(b, ctx.cfg):
                masked = mask_prose(block_source(ctx, b))
                if rx.search(masked):
                    pref_locs.append(f"{b['path']}:{b['start_line']}")
        forms = sorted({h["match"] for h in hits})
        if pref_locs or len(forms) > 1:
            files = sorted({h["path"] for h in hits} | {p.split(":")[0] for p in pref_locs})
            msg = (f"概念 {t.id} に複数の表記が使われている: 採用表記「{t.preferred}」{len(pref_locs)}箇所、"
                   f"変種 {', '.join(forms)} {len(hits)}箇所（{len(files)}ファイル）。"
                   "同一概念か、意図的な区別（引用・識別子・別概念）かを確認する。")
            r = _result("TERM-002/corpus-mix", "TERM-002", "candidate", "P3", corpus, None, 0, t.id, msg,
                        {"term_id": t.id, "locations": [f"{h['path']}:{h['line']}" for h in hits] + pref_locs})
            r["path"] = "(corpus)"
            out.append(r)
    return out


def _apply_exceptions(cfg: dict, results: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    today = date.today().isoformat()
    kept, suppressed, expired = [], [], []
    active = []
    for i, ex in enumerate(cfg.get("exception", [])):
        if ex.get("expires") and str(ex["expires"]) < today:
            expired.append({"index": i, **{k: str(v) for k, v in ex.items()}})
            continue
        active.append((i, ex))
    for r in results:
        hit = None
        for i, ex in active:
            if ex["rule_id"] not in (r["rule_id"], r["check_id"]):
                continue
            if ex.get("paths") and not match_any(r["path"], ex["paths"]):
                continue
            if ex.get("match") and ex["match"] != r["match"]:
                continue
            hit = i
            break
        if hit is None:
            kept.append(r)
        else:
            suppressed.append({"lint_id": r["id"], "check_id": r["check_id"], "path": r["path"],
                               "line": r["line"], "exception_index": hit})
    return kept, suppressed, expired


def run_check_tests(catalog: Catalog) -> list[str]:
    """Run the positive/negative examples embedded in rules.toml."""
    failures = []
    for chk in catalog.checks:
        if chk.type != "regex":
            continue
        for t in chk.tests:
            masked = mask_prose(t["text"])
            matches = [m for m in chk.pattern.finditer(masked)
                       if not (chk.not_pattern and chk.not_pattern.search(_around(masked, m)))]
            got = 1 if len(matches) >= chk.min_count else 0
            if got != t["expect"]:
                failures.append(f"{chk.id}: expected {t['expect']} got {got} for {t['text']!r}")
    return failures


def normalize_ws(s: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s))
