"""Build a DBAIOps experience graph from independent training cases and a Markdown manual."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from Deployment.Online_Diagnosis.lars.paper_cases import CASE_IDS
from .retrieval import BM25Index, ExperienceGraph, _compact_text


@dataclass(frozen=True)
class TrainingCase:
    id: str
    query: str
    modules: tuple[str, ...]
    root_cause: str
    resolution: str
    metrics: tuple[str, ...]
    confidence: str
    tier: str


@dataclass(frozen=True)
class BuildConfig:
    max_document_chunk_chars: int = 3000
    representative_cases: int = 5
    manual_sections_per_family: int = 3


def build_graph(
    train_path: Path,
    document_path: Path,
    output_path: Path | None = None,
    *,
    config: BuildConfig | None = None,
) -> dict[str, Any]:
    """Return a graph and optionally write a new JSON file for --dbaiops-graph.

    Supply JSONL with id, query, labels.{module,root_cause,resolution} and
    optional meta.{confidence,tier}. An optional metrics array lists measured
    indicator names from each training incident. Use Markdown headings 2 to 6.
    """
    train_path, document_path = Path(train_path), Path(document_path)
    if output_path is not None:
        output_path = Path(output_path)
    public_cases = Path(__file__).resolve().parents[3] / "Failure_incident_Examples"
    for path in (train_path, document_path, output_path):
        if path is not None and path.resolve().is_relative_to(public_cases.resolve()):
            raise ValueError("Keep graph inputs and output outside the held-out cases")
    config = config or BuildConfig()
    if config.max_document_chunk_chars < 500:
        raise ValueError("max_document_chunk_chars must be at least 500")
    if config.representative_cases <= 0 or config.manual_sections_per_family <= 0:
        raise ValueError("representative case and manual section limits must be positive")

    cases = _load_training_cases(train_path)
    sections = _sections(document_path.read_text(encoding="utf-8-sig"),
                         config.max_document_chunk_chars)
    if not sections:
        raise ValueError(f"{document_path}: no Markdown sections with content")
    graph = _assemble_graph(cases, sections, config)
    ExperienceGraph(graph)
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("x", encoding="utf-8") as stream:
            json.dump(graph, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    return graph


def _load_training_cases(path: Path) -> list[TrainingCase]:
    cases: list[TrainingCase] = []
    seen: set[str] = set()
    with path.open("r", encoding="utf-8-sig") as handle:
        for line_number, raw_line in enumerate(handle, 1):
            if not raw_line.strip():
                continue
            try:
                value = json.loads(raw_line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_number}: invalid JSON: {exc.msg}") from exc
            if not isinstance(value, dict):
                raise ValueError(f"{path}:{line_number}: row must be an object")
            case_id = value.get("id")
            query = value.get("query")
            labels = value.get("labels")
            if not isinstance(case_id, str) or not case_id.strip():
                raise ValueError(f"{path}:{line_number}: id must be a non-empty string")
            case_id = case_id.strip()
            meta = value.get("meta") if isinstance(value.get("meta"), dict) else {}
            if case_id in CASE_IDS or any(
                record.get("split", "train") not in ("train", "history") for record in (value, meta)
            ):
                raise ValueError(f"{path}:{line_number}: held-out case or non-training split")
            if case_id in seen:
                raise ValueError(f"{path}:{line_number}: duplicate id {case_id!r}")
            if not isinstance(query, str) or not query.strip():
                raise ValueError(f"{path}:{line_number}: query must be a non-empty string")
            if not isinstance(labels, dict):
                raise ValueError(f"{path}:{line_number}: labels must be an object")
            modules = labels.get("module")
            if isinstance(modules, str):
                modules = [modules]
            if not isinstance(modules, list) or not modules:
                raise ValueError(f"{path}:{line_number}: labels.module must be non-empty")
            if any(not isinstance(m, str) or not m.strip() for m in modules):
                raise ValueError(f"{path}:{line_number}: invalid module name")
            clean_modules = tuple(sorted({m.strip() for m in modules}))
            metrics = value.get("metrics", [])
            if not isinstance(metrics, list) or any(not isinstance(m, str) or not m.strip()
                                                     for m in metrics):
                raise ValueError(f"{path}:{line_number}: expected a list of metric names")
            root_cause = labels.get("root_cause")
            resolution = labels.get("resolution")
            if not isinstance(root_cause, str) or not root_cause.strip():
                raise ValueError(f"{path}:{line_number}: labels.root_cause is required")
            if not isinstance(resolution, str) or not resolution.strip():
                raise ValueError(f"{path}:{line_number}: labels.resolution is required")
            cases.append(
                TrainingCase(
                    id=case_id,
                    query=query.strip(),
                    modules=clean_modules,
                    root_cause=root_cause.strip(),
                    resolution=resolution.strip(),
                    metrics=tuple(sorted({m.strip() for m in metrics})),
                    confidence=str(meta.get("confidence") or "unknown"),
                    tier=str(meta.get("tier") or "unknown"),
                )
            )
            seen.add(case_id)
    if not cases:
        raise ValueError(f"{path}: no training rows found")
    return cases


def _sections(text, limit):
    """Index only sections with text, preserving manual order and titles."""
    headings = []
    lines = text.splitlines()
    in_fence = False
    for i, line in enumerate(lines):
        if line.strip().startswith(("```", "~~~")):
            in_fence = not in_fence
        if in_fence:
            continue
        match = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if match:
            headings.append((i, len(match.group(1)), match.group(2)))
    sections = {}
    for index, (start, depth, title) in enumerate(headings):
        if depth < 2:
            continue
        end = headings[index + 1][0] if index + 1 < len(headings) else len(lines)
        body = "\n".join(lines[start + 1:end]).strip()
        for part in range(0, len(body), limit):
            text = body[part:part + limit].strip()
            if text:
                key = f"manual.{start + 1}.{part // limit + 1}"
                sections[key] = dict(id=key, type="experience", title=title, description=text)
    return sections


def _assemble_graph(cases, sections, config):
    """Link training cases to observed indicators, shared modules and matched manual passages."""
    manual = BM25Index({key: node["title"] + " " + node["description"]
                        for key, node in sections.items()})
    groups = defaultdict(list)
    for case in cases:
        groups[case.modules].append(case)
    nodes = {}
    edges = []
    linked = defaultdict(set)

    def edge(source, target, kind):
        edges.append(dict(source=source, target=target, type=kind))

    def indicator(kind, title):
        key = f"{kind}.{title}"
        nodes.setdefault(key, dict(id=key, type=kind, title=title))
        return key

    for index, (modules, group) in enumerate(sorted(groups.items()), 1):
        anomaly, experience = f"anomaly.{index}", f"cases.{index}"
        title = " + ".join(modules)
        ids = sorted(c.id for c in group)
        representatives = _select_representatives(group, config.representative_cases)
        metrics = sorted({name for c in group for name in c.metrics})
        aliases = [c.query for c in representatives] + metrics
        nodes[anomaly] = dict(
            id=anomaly, type="anomaly_model", title=title, aliases=aliases,
            modules=list(modules), source_case_ids=ids,
        )
        nodes[experience] = dict(
            id=experience, type="experience", title=title,
            examples=[dict(id=c.id, query=_compact_text(c.query, 520),
                           root_cause=_compact_text(c.root_cause, 800),
                           resolution=_compact_text(c.resolution, 900))
                      for c in representatives],
            source_case_ids=ids,
        )
        edge(anomaly, experience, "containment")
        for module in modules:
            key = indicator("tag", module)
            edge(anomaly, key, "relevance")
            linked[key].add(anomaly)
        for metric in metrics:
            key = indicator("metric", metric)
            edge(anomaly, key, "containment")
            edge(experience, key, "diagnosis")
            linked[key].add(anomaly)
        terms = " ".join([title, *aliases])
        for key, _ in manual.rank(terms, config.manual_sections_per_family):
            nodes[key] = sections[key]
            edge(anomaly, key, "containment")

    related = defaultdict(set)
    for members in linked.values():
        for source in members:
            related[source].update(members - {source})
    for source in sorted(related):
        for target in sorted(related[source]):
            edge(source, target, "association")
    return {"nodes": list(nodes.values()), "edges": edges}


def _select_representatives(cases: list[TrainingCase], limit: int) -> list[TrainingCase]:
    confidence_rank = {"high": 3, "medium": 2, "low": 1, "unknown": 0}
    tier_rank = {"A": 4, "B": 3, "C": 2, "D": 1, "unknown": 0}
    return sorted(
        cases,
        key=lambda case: (
            -confidence_rank.get(case.confidence.lower(), 0),
            -tier_rank.get(case.tier.upper(), 0),
            -min(len(case.query) + len(case.root_cause) + len(case.resolution), 4000),
            case.id,
        ),
    )[:limit]
