"""CIRCA for LARS (Li et al., KDD 2022, DOI 10.1145/3534678.3539041).

rank() takes one record with optional string "id" and two required fields.

* calls is a list of [caller, callee] pairs of LCDR IDs C1..C35. Use [] for
  independent components. The architecture must be acyclic.
* metrics is a nonempty list of objects. Each has a unique string "metric",
  its owning "component", a "kind" (T traffic, S saturation, L latency,
  E errors), and "values" with 126 finite one-minute samples in order from
  -120 through +5 relative to detection at minute 0. For a derived metric,
  "also" lists additional [component, kind] pairs used in its derivation.

Returns a ranking of indicators. No labels, text interpretation, or LLM calls.
"""

from graphlib import CycleError, TopologicalSorter
import math

import numpy as np

from Deployment.Offline_Setup.System_Analysis.lars.lcdr import COMPONENT_TO_LAYER


def _component(value):
    if not isinstance(value, str) or value not in COMPONENT_TO_LAYER:
        raise ValueError("Expected an LCDR component ID C1..C35")
    return value


def _slot(component, kind):
    if kind not in ("T", "S", "L", "E"):
        raise ValueError("Metric kind must be T, S, L or E")
    return _component(component), kind


def _pairs(rows, name):
    if not isinstance(rows, list):
        raise ValueError(f"{name} must be a list")
    for row in rows:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError(f"Invalid pair in {name}")
        yield row


def _parse(record):
    if not isinstance(record, dict) or set(record) - {"id", "calls", "metrics"}:
        raise ValueError("Expected one CIRCA record with calls and metrics")
    if "id" in record and (not isinstance(record["id"], str) or not record["id"].strip()):
        raise ValueError("Invalid case ID")
    calls = set()
    for src, dst in _pairs(record.get("calls"), "calls"):
        pair = _component(src), _component(dst)
        if src == dst or pair in calls:
            raise ValueError("Duplicate or self-referential call")
        calls.add(pair)

    rows = record.get("metrics")
    if not isinstance(rows, list) or not rows:
        raise ValueError("CIRCA needs real monitoring series")
    values, owners, mapping = {}, {}, {}
    for row in rows:
        if not isinstance(row, dict) or set(row) - {"metric", "component", "kind", "values", "also"}:
            raise ValueError("Invalid monitoring record")
        key = row.get("metric")
        if not isinstance(key, str) or not key.strip() or key != key.strip() or key in values:
            raise ValueError("Metric names must be distinct, nonempty and trimmed")
        slots = {_slot(row.get("component"), row.get("kind"))}
        for comp, kind in _pairs(row.get("also", []), "also"):
            slot = _slot(comp, kind)
            if slot in slots:
                raise ValueError("Duplicate meta metric assignment")
            slots.add(slot)
        series = row.get("values")
        if (not isinstance(series, list) or len(series) != 126
                or any(type(x) not in (int, float) or not math.isfinite(x) for x in series)):
            raise ValueError(f"{key} needs 126 finite numbers from minute -120 to +5")
        owners[key] = row["component"]
        mapping[key] = slots
        values[key] = np.asarray(series, dtype=float)
    return calls, values, owners, mapping


def _order(parents):
    # Stable order matters when an observation measures several meta metrics.
    try:
        return tuple(TopologicalSorter({k: sorted(parents[k]) for k in sorted(parents)}).static_order())
    except CycleError as exc:
        raise ValueError("CIRCA requires an acyclic causal graph") from exc


def _structural_graph(calls, mapping):
    """Algorithm 1. Lift the architecture to a skeleton and plug in observations."""
    components = {c for pair in calls for c in pair}
    components.update(c for slots in mapping.values() for c, _ in slots)
    skeleton = {}
    for c in components:
        for i, kind in enumerate("TSLE"):
            skeleton[c, kind] = {(c, parent) for parent in "TSLE"[:i]}
    for caller, callee in calls:
        skeleton[callee, "T"].add((caller, "T"))
        for kind in ("L", "E"):
            skeleton[caller, kind].add((callee, kind))

    order = _order(skeleton)
    index = {slot: i for i, slot in enumerate(order)}
    direct = {slot: set() for slot in order}
    derived = {slot: set() for slot in order}
    for key, slots in mapping.items():
        last = max(slots, key=index.get)
        (direct if len(slots) == 1 else derived)[last].add(key)

    parents = {key: set() for key in mapping}
    proxies = {}
    for slot in order:
        upstream = set().union(*(proxies[p] for p in skeleton[slot]))
        for key in derived[slot]:
            for previous in mapping[key] - {slot}:
                parents[key].update(proxies[previous])
            upstream.add(key)
        for key in direct[slot]:
            parents[key].update(upstream)
        observed = direct[slot].copy()
        if slot[1] == "E":
            for p in skeleton[slot]:
                if p[1] == "E":
                    observed.update(proxies[p])
        # Bypass unmeasured meta metrics without breaking propagation paths.
        proxies[slot] = observed or upstream
    return parents


def _rht(y, predictors):
    # §5.1.1 uses [-120, -10] and (-5, +5]. Five intervening points are unused.
    train, test = slice(0, 111), slice(116, 126)
    if not predictors:
        residual = y
    else:
        x = np.column_stack(predictors)
        from sklearn.svm import SVR
        fit = SVR(kernel="sigmoid").fit(x[train], y[train])
        residual = y - fit.predict(x)
    # Eq. 3 is undefined at zero variance. Bound the denominator at roundoff
    # scale using only normal data, including for exactly predictable metrics.
    floor = math.sqrt(np.finfo(float).eps) * max(1.0, np.abs(y[train]).max())
    scale = max(residual[train].std(), floor)
    z = np.abs((residual[test] - residual[train].mean()) / scale)
    return float(z.max())


def _adjust(parents, raw):
    """Algorithm 2. Stop at each first anomalous descendant, using raw scores."""
    children = {key: set() for key in parents}
    for key, direct in parents.items():
        for parent in direct:
            children[parent].add(key)
    bonus = {}
    for key in reversed(_order(parents)):
        bonus[key] = max((max(raw[c], bonus[c]) if raw[c] < 3 else raw[c]
                          for c in children[key]), default=0.0)
    return {key: score + bonus[key] if score >= 3 else score for key, score in raw.items()}


def rank(record: dict) -> list[dict]:
    """Rank observed metrics by adjusted score."""
    try:
        calls, series, owners, mapping = _parse(record)
        parents = _structural_graph(calls, mapping)
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            raw = {k: _rht(y, [series[p] for p in sorted(parents[k])])
                   for k, y in series.items()}
            scores = _adjust(parents, raw)
    except (OverflowError, FloatingPointError, np.linalg.LinAlgError) as exc:
        raise ValueError("Unusable monitoring scale or regression failure") from exc
    if any(not math.isfinite(s) for s in scores.values()):
        raise ValueError("Non-finite CIRCA score")
    return [{"metric": k, "component": owners[k], "raw_score": raw[k],
             "score": scores[k], "parents": sorted(parents[k])}
            for k in sorted(scores, key=lambda k: (-scores[k], k))]
