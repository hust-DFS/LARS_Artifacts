"""LARS §§4.2–4.3.1. Separate incident and manual indexes."""

from __future__ import annotations

import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from Deployment.Offline_Setup.System_Analysis.lars.lcdr import COMPONENT_TO_LAYER, LFHI

LFHI_COMPONENTS = frozenset(LFHI)
TOP_K = 10


def _time_us(value):
    """ISO 8601. Unqualified dates and times are UTC. Zero denotes missing."""
    if not value:
        return 0
    stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return int(stamp.timestamp() * 1_000_000)


def _source(path):
    if path is None:
        return {}
    path = Path(path)
    if path.is_dir():
        data = {}
        for kind in ("history", "manual"):
            src = path / f"{kind}.jsonl"
            if src.is_file():
                with src.open(encoding="utf-8-sig") as fh:
                    data[kind] = [json.loads(line) for line in fh if line.strip()]
    else:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or not {"history", "manual"}.intersection(data):
        raise ValueError("Supply a history/manual JSON object or a knowledge directory")
    return data


def _required(row, field):
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid {field} in record {row.get('id')!r}")
    return value


def _incident(row):
    for key in ("symptoms", "evidence", "root_cause", "remediation"):
        _required(row, key)
    raw = row.get("components", [])
    if not isinstance(raw, list) or any(
        not re.fullmatch(r"C[0-9]{1,2}", str(x)) or f"C{int(x[1:])}" not in COMPONENT_TO_LAYER
        for x in raw
    ):
        raise ValueError("components must contain paper component IDs C1–C35")
    components = [f"C{int(x[1:])}" for x in raw]
    if not components and "lfhi" not in row:
        raise ValueError("Provide components or an explicit LFHI flag")
    flag = bool(set(components) & LFHI_COMPONENTS)
    if "lfhi" in row:
        if type(row["lfhi"]) is not bool or (components and row["lfhi"] != flag):
            raise ValueError(f"Invalid or inconsistent lfhi for {row['id']}")
        flag = row["lfhi"]
    refs = row.get("artifact_refs", [])
    if not isinstance(refs, list) or not all(isinstance(v, str) for v in refs):
        raise ValueError("artifact_refs must be a list of pointers")
    _time_us(row.get("timestamp"))
    # Explicit whitelist. Never read, ingest or forward the referenced raw logs.
    return {
        "id": row["id"], "components": components, "lfhi": flag,
        "symptoms": row["symptoms"], "evidence": row["evidence"],
        "root_cause": row["root_cause"], "remediation": row["remediation"],
        "timestamp": row.get("timestamp"), "artifact_refs": refs,
        "source_ref": row.get("source_ref") or f"history#{row['id']}",
    }


def _node(row):
    for key in ("title", "version", "revision"):
        _required(row, key)
    if not str(row.get("page") or "").strip() or not isinstance(row.get("text"), str):
        raise ValueError(f"Missing page or text in manual node {row['id']}")
    return {
        "id": row["id"], "title": row["title"], "text": row["text"],
        "parent_id": row.get("parent_id") or None, "page": row["page"],
        "version": row["version"], "revision": row["revision"],
        "source_ref": row.get("source_ref") or f"manual#{row['id']}",
    }


def _records(data):
    tables = {"history": {}, "manual": {}}
    for kind, table in tables.items():
        rows = data.get(kind, [])
        if not isinstance(rows, list):
            raise ValueError(f"{kind} must be an array")
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError(f"Invalid {kind} record")
            key = _required(row, "id")
            if key != key.strip():
                raise ValueError("Use trimmed record IDs")
            if kind == "history" and row.get("split", "history") not in {"train", "history"}:
                continue
            if key in table:
                raise ValueError(f"Duplicate {kind} ID {key!r}")
            table[key] = _incident(row) if kind == "history" else _node(row)
    nodes = tables["manual"]
    parents = {row["parent_id"] for row in nodes.values()}
    for key, row in nodes.items():
        row["is_leaf"] = key not in parents
        if row["is_leaf"]:
            _required(row, "text")
        parent = row["parent_id"]
        seen = {key}
        while parent:
            ancestor = nodes.get(parent)
            if parent in seen or not ancestor or any(
                row[f] != ancestor[f] for f in ("version", "revision")
            ):
                raise ValueError(f"Manual hierarchy invalid at {key!r}")
            seen.add(parent)
            parent = ancestor["parent_id"]
    return tables


def _index_text(kind, row):
    if kind == "history":
        return row["symptoms"]
    return row["title"] + "\n" + row["text"]


def _service(kind):
    from openai import OpenAI

    base_url = os.getenv(f"LARS_{kind}_BASE_URL")
    if not base_url:
        raise ValueError(f"Set LARS_{kind}_BASE_URL for the {kind.lower()} service")
    key = os.getenv(f"LARS_{kind}_API_KEY")
    if not key:
        raise ValueError(f"Set LARS_{kind}_API_KEY for the {kind.lower()} service")
    return OpenAI(base_url=base_url, api_key=key,
                  timeout=120.0, max_retries=2)


class _Milvus:
    """One snapshot per source and embedding model. No drop or truncate operations."""

    def __init__(self, tables, *, build):
        from pymilvus import MilvusClient

        uri = os.getenv("LARS_MILVUS_URI")
        if not uri:
            raise ValueError("Set LARS_MILVUS_URI for vector retrieval")
        client = MilvusClient(uri=uri, token=os.getenv("LARS_MILVUS_TOKEN", ""))
        self.client = client
        self.embeddings = _service("EMBEDDING")
        self.model = os.getenv("LARS_EMBEDDING_MODEL") or "Qwen3-Embedding-8B"
        prefix = os.getenv("LARS_MILVUS_PREFIX", "lars")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,150}", prefix):
            raise ValueError("Invalid LARS_MILVUS_PREFIX")
        self.collections = {}
        for kind, rows in tables.items():
            if not rows:
                continue
            blob = json.dumps([self.model, rows], ensure_ascii=False, sort_keys=True)
            name = f"{prefix}_{kind}_{uuid5(NAMESPACE_URL, blob).hex}"
            self.collections[kind] = name
            exists = client.has_collection(collection_name=name)
            if build:
                self._build(kind, list(rows.values()), exists)
            elif not exists:
                raise ValueError(f"Run paper_ingest first. No matching collection {name}")
            client.load_collection(collection_name=name)
            counts = client.query(collection_name=name, filter="", output_fields=["count(*)"],
                                  consistency_level="Strong")
            if int(counts[0]["count(*)"]) != len(rows):
                raise ValueError(f"Incomplete index {name}. Re-run paper_ingest")

    def encode(self, texts):
        response = self.embeddings.embeddings.create(
            model=self.model, input=texts, encoding_format="float"
        )
        items = sorted(response.data, key=lambda x: x.index)
        if [x.index for x in items] != list(range(len(texts))):
            raise ValueError("Missing or duplicate embedding index")
        vectors = [x.embedding for x in items]
        if any(not any(v) or len(v) != len(vectors[0])
               or not all(map(math.isfinite, v)) for v in vectors):
            raise ValueError("Invalid embedding vectors")
        return vectors

    def _build(self, kind, rows, exists):
        name = self.collections[kind]
        for start in range(0, len(rows), 16):
            batch = rows[start:start + 16]
            vectors = self.encode([_index_text(kind, r) for r in batch])
            if not exists:
                self.client.create_collection(
                    collection_name=name, dimension=len(vectors[0]), metric_type="COSINE",
                    id_type="string", max_length=1024, auto_id=False, enable_dynamic_field=True,
                )
                exists = True
            items = []
            for r, vector in zip(batch, vectors):
                item = {"id": r["id"], "vector": vector, "source_ref": r["source_ref"]}
                if kind == "history":
                    item.update(lfhi=r["lfhi"], occurred_us=_time_us(r["timestamp"]))
                else:
                    item.update(is_leaf=r["is_leaf"], software_version=r["version"],
                                revision=r["revision"], page=str(r["page"]),
                                parent_id=r["parent_id"] or "")
                items.append(item)
            self.client.upsert(collection_name=name, data=items)
        self.client.flush(collection_name=name)

    def search(self, kind, vector, expression, top_k):
        response = self.client.search(
            collection_name=self.collections[kind], data=[vector], limit=top_k,
            filter=expression, anns_field="vector", consistency_level="Strong",
            search_params={"metric_type": "COSINE", "params": {}},
        )
        return [(hit["id"], float(hit["distance"])) for hit in response[0]]


class PaperKnowledge:
    def __init__(self, tables, *, backend, build=False):
        if backend not in ("local", "milvus"):
            raise ValueError("backend must be local or milvus")
        self.backend = backend
        self.tables = tables
        self.remote = _Milvus(tables, build=build) if backend == "milvus" and any(tables.values()) else None

    def status(self) -> dict:
        out = {
            "backend": self.backend,
            "embedding_model": self.remote.model if self.remote else None,
            "collections": dict(self.remote.collections) if self.remote else {},
        }
        for kind, rows in self.tables.items():
            out[f"{kind}_count"] = len(rows)
            out[f"{kind}_available"] = bool(rows)
        return out

    def _query(self, text):
        if self.remote is None:
            raise ValueError("Vector retrieval requires --backend milvus")
        return self.remote.encode([text])[0]

    def _rank(self, kind, vector, eligible, expression, top_k):
        rows = self.tables[kind]
        hits = self.remote.search(kind, vector, expression, top_k)
        for key, score in hits:
            if key not in rows or not eligible(rows[key]) or not math.isfinite(score):
                raise ValueError(f"Invalid search result for {kind} index")
        return sorted(hits, key=lambda pair: (-pair[1], pair[0]))[:top_k]

    def history(self, symptoms: str, *, exclude_ids: set[str], as_of: str | None = None,
                include_lfhi: bool = True) -> list[dict]:
        """Rank by cosine similarity before LLM pattern matching (§4.3.1)."""
        rows = self.tables["history"]
        if not rows or not symptoms.strip():
            return []
        cutoff = _time_us(as_of or datetime.now(timezone.utc).isoformat())
        exclude = {str(x) for x in exclude_ids} & rows.keys()
        conditions = [f"occurred_us < {cutoff}"]
        if as_of:
            conditions.append("occurred_us > 0")
        if exclude:
            conditions.append(f"id not in {json.dumps(sorted(exclude), ensure_ascii=False)}")

        def allowed(row):
            ts = _time_us(row["timestamp"])
            return row["id"] not in exclude and (not as_of or ts > 0) and ts < cutoff

        vector = self._query(symptoms)
        expression = " and ".join(conditions)
        general = self._rank("history", vector, allowed, expression, TOP_K)
        targeted = self._rank(
            "history", vector, lambda r: allowed(r) and r["lfhi"],
            expression + " and lfhi == true", TOP_K,
        ) if include_lfhi else []
        merged = dict(targeted)
        merged.update(general)
        # Stable sorting keeps targeted hits first only for equal cosine scores.
        top = sorted(merged, key=merged.get, reverse=True)[:TOP_K]
        return [rows[key] for key in top]

    def manual(self, query: str, *, version: str | None = None, revision: str | None = None,
               top_k: int = TOP_K) -> list[dict]:
        """Filter leaves first. Follow parent IDs back to the source afterwards."""
        nodes = self.tables["manual"]
        if not nodes or not query.strip() or top_k <= 0:
            return []
        # Omitted metadata is safe to resolve only when the supplied snapshot
        # has a single matching version and revision. Never mix revisions.
        pairs = {(r["version"], r["revision"]) for r in nodes.values()
                 if (not version or r["version"] == version)
                 and (not revision or r["revision"] == revision)}
        if len(pairs) != 1:
            return []
        version, revision = pairs.pop()
        conditions = [
            "is_leaf == true",
            f"software_version == {json.dumps(version, ensure_ascii=False)}",
            f"revision == {json.dumps(revision, ensure_ascii=False)}",
        ]

        def allowed(row):
            return row["is_leaf"] and row["version"] == version and row["revision"] == revision

        results = []
        for key, score in self._rank("manual", self._query(query), allowed,
                                     " and ".join(conditions), top_k):
            parents = []
            parent = nodes[key]["parent_id"]
            while parent:
                parents.append(dict(nodes[parent]))
                parent = nodes[parent]["parent_id"]
            results.append(dict(nodes[key], similarity=score, parents=parents[::-1]))
        return results


def load_knowledge(path: Path | None, *, backend="local", build=False) -> PaperKnowledge:
    """Load an explicitly supplied snapshot. With path=None no service is contacted."""
    return PaperKnowledge(_records(_source(path)), backend=backend, build=build)
