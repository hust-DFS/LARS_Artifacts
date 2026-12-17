"""Extract two incidents locally or diagnose them using the configured model."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import typer

from Deployment.Offline_Setup.Code_Analysis.lars.paper_graph import load_graph
from Deployment.Offline_Setup.Incidents_Analysis.lars.paper_retrieval import load_knowledge
from Deployment.Offline_Setup.System_Analysis.lars.lcdr import LAYERS, COMPONENT_TO_LAYER, LFHI
from .paper_cases import CASE_IDS, load_cases
from .paper_pipeline import Diagnosis, Settings, prediction
from .tokenhub import ModelError, TokenHub

ROOT = Path(__file__).resolve().parents[3]


def jsonl(path: Path, records):
    with path.open("x", encoding="utf-8") as f:
        for record in records:
            print(json.dumps(record, ensure_ascii=False, allow_nan=False), file=f)


def _brief(report):
    verdict = report["verdict"]
    result = prediction(report)
    chains = {}
    for row in result["evidence"]:
        if row.get("chain_id"):
            chains.setdefault(row["chain_id"], []).append(row["ref"])
    paths = [" → ".join(refs) for refs in chains.values()]
    paths.extend(f"{row['ref']} → {row['paired_id']}" for row in result["evidence"]
                 if row.get("paired_id") and not row.get("chain_id") and row.get("event_type") == "dispatch")
    out = [f"# LARS · Case {report['id']}", "",
           "**Pending engineering review. No action has been taken.**", "",
           f"- Initial layer {report['initial_layer']} · History assessment {report['classification']} · "
           f"Diagnostic scope {report['route']} · {report['rounds']} rounds",
           f"- Predicted faulty components (used for localization scoring) {', '.join(result['modules']) or 'none localized'}",
           f"- Detailed root cause status {result['root_cause_status']} · Components in the root cause hypothesis "
           f"{', '.join(report['proposed_components']) or 'undetermined'}",
           f"- Reason for stopping {report['stop_reason']} · Confidence in the root cause hypothesis {verdict['confidence']}",
           f"- Missing resources {', '.join(report['resource_gaps']) or 'none recorded'}", "",
           "## Faulty component localization", "", result["comparison"], "",
           *[f"- {item['component']} · Localization confidence {item['confidence']} · "
             f"{item['basis']} ({', '.join(item['evidence_ids'])})"
             for item in result["localization"]],
           "" if result["modules"] else "The available evidence is insufficient to localize the faulty component.\n",
           "## Local versus cross-layer assessment", "",
           result["local_cross"]["basis"] if result["local_cross"] else "Cross-layer assessment was disabled.", "",
           "## " + ("Root cause supported by evidence" if report["status"] == "supported" else "Most likely root cause (unconfirmed)"),
           "", result["most_likely_root_cause"], "",
           "Supporting evidence " + ", ".join(result["root_cause_evidence_ids"]), ""]
    for title, rows in [
        ("Causal links", [f"{x['status']} · {x['finding']} ({', '.join(x['evidence_ids'])})"
                     for x in verdict["causal_links"]]),
        ("Cross-component transaction correlations (pending verification)", paths),
        ("Log statistics", [f"{x['ref']} · {x['summary']}" for x in result["evidence"] if "summary" in x]),
        ("Cited evidence and paired endpoints", [f"{x['ref']} · {x['source']} · byte {x['offset']}"
                      + ("" if x["cited"] else " (paired endpoint)")
                      for x in result["evidence"]]),
        ("Alternative hypotheses", [f"{x['disposition']} · {x['hypothesis']} · {x['basis']}"
                      for x in verdict["alternatives"]]),
        ("Evidence gaps preventing root cause confirmation", verdict["blocking_evidence"]),
        ("Optional additional evidence", verdict["additional_evidence"]),
    ]:
        if rows:
            out += ["## " + title, ""] + ["- " + x for x in rows] + [""]
    if report["remediation"]:
        for key, title in (("prerequisites", "Prerequisites"), ("actions", "Recommended actions"),
                           ("verification", "Recovery verification"), ("risks", "Risks")):
            out += ["## " + title, ""] + ["- " + x for x in report["remediation"][key]] + [""]
    else:
        draft = report["draft_remediation"]
        out += ["## Draft remediation (root cause unconfirmed, for engineering review only)", "",
                "Supporting evidence " + ", ".join(draft["evidence_ids"]), "", "### Priority checks", "",
                *["- " + x for x in draft["diagnostic_checks"]], "", "### Conditional recommendations", "",
                *[f"- Condition — {x['condition']} Recommended action — {x['action']}" for x in draft["actions"]],
                "", "### Recovery verification", "", *["- " + x for x in draft["verification"]],
                "", "### Risks and stop conditions", "", *["- " + x for x in draft["risks"]]]
    return "\n".join(out) + "\n"


def _check_strict(settings, kb, graph, as_of, version, revision):
    if not settings.strict:
        return
    requirements = []
    if settings.ablation != "no-hiom":
        if kb["backend"] != "milvus" or not kb["manual_available"]:
            requirements.append("Milvus manual collection")
        if (kb["embedding_model"] or "").split("/")[-1].lower() != "qwen3-embedding-8b":
            requirements.append("Qwen3-Embedding-8B")
        if settings.ablation != "no-known" and (not kb["history_available"] or not as_of):
            requirements.append("approved historical collection and --as-of")
        if not version or not revision:
            requirements.append("--version and --revision")
    if settings.ablation != "no-codegraph" and graph != "memgraph":
        requirements.append("Memgraph")
    if requirements:
        raise ValueError("Strict resource checks failed: " + ", ".join(requirements))


def paper(
    mode: str = typer.Option("check", help="check (offline) or run (online inference, may incur charges)"),
    cases_dir: Path = typer.Option(ROOT / "Failure_incident_Examples", "--cases-dir"),
    output_dir: Optional[Path] = typer.Option(None, "--output-dir"),
    base_url: Optional[str] = typer.Option(None, "--base-url", help="OpenAI-compatible HTTPS base URL (LARS_BASE_URL)"),
    model: Optional[str] = typer.Option(None, help="Optional chat model ID (LARS_MODEL)"),
    thinking: bool = typer.Option(False, "--thinking"),
    knowledge: Optional[Path] = typer.Option(None, help="Approved history.jsonl / manual.jsonl directory"),
    backend: str = typer.Option("local", help="local for input checks, milvus for vector retrieval"),
    graph: Optional[Path] = typer.Option(None, help="Local graph snapshot"),
    graph_backend: str = typer.Option("none", "--graph-backend", help="none, snapshot or memgraph"),
    as_of: Optional[str] = typer.Option(None, "--as-of", help="ISO 8601 historical cutoff, exclusive"),
    version: Optional[str] = typer.Option(None, "--version", help="Applicable software version"),
    revision: Optional[str] = typer.Option(None, "--revision", help="Applicable manual revision"),
    tau: float = typer.Option(0.90, min=0, max=1),
    max_rounds: int = typer.Option(2, "--max-rounds", min=1, max=10),
    ablation: str = typer.Option("full", help="full, no-lfhi, no-cross, no-known, no-hiom, no-codegraph"),
    strict: bool = typer.Option(False, "--strict", help="Require paper knowledge services and version filters"),
):
    """Run Figure 7 on Failure_incident_Examples/1 and /2 only. Only --mode run enables online inference."""
    try:
        if mode not in ("run", "check"):
            raise ValueError("Choose --mode check or --mode run")
        if cases_dir.resolve() != (ROOT / "Failure_incident_Examples").resolve():
            raise ValueError("This experiment only accepts Failure_incident_Examples/1 and /2")
        if mode == "check" and (backend != "local" or graph_backend not in ("none", "snapshot", "local")):
            raise ValueError("Offline check allows local resources only")
        if mode == "run" and knowledge and ablation != "no-hiom" and backend != "milvus":
            raise ValueError("Use --backend milvus with --knowledge during diagnosis")
        if mode == "run" and backend == "milvus" and not knowledge and ablation != "no-hiom":
            raise ValueError("Supply --knowledge for Milvus")
        if as_of:
            datetime.fromisoformat(as_of.replace("Z", "+00:00"))
        settings = Settings(tau, max_rounds, ablation, strict)
        if knowledge and (knowledge.resolve() == cases_dir.resolve()
                          or cases_dir.resolve() in knowledge.resolve().parents):
            raise ValueError("Held-out case files cannot be used as a history or manual source")
        db = load_knowledge(knowledge if ablation != "no-hiom" else None,
                            backend=backend if ablation != "no-hiom" else "local")
        cg = load_graph(graph if ablation != "no-codegraph" else None,
                        backend=graph_backend if ablation != "no-codegraph" else "none",
                        host=os.getenv("MEMGRAPH_HOST", "localhost"),
                        port=int(os.getenv("MEMGRAPH_PORT", "7687")))
        _check_strict(settings, db.status(), cg.backend, as_of, version, revision)
        cases = load_cases(cases_dir)
        if mode == "check":
            for case in cases:
                typer.echo(f"Case {case['id']}: {len(case['evidence'])} observations")
            typer.echo(f"{len(LAYERS)} layers, {len(COMPONENT_TO_LAYER)} components, {len(LFHI)} LFHI components")
            if knowledge:
                typer.echo(f"{len(db.tables['history'])} incidents, {len(db.tables['manual'])} manual sections")
            if cg.backend == "snapshot":
                typer.echo(f"{len(cg.nodes)} nodes, {len(cg.edges)} relationships")
            return
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        out = (output_dir or ROOT / "outputs" / f"paper-{stamp}").resolve()
        if out == cases_dir.resolve() or cases_dir.resolve() in out.parents:
            raise ValueError("Write outputs outside the original case directory")
        if out.exists() and (not out.is_dir() or any(out.iterdir())):
            raise ValueError("Choose a fresh output directory to keep previous runs intact")
        client = TokenHub(model, base_url=base_url, thinking=thinking)
        try:
            runner = Diagnosis(client, db, cg, root=cases_dir, excluded=set(CASE_IDS), settings=settings)
            reports = [runner.run(dict(case, version=version, revision=revision, as_of=as_of))
                       for case in cases]
            for report in reports:
                report["model"] = client.model
        finally:
            client.close()
        out.mkdir(exist_ok=True, parents=True)
        jsonl(out / "predictions.jsonl", [prediction(report) for report in reports])
        for report in reports:
            with (out / f"case-{report['id']}.md").open("x", encoding="utf-8") as fh:
                fh.write(_brief(report))
        typer.echo(f"Diagnoses saved in {out}")
    except (ValueError, ModelError, OSError, ImportError) as exc:
        raise typer.BadParameter(str(exc)) from None
