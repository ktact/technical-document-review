"""Loading and schema-validating the per-batch record files of a run.

Agents write one file per batch (``reviews/B-003.jsonl`` ...).  Nothing is
appended concurrently to a shared file; the files are validated and merged
in memory here, and duplicates across files are reported.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .schema import validate_record
from .util import iter_jsonl

RECORD_DIRS = {
    "reviews": "review",
    "findings": "finding",
    "claims": "claim",
    "evidence": "evidence",
    "revision_checks": "revision_check",
}
ID_FIELD = {"findings": "id", "claims": "id", "evidence": "id", "revision_checks": "candidate_id"}


@dataclass
class Records:
    reviews: list[dict] = field(default_factory=list)
    findings: dict[str, dict] = field(default_factory=dict)
    claims: dict[str, dict] = field(default_factory=dict)
    evidence: dict[str, dict] = field(default_factory=dict)
    revision_checks: dict[str, dict] = field(default_factory=dict)
    errors: list[dict] = field(default_factory=list)
    files: list[str] = field(default_factory=list)


def load_records(run: Path) -> Records:
    rec = Records()
    for d, schema in RECORD_DIRS.items():
        folder = run / d
        if not folder.is_dir():
            continue
        for f in sorted(folder.glob("*.jsonl")):
            if f.name.endswith(".template.jsonl"):
                continue
            rel = f"{d}/{f.name}"
            rec.files.append(rel)
            for no, obj, err in iter_jsonl(f):
                loc = f"{rel}:{no}"
                if err:
                    rec.errors.append({"code": "invalid_json", "where": loc, "message": err})
                    continue
                errs = validate_record(schema, obj)
                if errs:
                    rec.errors.append({"code": "schema", "where": loc, "message": "; ".join(errs)})
                    continue
                obj["_where"] = loc
                if d == "reviews":
                    rec.reviews.append(obj)
                    continue
                key = obj[ID_FIELD[d]]
                target: dict = getattr(rec, d)
                if key in target:
                    if _strip(target[key]) != _strip(obj):
                        rec.errors.append({"code": "duplicate_id", "where": loc,
                                           "message": f"{key} also defined at {target[key]['_where']} with different content"})
                    continue
                target[key] = obj
    return rec


def _strip(o: dict) -> dict:
    return {k: v for k, v in o.items() if k != "_where"}


def clean(o: dict) -> dict:
    return _strip(o)
