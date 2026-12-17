"""Run one of the five LARS §6.1 baselines on the two public cases."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Literal

from Deployment.Offline_Setup.Incidents_Analysis.lars.paper_retrieval import (
    TOP_K, _time_us, load_knowledge,
)
from Deployment.Online_Diagnosis.lars.paper_cases import CASE_IDS, load_cases
from Deployment.Online_Diagnosis.lars.paper_cli import ROOT, jsonl
from Deployment.Online_Diagnosis.lars.paper_contracts import (
    Actions, CausalLink, DraftActions, Record, Score, Text, annotate_ids, ask,
)
from Deployment.Online_Diagnosis.lars.paper_pipeline import ALL_COMPONENTS
from Deployment.Online_Diagnosis.lars.tokenhub import ModelError, TokenHub
from ..CoT_Based.prompt import instruction
from ..DBAIOps.model import DBAIOps
from ..RCACopilot_Based.retrieval import history_ages, history_context

CASES = ROOT / "Failure_incident_Examples"
METHODS = ("ica", "circa", "cot", "rcacopilot", "dbaiops")
_COMPONENT_ALIASES = {f"C0{code[1:]}": code for code in ALL_COMPONENTS if len(code) == 2}


class Answer(Record):
    modules: list[Text]
    root_cause: Text
    root_cause_status: Literal["supported", "unresolved"]
    causal_links: list[CausalLink]
    blocking_evidence: list[Text]
    resolution: Actions | DraftActions
    confidence: Score
    evidence_ids: list[Text]


def _history(knowledge, as_of):
    cutoff = _time_us(as_of)
    if cutoff <= 0:
        raise ValueError("Provide a positive ISO time for the exclusive --as-of cutoff")
    table = load_knowledge(knowledge).tables["history"]
    rows = [r for key, r in sorted(table.items())
            if key.strip() not in CASE_IDS and 0 < _time_us(r["timestamp"]) < cutoff]
    if not rows:
        raise ValueError("No eligible dated history before --as-of after excluding both public IDs")
    return rows


def _ica(args, cases):
    from ..ICA.encoders import cached_encoders, glove_encoder, roberta_encoder
    from ..ICA.model import ICA
    rows = _history(args.knowledge, args.as_of)
    if args.embeddings:
        node, search = cached_encoders(args.embeddings)
    else:
        node = glove_encoder(args.glove, rows)
        search = roberta_encoder(args.roberta)
    model = ICA(rows, node_encoder=node, search_encoder=search, seed=args.seed, epochs=args.epochs)
    return {case["id"]: model.query(case["symptoms"], top_k=TOP_K) for case in cases}


def _circa(args):
    from ..CIRCA.model import rank
    records = json.loads(args.telemetry.read_text(encoding="utf-8-sig"))
    if (not isinstance(records, list) or len(records) != len(CASE_IDS)
            or not all(isinstance(r, dict) and r.get("id") in CASE_IDS for r in records)
            or {r["id"] for r in records} != set(CASE_IDS)):
        raise ValueError("Telemetry must contain exactly one record per public case ID")
    return {r["id"]: rank(r) for r in records}


def _rcacopilot(args, cases):
    backend = "milvus" if args.mode == "run" else "local"
    db = load_knowledge(args.knowledge, backend=backend)
    if args.mode == "check":
        history_ages(db, args.as_of, args.half_life_days)
        return {}
    return {c["id"]: history_context(db, c["symptoms"], args.as_of, args.half_life_days)
            for c in cases}


def _prompt(case, method, result, graph):
    observations = [{"id": e["id"], "text": e["text"]} for e in case["evidence"]]
    context = dict(symptoms=case["symptoms"], components=ALL_COMPONENTS, observations=observations)
    if method == "ica":
        context["ica"] = result
        task = ("Evaluate the ranked ICA causes and remedies against this incident. "
                "The retrieved incidents are hypotheses only. Cite current observations "
                "and use the supported mechanism to identify affected components.")
    elif method == "circa":
        candidates = [r for r in result if r["raw_score"] >= 3][:TOP_K]
        context["circa"] = candidates
        task = ("Use the ranked CIRCA anomaly indicators to localize the incident. "
                "Report only components in the supplied candidates. Higher adjusted scores "
                "favor a direct intervention over downstream effects. Check against the logs. "
                "An empty list of candidates requires an unresolved diagnosis.")
        for i, row in enumerate(candidates):
            observations.append({"id": f"metric-{i + 1}",
                                 "text": json.dumps(row, ensure_ascii=False, allow_nan=False)})
    elif method == "rcacopilot":
        context["history"] = result
        task = ("Use the retrieved historical incidents as context. Give more weight to "
                "higher weighted_similarity and verify applicability against current observations.")
    elif method == "dbaiops":
        context["candidates"] = graph.candidates(context)
        return "", context
    elif method == "cot":
        task = instruction()
    else:
        raise ValueError("Unknown baseline")
    task += (" Report the root cause, action and recovery check. Return modules=[] if "
             "unresolved. Cite current observation IDs for any nonempty localization.")
    return task, context


def _predict(client, method, case, task, context, graph):
    if not client.model or not client.model.strip():
        raise ValueError("Set --model or LARS_MODEL to save predictions for same-model scoring")
    if graph is not None:
        task, context = graph.prepare(client, context)
    allowed = set(ALL_COMPONENTS)
    if method == "circa":
        allowed = {r["component"] for r in context["circa"]}
    elif method == "dbaiops" and not context["graph"]["nodes"]:
        allowed = set()

    log_ids = {e["id"] for e in case["evidence"]}
    task += (
        " Report root_cause_status separately from component localization. For supported, "
        "return resolution as Actions. For unresolved, describe the leading hypothesis or "
        "evidence gap in root_cause and return resolution as DraftActions for review only. "
        "List causal_links and blocking_evidence where applicable. Cite at least one current "
        "log or series ID in evidence_ids even for inconclusive findings."
    )
    if method == "circa":
        task += " Cite metric-* only as additional top-level references. Use log or series IDs in nested lists."

    def validate(row):
        modules = row["modules"]
        modules[:] = [_COMPONENT_ALIASES.get(code, code) for code in modules]
        if set(modules) - allowed or len(set(modules)) != len(modules):
            raise ValueError("Expected unique, eligible component IDs")
        if not log_ids.intersection(row["evidence_ids"]):
            raise ValueError("Cite at least one current log or series ID")
        draft = "diagnostic_checks" in row["resolution"]
        if draft != (row["root_cause_status"] == "unresolved"):
            raise ValueError("Use Actions for supported and DraftActions for unresolved")
        if method == "circa":
            annotate_ids([row["causal_links"], row["resolution"]], log_ids)

    report = ask(client, method, Answer, task, context, check=validate)
    refs = report.pop("evidence_ids")
    report["root_cause_evidence_ids"] = [ref for ref in refs if ref in log_ids]
    cited = set(report["root_cause_evidence_ids"])
    for link in report["causal_links"]:
        cited.update(link["evidence_ids"])
    actions = report["resolution"]
    report["most_likely_root_cause"] = report["root_cause"]
    if report["root_cause_status"] == "unresolved":
        report["draft_remediation"] = actions
        cited.update(actions["evidence_ids"])
        report["root_cause"] = report["resolution"] = ""
    else:
        report["resolution"] = json.dumps(actions, ensure_ascii=False)

    evidence = []
    for item in case["evidence"]:
        if item["id"] not in cited:
            continue
        entry = {"ref": item["id"], **{k: item[k] for k in ("source", "offset", "kind", "timestamp")}}
        if item["kind"] == "series":
            entry.update(end_offset=item["end_offset"], end_timestamp=item["end_timestamp"],
                         summary=item["text"])
        evidence.append(entry)
    if method == "circa":
        # Only log-backed citations can be resolved by the shared judge.
        report["metric_evidence"] = [
            {"ref": f"metric-{i}", "metric": row["metric"], "kind": "metric"}
            for i, row in enumerate(context["circa"], 1) if f"metric-{i}" in refs
        ]
    return dict(id=case["id"], model=client.model, **report, evidence=evidence,
                errors=[] if report["modules"] else ["unresolved"])


def _validate(args):
    paths = (args.output_dir, args.knowledge, args.glove, args.roberta, args.embeddings,
             args.telemetry, args.dbaiops_graph)
    for path in paths:
        if path and path.resolve().is_relative_to(CASES.resolve()):
            raise ValueError("Keep resources and outputs outside the public case directories")
    if args.knowledge and args.knowledge.is_dir():
        if (args.knowledge / "history.jsonl").resolve().is_relative_to(CASES.resolve()):
            raise ValueError("Use history independent of public cases")
    if args.mode == "run" and (not args.output_dir or args.output_dir.exists()):
        raise ValueError("Supply a new --output-dir for --mode run")
    if args.method in ("ica", "rcacopilot"):
        if not args.knowledge or not args.as_of or _time_us(args.as_of) <= 0:
            raise ValueError("Supply --knowledge and an exclusive --as-of cutoff")
    elif args.knowledge or args.as_of:
        raise ValueError("Only ICA and RCACopilot use --knowledge and --as-of")
    if args.method == "rcacopilot":
        if args.backend and args.backend != ("milvus" if args.mode == "run" else "local"):
            raise ValueError("Use local for history checks and milvus for RCACopilot retrieval")
        if not args.half_life_days or not math.isfinite(args.half_life_days) or args.half_life_days <= 0:
            raise ValueError("Supply a finite positive --half-life-days")
    elif args.half_life_days is not None or args.backend:
        raise ValueError("Only RCACopilot uses --half-life-days and --backend")
    if args.method == "dbaiops" and not args.dbaiops_graph:
        raise ValueError("DBAIOps requires --dbaiops-graph")
    if args.method != "dbaiops" and args.dbaiops_graph:
        raise ValueError("--dbaiops-graph applies only to DBAIOps")
    if args.method == "ica":
        if not ((args.embeddings and not (args.glove or args.roberta))
                or (args.glove and args.roberta and not args.embeddings)):
            raise ValueError("Use either --embeddings or both --glove and --roberta")
        if args.seed is None:
            args.seed = 0
        if args.epochs is None:
            args.epochs = 50
        if not 0 <= args.seed < 2**32 or args.epochs <= 0:
            raise ValueError("Use an unsigned 32-bit seed and positive epochs")
    elif any(arg is not None for arg in (args.embeddings, args.glove, args.roberta,
                                          args.seed, args.epochs)):
        raise ValueError("Training and embedding options apply only to ICA")
    if args.method == "circa":
        if not args.telemetry:
            raise ValueError("CIRCA requires --telemetry for both public cases")
    elif args.telemetry:
        raise ValueError("--telemetry applies only to CIRCA")


def run(args):
    _validate(args)
    cases = load_cases(CASES)
    graph = None
    results = {}
    if args.method == "ica":
        results = _ica(args, cases)
    elif args.method == "rcacopilot":
        results = _rcacopilot(args, cases)
        if args.mode == "check":
            return
    elif args.method == "dbaiops":
        graph = DBAIOps(args.dbaiops_graph)
    elif args.method == "circa":
        results = _circa(args)
    tasks = []
    for case in cases:
        task, context = _prompt(case, args.method, results.get(case["id"]), graph)
        ids = [e["id"] for e in context["observations"]]
        if not case["evidence"] or len(ids) != len(set(ids)):
            raise ValueError("Missing or duplicated current observation IDs")
        tasks.append((case, task, context))
    if args.mode == "check":
        return
    client = TokenHub(args.model, base_url=args.base_url)
    try:
        predictions = [_predict(client, args.method, *item, graph) for item in tasks]
    finally:
        client.close()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    jsonl(args.output_dir / "predictions.jsonl", predictions)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m Experimental_Evaluation.Baseline_Methods", description=__doc__,
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Check mode prepares both cases locally without writing files.
Run mode sends evidence to the HTTPS provider configured by LARS_BASE_URL,
LARS_API_KEY and LARS_MODEL. Use the same model and cutoff for comparisons.

Additional inputs by method
  ica         --knowledge PATH --as-of ISO_DATE and either --embeddings FILE
              or both --glove FILE and --roberta DIR
  circa       --telemetry FILE (one JSON array with records for both cases)
  cot         Current symptoms and observations only
  rcacopilot  --knowledge PATH --as-of ISO_DATE --half-life-days DAYS (run uses Milvus)
  dbaiops     --dbaiops-graph FILE (independent experience graph)
""")
    parser.add_argument("--method", choices=METHODS, required=True)
    parser.add_argument("--mode", choices=["check", "run"], default="check")
    parser.add_argument("--output-dir", type=Path, help="New directory required for run mode")
    parser.add_argument("--base-url")
    parser.add_argument("--model")
    history = parser.add_argument_group("ICA and RCACopilot-Based")
    history.add_argument("--knowledge", type=Path)
    history.add_argument("--as-of", help="Exclusive ISO history cutoff for both cases")
    rca = parser.add_argument_group("RCACopilot-Based")
    rca.add_argument("--backend", choices=["local", "milvus"])
    rca.add_argument("--half-life-days", type=float)
    graph = parser.add_argument_group("DBAIOps")
    graph.add_argument("--dbaiops-graph", type=Path)
    ica = parser.add_argument_group("ICA")
    ica.add_argument("--glove", type=Path, help="Local token vectors")
    ica.add_argument("--roberta", type=Path, help="Local RoBERTa directory")
    ica.add_argument("--embeddings", type=Path, help="Frozen vector cache in place of both models")
    ica.add_argument("--seed", type=int)
    ica.add_argument("--epochs", type=int)
    circa = parser.add_argument_group("CIRCA")
    circa.add_argument("--telemetry", type=Path)
    args = parser.parse_args(argv)
    try:
        run(args)
    except (ValueError, ModelError, ImportError, OSError) as error:
        parser.error(str(error))
    if args.mode == "check":
        print(f"{args.method}: prepared {len(CASE_IDS)} cases locally.")
    else:
        print(args.output_dir / "predictions.jsonl")
