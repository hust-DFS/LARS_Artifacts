"""RCACopilot §4.2.2 similarity, with the Top-10 cutoff from LARS §6.1."""
import heapq
import json
import math

from Deployment.Offline_Setup.Incidents_Analysis.lars.paper_retrieval import TOP_K, _time_us
from Deployment.Online_Diagnosis.lars.paper_cases import CASE_IDS


def _distances(db, query, keys):
    # Read the stored embeddings by ID, bypassing the shared cosine index's Top-K.
    remote = db.remote
    for start in range(0, len(keys), 128):
        batch = keys[start:start + 128]
        records = remote.client.query(
            collection_name=remote.collections["history"],
            filter="id in " + json.dumps(batch, ensure_ascii=False),
            output_fields=["id", "vector"], consistency_level="Strong",
        )
        pending = set(batch)
        for record in records:
            key = record["id"]
            if key not in pending:
                raise ValueError("Unexpected or duplicate Milvus history ID")
            pending.remove(key)
            distance = math.dist(query, record["vector"])
            if not math.isfinite(distance):
                raise ValueError("Non-finite Milvus history distance")
            yield key, distance
        if pending:
            raise ValueError("Missing Milvus history vectors")


def history_ages(db, as_of, half_life_days):
    if not as_of or not half_life_days or not math.isfinite(half_life_days) or half_life_days <= 0:
        raise ValueError("Supply --as-of and finite positive --half-life-days")
    cutoff = _time_us(as_of)
    history = db.tables["history"]
    ages = {}
    for key, row in history.items():
        stamp = _time_us(row["timestamp"])
        if key.strip() not in CASE_IDS and 0 < stamp < cutoff:
            ages[key] = (cutoff - stamp) / 86_400_000_000
    if not ages:
        raise ValueError("RCACopilot requires eligible time-stamped historical incidents")

    return ages


def history_context(db, symptoms, as_of, half_life_days):
    """Apply exponential time decay to each eligible incident before selecting Top-K."""
    ages = history_ages(db, as_of, half_life_days)
    history = db.tables["history"]
    # Rank by negative log similarity so very old incidents remain ordered even
    # when exp(-alpha * age) would round to zero. Break exact ties by incident ID.
    query = db._query(symptoms)
    penalties = ((math.log1p(distance) + math.log(2) * ages[key] / half_life_days, key)
                 for key, distance in _distances(db, query, list(ages)))
    best = heapq.nsmallest(TOP_K, penalties)
    fields = ("id", "timestamp", "symptoms", "evidence", "components", "root_cause", "remediation")
    return [{**{k: history[key][k] for k in fields}, "weighted_similarity": math.exp(-penalty)}
            for penalty, key in best]
