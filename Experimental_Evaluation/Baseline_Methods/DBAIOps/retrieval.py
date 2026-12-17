"""DBAIOps candidate retrieval and directed ExperienceGraph traversal."""

from __future__ import annotations

import json
import math
import re
from collections import Counter, deque
from pathlib import Path
from typing import Any, Mapping

from Deployment.Offline_Setup.Incidents_Analysis.lars.paper_retrieval import TOP_K
from Deployment.Online_Diagnosis.lars.paper_cases import CASE_IDS

_NODE_TYPES = {"anomaly_model", "metric", "experience", "tag", "tool", "auxiliary"}
_EDGE_TYPES = {"containment", "relevance", "diagnosis", "synonym", "association"}
_TOKEN_PATTERN = re.compile(r"[a-z0-9][a-z0-9_./-]*|[\u4e00-\u9fff]", re.IGNORECASE)


def tokenize(text: str) -> list[str]:
    return [token.lower() for token in _TOKEN_PATTERN.findall(text)]


class BM25Index:
    def __init__(self, documents: Mapping[str, str], k1: float = 1.5, b: float = 0.75) -> None:
        if not documents:
            raise ValueError("BM25 index requires at least one document")
        self.k1 = k1
        self.b = b
        self._tokens = {key: tokenize(text) for key, text in documents.items()}
        self._term_frequencies = {
            key: Counter(tokens) for key, tokens in self._tokens.items()
        }
        self._average_length = sum(len(tokens) for tokens in self._tokens.values()) / len(
            self._tokens
        )
        self._document_frequency: Counter[str] = Counter()
        for tokens in self._tokens.values():
            self._document_frequency.update(set(tokens))

    def rank(self, query: str, limit: int) -> list[tuple[str, float]]:
        query_terms = tokenize(query)
        if not query_terms or limit <= 0:
            return []
        document_count = len(self._tokens)
        scores: list[tuple[str, float]] = []
        for document_id, tokens in self._tokens.items():
            frequencies = self._term_frequencies[document_id]
            length = len(tokens)
            score = 0.0
            for term in query_terms:
                frequency = frequencies.get(term, 0)
                if frequency == 0:
                    continue
                document_frequency = self._document_frequency[term]
                inverse_frequency = math.log(
                    1.0 + (document_count - document_frequency + 0.5) / (document_frequency + 0.5)
                )
                normalization = frequency + self.k1 * (
                    1.0 - self.b
                    + self.b * length / max(self._average_length, 1.0)
                )
                score += inverse_frequency * frequency * (self.k1 + 1.0) / normalization
            if score > 0.0:
                scores.append((document_id, score))
        scores.sort(key=lambda item: (-item[1], item[0]))
        return scores[:limit]


def compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _check_provenance(node: dict) -> None:
    source = node.get("source")
    records = source.get("record_ids", []) if isinstance(source, dict) else []
    ids = node.get("source_case_ids", [])
    examples = node.get("examples", [])
    if not all(isinstance(field, list) for field in (records, ids, examples)):
        raise ValueError("DBAIOps case IDs and examples must be arrays")
    if not all(isinstance(example, dict) for example in examples):
        raise ValueError("DBAIOps examples must be objects")
    declared = {str(key).strip() for key in [*records, *ids]}
    declared.update(str(example.get("id")).strip() for example in examples)
    if declared.intersection(CASE_IDS):
        raise ValueError("Held-out case in DBAIOps graph provenance")


class ExperienceGraph:
    def __init__(self, value: dict[str, Any]) -> None:
        raw_nodes = value.get("nodes")
        raw_edges = value.get("edges")
        if not isinstance(raw_nodes, list) or not raw_nodes:
            raise ValueError("DBAIOps graph must define a non-empty nodes array")
        if not isinstance(raw_edges, list) or not raw_edges:
            raise ValueError("DBAIOps graph must define a non-empty edges array")

        self.nodes: dict[str, dict[str, Any]] = {}
        for index, node in enumerate(raw_nodes, 1):
            if not isinstance(node, dict):
                raise ValueError(f"DBAIOps graph node #{index} must be an object")
            node_id = node.get("id")
            node_type = node.get("type")
            if not isinstance(node_id, str) or not node_id.strip():
                raise ValueError(f"DBAIOps graph node #{index} has an invalid id")
            if not isinstance(node_type, str) or node_type not in _NODE_TYPES:
                raise ValueError(f"DBAIOps graph node {node_id!r} has an invalid type")
            if node_id in self.nodes:
                raise ValueError(f"duplicate DBAIOps graph node id: {node_id}")
            _check_provenance(node)
            self.nodes[node_id] = node

        self.adjacency: dict[str, list[tuple[str, dict[str, str]]]] = {
            node_id: [] for node_id in self.nodes
        }
        for index, edge in enumerate(raw_edges, 1):
            if not isinstance(edge, dict):
                raise ValueError(f"DBAIOps graph edge #{index} must be an object")
            source = edge.get("source")
            target = edge.get("target")
            edge_type = edge.get("type")
            if any(not isinstance(n, str) or n not in self.nodes for n in (source, target)):
                raise ValueError(f"DBAIOps graph edge #{index} references an unknown node")
            if not isinstance(edge_type, str) or edge_type not in _EDGE_TYPES:
                raise ValueError(f"DBAIOps graph edge #{index} has an invalid type")
            clean = {"source": source, "target": target, "type": edge_type}
            # Only synonyms are bidirectional.
            self.adjacency[source].append((target, clean))
            if edge_type == "synonym":
                self.adjacency[target].append((source, clean))

        anomaly_documents = {}
        for node_id, node in self.nodes.items():
            if node["type"] != "anomaly_model":
                continue
            title = str(node.get("title") or "")
            description = str(node.get("description") or "")
            aliases = node.get("aliases", [])
            if not isinstance(aliases, list):
                raise ValueError("DBAIOps aliases must be an array")
            terms = " ".join(word for word in aliases if isinstance(word, str))
            anomaly_documents[node_id] = " ".join([title, title, description, terms, terms, terms])
        if not anomaly_documents:
            raise ValueError("DBAIOps graph must define at least one anomaly_model node")
        self.anomaly_index = BM25Index(anomaly_documents)

    @classmethod
    def load(cls, path: Path) -> "ExperienceGraph":
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("DBAIOps graph file must contain a JSON object")
        return cls(value)

    def anomaly_candidates(self, query: str, limit: int = TOP_K) -> list[dict[str, Any]]:
        ranked = self.anomaly_index.rank(query, limit * 32)
        # Favor diverse families before filling remaining positions by BM25 score.
        selected: list[tuple[str, float]] = []
        seen_families: set[str] = set()
        for item in ranked:
            node_id = item[0]
            family = self.nodes[node_id].get("family")
            if not isinstance(family, str):
                parts = node_id.split(".", 2)
                family = parts[1] if len(parts) > 2 else node_id
            if family in seen_families:
                continue
            selected.append(item)
            seen_families.add(family)
            if len(selected) >= limit:
                break
        selected_ids = {node_id for node_id, _ in selected}
        selected.extend(item for item in ranked if item[0] not in selected_ids)
        return [
            {**_prompt_node(self.nodes[node_id]), "bm25_score": round(score, 6)}
            for node_id, score in selected[:limit]
        ]

    def explore(self, starts: list[str], max_hops: int) -> dict[str, Any]:
        distance = {node_id: 0 for node_id in starts}
        queue = deque(starts)
        included_edges: dict[tuple[str, str, str], dict[str, str]] = {}
        while queue:
            current = queue.popleft()
            if distance[current] >= max_hops:
                continue
            for neighbor, edge in self.adjacency[current]:
                edge_key = (edge["source"], edge["target"], edge["type"])
                included_edges[edge_key] = edge
                if neighbor not in distance:
                    distance[neighbor] = distance[current] + 1
                    queue.append(neighbor)
        nodes = [
            {**_prompt_node(self.nodes[node_id]), "distance": hop}
            for node_id, hop in sorted(distance.items(), key=lambda item: (item[1], item[0]))
        ]
        edges = [
            edge
            for edge in included_edges.values()
            if edge["source"] in distance and edge["target"] in distance
        ]
        edges.sort(key=lambda edge: (edge["source"], edge["target"], edge["type"]))
        return {"start_node_ids": starts, "max_hops": max_hops, "nodes": nodes, "edges": edges}


def _prompt_node(node: dict[str, Any]) -> dict[str, Any]:
    """Keep reasoning evidence while excluding bulky offline provenance lists."""

    result = {key: value for key, value in node.items()
              if key != "source" and not key.startswith("source_")}
    examples = result.get("examples")
    if isinstance(examples, list):
        result["examples"] = [
            {
                "id": example.get("id"),
                "query": _compact_text(example.get("query"), 300),
                "root_cause": _compact_text(example.get("root_cause"), 450),
                "resolution": _compact_text(example.get("resolution"), 500),
            }
            for example in examples[:2]
            if isinstance(example, dict)
        ]
    return result


def _compact_text(value: Any, limit: int) -> str:
    text = " ".join(value.split()) if isinstance(value, str) else ""
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def prune_explored_graph(
    query: str,
    explored: dict[str, Any],
    *,
    max_nodes: int,
) -> dict[str, Any]:
    """Bound prompt growth while preserving entry vertices and nearby evidence."""

    nodes = explored["nodes"]
    edges = explored["edges"]
    selected, retained_edges = nodes, edges
    if len(nodes) > max_nodes:
        documents = {node["id"]: compact_json(node) for node in nodes}
        ranks = {
            node_id: index
            for index, (node_id, _) in enumerate(BM25Index(documents).rank(query, len(nodes)))
        }
        starts = set(explored["start_node_ids"])
        selected = sorted(
            nodes,
            key=lambda node: (
                node["id"] not in starts,
                node["distance"],
                ranks.get(node["id"], len(nodes)),
                node["id"],
            ),
        )[:max_nodes]
        ids = {node["id"] for node in selected}
        retained_edges = [
            edge for edge in edges if edge["source"] in ids and edge["target"] in ids
        ]
    return {**explored, "nodes": selected, "edges": retained_edges}
