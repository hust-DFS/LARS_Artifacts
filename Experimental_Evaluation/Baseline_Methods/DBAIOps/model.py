"""DBAIOps graph exploration and evidence clipping for incident text."""

from pathlib import Path
from typing import Literal

from pydantic import Field

from Deployment.Online_Diagnosis.lars.paper_contracts import Record, Text, ask
from .retrieval import ExperienceGraph, prune_explored_graph


class Mapping(Record):
    node_ids: list[Text] = Field(max_length=3)


class Assessment(Record):
    id: Text
    status: Literal["supported", "candidate", "unsupported"]
    evidence_ids: list[Text]


class Clipping(Record):
    assessments: list[Assessment]


def _query(context):
    return "\n".join([context["symptoms"], *(r["text"] for r in context["observations"])])


class DBAIOps:
    def __init__(self, graph_path: Path):
        self.graph = ExperienceGraph.load(graph_path)

    def candidates(self, context):
        matches = self.graph.anomaly_candidates(_query(context))
        if not matches:
            raise ValueError("No matching DBAIOps anomaly node in the supplied graph")
        return matches

    def prepare(self, client, context):
        """Expand selected anomalies, then keep paths supported by the incident."""
        candidates = {node["id"] for node in context["candidates"]}

        def validate_mapping(result):
            ids = result["node_ids"]
            if len(set(ids)) != len(ids) or set(ids) - candidates:
                raise ValueError("Select distinct anomaly IDs from candidates")

        mapping = ask(
            client, "dbaiops_anomaly_mapper", Mapping,
            "Select up to three candidate anomaly IDs consistent with the incident. "
            "Return an empty list when none match. No detector has been executed.",
            context, check=validate_mapping,
        )
        incident = {key: value for key, value in context.items() if key != "candidates"}
        paths = self.graph.explore(mapping["node_ids"], max_hops=2)
        graph = prune_explored_graph(_query(context), paths, max_nodes=12)
        if graph["nodes"]:
            graph = self._clip(client, incident, graph)
        task = (
            "Validate the anomaly against current observations and compare the causes "
            "and recovery steps on the retained diagnostic paths. Use the historical "
            "cases and manual only as guidance. Identify the cause and recovery check "
            "supported by current evidence. Return modules=[] if no path is supported."
        )
        return task, dict(incident, graph=graph)

    @staticmethod
    def _clip(client, incident, graph):
        nodes = {node["id"]: node for node in graph["nodes"]}

        def validate(result):
            items = result["assessments"]
            if len(items) != len(nodes) or {item["id"] for item in items} != nodes.keys():
                raise ValueError("Assess each explored node exactly once")
            if any(r["status"] == "supported" and not r["evidence_ids"] for r in items):
                raise ValueError("Supported nodes require current evidence")

        result = ask(
            client, "dbaiops_graph_clipper", Clipping,
            "Assess each explored node. Use supported only for direct observations "
            "and cite current evidence. Mark relevant but unverified knowledge as "
            "candidate. Mark conflicting or irrelevant nodes as unsupported. "
            "Do not infer metric values from historical cases or absent telemetry.",
            dict(incident, graph=graph), check=validate,
        )
        keep = {r["id"]: r for r in result["assessments"] if r["status"] == "supported"
                or (r["status"] == "candidate" and nodes[r["id"]]["type"] != "metric")}
        reachable = set(graph["start_node_ids"]).intersection(keep)
        for _ in range(graph["max_hops"]):
            for edge in graph["edges"]:
                src, dst = edge["source"], edge["target"]
                if src in reachable and dst in keep:
                    reachable.add(dst)
                if edge["type"] == "synonym" and dst in reachable and src in keep:
                    reachable.add(src)
        return {
            "nodes": [dict(node, assessment=keep[key]) for key, node in nodes.items()
                      if key in reachable],
            "edges": [e for e in graph["edges"]
                      if e["source"] in reachable and e["target"] in reachable],
        }
