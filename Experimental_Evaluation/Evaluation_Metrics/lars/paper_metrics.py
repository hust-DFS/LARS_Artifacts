"""Evaluate both incident predictions against their reference labels (§6.1–6.2).

Optional ratings JSONL uses id, reviewer, root_cause and remediation. For E1,
E2 and E3 each score has completeness, consistency and evidence_validity (0–100).
Use root_cause_ordinal and remediation_ordinal for agreement on a shared scale.
GPT-5.5 scores are percentages. Missing ratings remain null. Use --judge-same-model
to evaluate the two saved diagnoses in fresh calls to their original model.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from itertools import combinations
from pathlib import Path

from Deployment.Offline_Setup.System_Analysis.lars.lcdr import COMPONENT_TO_LAYER
from Deployment.Online_Diagnosis.lars.paper_cases import CASE_IDS, _logs, _read_at, load_reference
from Deployment.Online_Diagnosis.lars.tokenhub import ModelError, TokenHub

EXPERTS = ("E1", "E2", "E3")
JUDGE = "GPT-5.5"
WEIGHTS = {"completeness": 30, "consistency": 30, "evidence_validity": 40}
FIELDS = {"root_cause": ("HEvalR", "LLMR"), "remediation": ("HEvalA", "LLMA")}


def _component(value):
    if not isinstance(value, str) or not re.fullmatch(r"C[0-9]{1,2}", value):
        raise ValueError("Expected an LCDR component ID")
    code = f"C{int(value[1:])}"
    if code not in COMPONENT_TO_LAYER:
        raise ValueError("Unknown LCDR component")
    return code


def _rows(path):
    for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict) or row.get("id") not in CASE_IDS:
            raise ValueError(f"Invalid record or unexpected case ID at line {n}")
        yield row


def _load_run(run_dir):
    rows = list(_rows(run_dir / "predictions.jsonl"))
    if sorted(row["id"] for row in rows) != list(CASE_IDS):
        raise ValueError("Both case IDs 1 and 2 must occur exactly once")
    result = {}
    for row in rows:
        if not all(isinstance(row.get(k), list) for k in ("modules", "evidence", "errors")):
            raise ValueError("Expected module, evidence and error lists")
        if not all(isinstance(row.get(k), str) for k in ("root_cause", "resolution")):
            raise ValueError("Expected root cause and resolution fields")
        confidence = row.get("confidence")
        if type(confidence) not in (int, float) or not 0 <= confidence <= 1:
            raise ValueError("Missing or invalid confidence")
        result[row["id"]] = {_component(value) for value in row["modules"]}
    return result


def _reference(cases_dir, key):
    ref = load_reference(cases_dir, key)
    if not ref["remediation"] or not ref["root_cause"]:
        raise ValueError(f"Incomplete reference for case {key}")
    match = re.match(r"^\s*(C[0-9]{1,2})\s*\([^)\n]+\)\s*:", ref["root_cause"])
    if not match:
        raise ValueError(f"Missing primary component heading for case {key}")
    provisional = bool(re.search(
        r"\bsuspected\b|\bunconfirmed\b|\bpossible mechanism\b|\bdoes not establish\b",
        ref["root_cause"], re.I,
    ))
    return _component(match[1]), provisional


def micro_localization(gold, predicted):
    """Equation (1). Count sets per ID, including empty predictions."""
    if gold.keys() != predicted.keys():
        raise ValueError("Reference and prediction IDs differ")
    truth = sum(len(set(x)) for x in gold.values())
    proposed = sum(len(set(x)) for x in predicted.values())
    tp = sum(len(set(gold[k]) & set(predicted[k])) for k in gold)
    return {
        "case_count": len(gold), "tp": tp, "fp": proposed - tp, "fn": truth - tp,
        "Ploc": tp / proposed if proposed else None,
        "Rloc": tp / truth if truth else None,
        "F1loc": 2 * tp / (proposed + truth) if proposed + truth else None,
    }


def _percentage(value):
    if value is not None and (type(value) not in (int, float) or not 0 <= value <= 100):
        raise ValueError("Expected a percentage between 0 and 100")
    return value


def _weighted_score(scores):
    if scores is None:
        return None
    if not isinstance(scores, dict) or scores.keys() - WEIGHTS.keys():
        raise ValueError("Expected completeness, consistency and evidence_validity")
    values = [_percentage(scores.get(k)) for k in WEIGHTS]
    if None in values:
        return None
    return math.fsum(v * w for v, w in zip(values, WEIGHTS.values())) / 100


def _mean_complete(values):
    return math.fsum(values) / len(values) if values and None not in values else None


def quadratic_kappa(pairs):
    """Observed vs independent squared ordinal distance, with shared scale."""
    n = len(pairs)
    if n < 2:
        return None
    observed = n * sum((a - b) ** 2 for a, b in pairs)
    expected = sum((a - b) ** 2 for a, _ in pairs for _, b in pairs)
    return 1 - observed / expected if expected else None


def _text_scores(path):
    scores, grades = {}, {}
    if path is not None:
        for row in _rows(path):
            key, reviewer = row["id"], row.get("reviewer")
            if reviewer not in (*EXPERTS, JUDGE) or (key, reviewer) in scores:
                raise ValueError("Unknown or duplicate reviewer for this case")
            scores[key, reviewer] = {}
            scorer = _percentage if reviewer == JUDGE else _weighted_score
            for field in FIELDS:
                scores[key, reviewer][field] = scorer(row.get(field))
                grade = row.get(field + "_ordinal")
                if grade is not None:
                    if reviewer == JUDGE or type(grade) is not int or grade < 0:
                        raise ValueError("Expert ordinal grades must be nonnegative integers")
                    grades[key, reviewer, field] = grade
    per_case = {key: {} for key in CASE_IDS}
    agreement, aggregate = {}, {}
    for field, (human, model) in FIELDS.items():
        for key in CASE_IDS:
            values = [scores.get((key, who), {}).get(field) for who in EXPERTS]
            per_case[key][human] = _mean_complete(values)
            per_case[key][model] = scores.get((key, JUDGE), {}).get(field)
        for name in (human, model):
            values = [per_case[key][name] for key in CASE_IDS]
            aggregate[name] = {
                "percent": _mean_complete(values),
                "rated_cases": sum(v is not None for v in values),
            }
        agreement[field] = {}
        for a, b in combinations(EXPERTS, 2):
            pairs = [(grades[k, a, field], grades[k, b, field]) for k in CASE_IDS
                     if (k, a, field) in grades and (k, b, field) in grades]
            agreement[field][f"{a}/{b}"] = {
                "case_count": len(pairs), "quadratic_weighted_kappa": quadratic_kappa(pairs),
            }
    return {"aggregate": aggregate, "per_case": per_case, "agreement": agreement,
            "weights_percent": WEIGHTS, "ratings_supplied": path is not None}


def evaluate(run_dir: Path, cases_dir: Path, ratings: Path | None = None):
    predicted = _load_run(run_dir)
    references = {key: _reference(cases_dir, key) for key in CASE_IDS}
    gold = {key: {value} for key, (value, _) in references.items()}
    confirmed = {key: value for key, value in gold.items() if not references[key][1]}
    return {
        "scope": "Two examples only. Primary component from each reference heading. "
                 "The all-case result includes tentative labels and is exploratory.",
        "localization": micro_localization(gold, predicted),
        "confirmed_only": micro_localization(confirmed, {k: predicted[k] for k in confirmed}),
        "per_case": [
            {"id": key, "primary_component": references[key][0],
             "reference_status": "tentative" if references[key][1] else "confirmed",
             "predicted_components": sorted(predicted[key]), "hit": bool(gold[key] & predicted[key])}
            for key in CASE_IDS
        ],
        "text_scores": _text_scores(ratings),
    }


def _observations(cases_dir, row):
    """Resolve only the current case's citations against local, filtered log records."""
    logs = _logs(cases_dir / row["id"])
    observations = []
    for item in row["evidence"]:
        ref = item["ref"]
        match = re.fullmatch(r"E([0-9]+)-([0-9]+)-([0-9]+)-(log|series(?:-[\w.-]+)?)", ref)
        if not match or match[1] != row["id"]:
            raise ValueError("Invalid observation ID")
        number, offset = int(match[2]), int(match[3])
        if not 1 <= number <= len(logs) or offset != item["offset"]:
            raise ValueError("Invalid observation location")
        path = logs[number - 1]
        if path.relative_to(cases_dir).as_posix() != item["source"]:
            raise ValueError("Observation source does not match its ID")
        if match[4] == "log":
            record = _read_at(logs, (number, offset))
            if not record or record["id"] != ref or record["timestamp"] != item["timestamp"]:
                raise ValueError(f"Cannot verify log citation {ref}")
            text = record["text"]
        else:
            with path.open("rb") as stream:
                for position, stamp in (("offset", "timestamp"), ("end_offset", "end_timestamp")):
                    stream.seek(item[position])
                    if item[stamp].encode() not in stream.readline(32768):
                        raise ValueError(f"Cannot verify series endpoint {ref}")
            text = "Extracted series summary: " + item["summary"]
        observations.append({"id": ref, "text": text})
    return observations


def _compare(result, run_dir, cases_dir, *, judge=False):
    """Join reference answers only after loading the completed run."""
    rows = {r["id"]: r for r in _rows(run_dir / "predictions.jsonl")}
    for case in result["per_case"]:
        row = rows[case["id"]]
        provisional = row.get("root_cause_status") == "unresolved"
        case["reference_answer"] = load_reference(cases_dir, case["id"])
        case["prediction"] = {
            "root_cause_status": row.get("root_cause_status"),
            "root_cause": row.get("most_likely_root_cause") if provisional else row["root_cause"],
            "remediation_status": "conditional_draft" if provisional else "proposed",
            "remediation": row.get("draft_remediation") if provisional else row["resolution"],
        }
        case["localization"] = micro_localization(
            {case["id"]: [case["primary_component"]]}, {case["id"]: case["predicted_components"]})
    if not judge:
        return

    from .llm_judge import judge_case

    model = rows[CASE_IDS[0]].get("model")
    if not isinstance(model, str) or not model.strip() or any(row.get("model") != model for row in rows.values()):
        raise ValueError("Both predictions must record the same nonempty model ID")
    observations = {k: _observations(cases_dir, row) for k, row in rows.items()}
    scores = result["text_scores"]
    scores["judge"] = {"model": model, "mode": "same_model", "scale": "0-100",
                       "targets": "Reported hypotheses and drafts when unresolved, confirmed answers otherwise"}
    client = TokenHub(model)
    try:
        for case in result["per_case"]:
            key = case["id"]
            review = judge_case(client, rows[key], case["reference_answer"], observations[key])
            case["review"] = review
            for field, (_, metric) in FIELDS.items():
                detail = review[field]
                value = _weighted_score({k: detail[k] for k in WEIGHTS})
                scores["per_case"][key][metric] = round(value, 6)
        for _, metric in FIELDS.values():
            values = [scores["per_case"][k][metric] for k in CASE_IDS]
            scores["aggregate"][metric] = {"percent": round(_mean_complete(values), 6),
                                            "rated_cases": len(values)}
    finally:
        client.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--cases-dir", type=Path, default=Path("Failure_incident_Examples"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--ratings", type=Path, help="Optional independent ratings JSONL")
    mode.add_argument("--judge-same-model", action="store_true",
                      help="Send references, predictions and evidence to the saved diagnosis model for paid LLMR/LLMA review")
    parser.add_argument("--compare", action="store_true", help="Include per-case reference and model answers")
    parser.add_argument("--output", type=Path, help="New report path (defaults to a file in RUN_DIR)")
    args = parser.parse_args(argv)
    try:
        result = evaluate(args.run_dir, args.cases_dir, args.ratings)
        name = ("paper_metrics_llm.json" if args.judge_same_model else
                "comparison.json" if args.compare else "paper_metrics.json")
        output = args.output or args.run_dir / name
        if (args.cases_dir.resolve() in output.resolve().parents or
                Path("Failure_incident_Examples").resolve() in output.resolve().parents):
            raise ValueError("Keep evaluation reports outside the case directories")
        if args.judge_same_model and output.exists():
            raise ValueError("Choose a new --output path before starting another paid review")
        if args.judge_same_model or args.compare:
            _compare(result, args.run_dir, args.cases_dir, judge=args.judge_same_model)
        data = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        if output.exists():
            if not output.is_file() or output.read_bytes() != data.encode("utf8"):
                raise ValueError("Use --output with a new filename to preserve existing files")
        else:
            output.parent.mkdir(exist_ok=True, parents=True)
            with output.open("x", encoding="utf8", newline="\n") as fh:
                fh.write(data)
        print(f"Two-case evaluation written to {output}")
        if args.compare or args.judge_same_model:
            print("Saved report | Predicted component | Reference component | Root cause status")
            for case in result["per_case"]:
                predicted = ", ".join(case["predicted_components"]) or "none"
                print(f"case-{case['id']}.md | {predicted} | {case['primary_component']} "
                      f"({case['reference_status']}) | {case['prediction']['root_cause_status']}")
            if args.judge_same_model:
                scores = result["text_scores"]["aggregate"]
                print(f"LLMR = {scores['LLMR']['percent']:.2f}%   LLMA = {scores['LLMA']['percent']:.2f}%")
    except (OSError, ValueError, ModelError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
