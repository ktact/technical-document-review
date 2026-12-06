#!/usr/bin/env python3
"""Evaluation harness for the technical-document-review skill.

Two modes:

  machine   Run only the deterministic lint on every case and score it
            against the labels (the "machine checks only" baseline).
  score     Score AI review runs.  --runs DIR must contain one run directory
            per case (DIR/E01, DIR/E02, ...) produced by an agent that read
            only tests/evals/cases/<case>/ (never tests/evals/labels/).

Matching is one-to-one: an expected defect is matched by at most one
detection whose block overlaps the labelled lines and whose rule prefix is in
the accepted list, so repeating the same finding cannot inflate recall.
New true problems and differently-worded valid findings must be adjudicated
by a human (they appear as unmatched detections in the output).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "skills" / "technical-document-review" / "scripts"))

import docreview  # noqa: E402

CASES = HERE / "cases"
LABELS = HERE / "labels"


def _jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def _overlap(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] <= b[1] and b[0] <= a[1]


def match(expected: list[dict], detections: list[dict]) -> tuple[list[tuple[dict, dict]], list[dict], list[dict]]:
    """detections: {lines:(s,e), rule:str, document_level:bool, ...}"""
    used: set[int] = set()
    pairs = []
    missed = []
    for e in expected:
        hit = None
        for i, d in enumerate(detections):
            if i in used:
                continue
            if d["rule"].split("-")[0] not in e["rules"]:
                continue
            if e.get("document_level"):
                if d.get("document_level") or True:
                    hit = i
                    break
            elif _overlap(tuple(e["lines"]), d["lines"]):
                hit = i
                break
        if hit is None:
            missed.append(e)
        else:
            used.add(hit)
            pairs.append((e, detections[hit]))
    extra = [d for i, d in enumerate(detections) if i not in used]
    return pairs, missed, extra


def false_positives(label: dict, extra: list[dict]) -> list[dict]:
    """Unmatched detections on lines the label says must not be flagged (or anywhere in a control)."""
    lines = set(label.get("must_not_flag_lines", []))
    out = []
    for d in extra:
        if label["kind"] == "control" or any(d["lines"][0] <= l <= d["lines"][1] for l in lines):
            out.append(d)
    return out


def machine_detections(case: str, work: Path) -> list[dict]:
    src = CASES / case
    root = work / case
    shutil.copytree(src, root)
    run = root / ".docreview" / "run"
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        docreview.main(["inventory", "--root", str(root), "--out", str(run)])
        docreview.main(["lint", "--run", str(run)])
    dets = []
    for r in _jsonl(run / "lint.jsonl"):
        dets.append({"lines": (r["line"], r["line"]), "rule": r["rule_id"], "kind": r["kind"],
                     "check": r["check_id"], "document_level": r["path"] == "(corpus)"})
    return dets


def ai_detections(run: Path) -> list[dict]:
    inv = {b["block_id"]: b for b in _jsonl(run / "inventory.jsonl")}
    dets = []
    for f in sorted(run.glob("findings/*.jsonl")):
        for x in _jsonl(f):
            blocks = [inv[b] for b in x["block_ids"] if b in inv]
            if not blocks:
                continue
            doc = any(b["kind"] in ("document", "corpus") for b in blocks)
            s = min(b["start_line"] for b in blocks)
            e = max(b["end_line"] for b in blocks)
            dets.append({"lines": (s, e), "rule": x["rule_id"], "severity": x["severity"], "id": x["id"],
                         "status": x["status"], "document_level": doc})
    return dets


def score(per_case: dict[str, list[dict]], mode: str) -> dict:
    total_exp = total_hit = crit = crit_hit = 0
    det_total = matched = fp_total = 0
    axes: dict[str, dict] = {}
    rows = []
    for case in sorted(per_case):
        label = json.loads((LABELS / f"{case}.json").read_text(encoding="utf-8"))
        dets = per_case[case]
        pairs, missed, extra = match(label["expected"], dets)
        fps = false_positives(label, extra)
        total_exp += len(label["expected"])
        total_hit += len(pairs)
        crit += sum(1 for e in label["expected"] if e.get("critical"))
        crit_hit += sum(1 for e, _ in pairs if e.get("critical"))
        det_total += len(dets)
        matched += len(pairs)
        fp_total += len(fps)
        for e in label["expected"]:
            ax = e["rules"][0]
            a = axes.setdefault(ax, {"expected": 0, "found": 0})
            a["expected"] += 1
        for e, _ in pairs:
            axes[e["rules"][0]]["found"] += 1
        rows.append({"case": case, "kind": label["kind"], "expected": len(label["expected"]), "matched": len(pairs),
                     "missed": [e["id"] for e in missed], "detections": len(dets), "false_positives": len(fps),
                     "unmatched_for_adjudication": len(extra) - len(fps)})
    return {
        "mode": mode,
        "expected": total_exp, "matched": total_hit,
        "recall": round(total_hit / total_exp, 3) if total_exp else None,
        "critical_expected": crit, "critical_matched": crit_hit,
        "critical_recall": round(crit_hit / crit, 3) if crit else None,
        "detections": det_total,
        "precision_lower_bound": round(matched / det_total, 3) if det_total else None,
        "false_positives_on_protected_lines": fp_total,
        "by_axis": axes,
        "cases": rows,
        "note": "precision is a lower bound: unmatched detections need human adjudication (they may be valid new problems).",
    }


def to_markdown(res: dict) -> str:
    out = [f"## Evaluation ({res['mode']})", "",
           f"- expected defects: {res['expected']}, matched: {res['matched']}, recall: {res['recall']}",
           f"- critical (P1) defects: {res['critical_matched']}/{res['critical_expected']}",
           f"- detections: {res['detections']}, precision (lower bound): {res['precision_lower_bound']}",
           f"- false positives on protected lines / control documents: {res['false_positives_on_protected_lines']}",
           "", "| case | kind | expected | matched | missed | detections | FP | to adjudicate |", "|---|---|---:|---:|---|---:|---:|---:|"]
    for r in res["cases"]:
        out.append(f"| {r['case']} | {r['kind']} | {r['expected']} | {r['matched']} | {', '.join(r['missed']) or '-'} | "
                   f"{r['detections']} | {r['false_positives']} | {r['unmatched_for_adjudication']} |")
    out += ["", res["note"]]
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("machine")
    m.add_argument("--out")
    s = sub.add_parser("score")
    s.add_argument("--runs", required=True)
    s.add_argument("--out")
    args = ap.parse_args(argv)
    cases = sorted(p.name for p in CASES.iterdir() if p.is_dir())
    if args.cmd == "machine":
        with tempfile.TemporaryDirectory() as tmp:
            per = {c: machine_detections(c, Path(tmp)) for c in cases}
        res = score(per, "machine checks only (lint candidates + violations)")
    else:
        runs = Path(args.runs)
        per = {c: ai_detections(runs / c) for c in cases if (runs / c / "inventory.jsonl").exists()}
        missing = sorted(set(cases) - set(per))
        res = score(per, f"AI review runs in {runs}")
        res["cases_without_run"] = missing
    md = to_markdown(res)
    if args.out:
        Path(args.out).write_text(md + "\n```json\n" + json.dumps(res, ensure_ascii=False, indent=2) + "\n```\n", encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
