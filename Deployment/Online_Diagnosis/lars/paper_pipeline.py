"""LARS Figure 7. Model decisions are constrained by Table 1 and checked in code."""
from __future__ import annotations

import json
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path

from Deployment.Offline_Setup.System_Analysis.lars.lcdr import COMPONENT_TO_LAYER, LAYERS
from .paper_cases import collect_evidence
from .paper_contracts import (
    Actions, Consistency, Cross, DraftActions, Local, Localization, Location, Matching, Plan, Verdict, ask,
)

ABLATIONS = ("full", "no-lfhi", "no-cross", "no-known", "no-hiom", "no-codegraph")
ALL_COMPONENTS = {cid: name for layer in LAYERS.values() for cid, name in layer["components"].items()}


@dataclass(frozen=True)
class Settings:
    tau: float = 0.90
    max_rounds: int = 2
    ablation: str = "full"
    strict: bool = False

    def __post_init__(self):
        if not 0 <= self.tau <= 1 or not 1 <= self.max_rounds <= 10:
            raise ValueError("tau must be in [0,1] and max_rounds in [1,10]")
        if self.ablation not in ABLATIONS:
            raise ValueError("Unknown ablation")


def _coverage(actual, expected):
    if len(actual) != len(set(actual)) or set(actual) != set(expected):
        raise ValueError("Expected exactly one item per requested ID: " + ", ".join(expected))


def _location(record):
    if record["layer"] not in LAYERS:
        raise ValueError("Choose one Table 1 layer ID")


def _components(record, expected):
    _coverage([x["component"] for x in record["components"]], expected)
    if any(x["status"] == "supported" and not x["evidence_ids"] for x in record["components"]):
        raise ValueError("Supported components need current evidence")


def _consistency(record):
    if record["conflict"] and not record["evidence_ids"]:
        raise ValueError("A conflict must cite current observations")


def _manual_context(m):
    # Do not disclose storage pointers, file metadata or signed links to the LLM.
    def fields(node):
        return {k: node[k] for k in ("id", "title", "text", "revision", "version", "page")}
    return {**fields(m), "parents": [fields(parent) for parent in m["parents"]]}


def _localization(record, eligible):
    predicted = [record["primary"]["component"]]
    predicted.extend(item["component"] for item in record["joint_causes"])
    if len(predicted) != len(set(predicted)) or set(predicted) - set(eligible):
        raise ValueError("Select distinct components from eligible_components")


def _cross_findings(record):
    _coverage(list(record["layer_findings"]), list(LAYERS))
    _coverage(list(record["component_status"]), list(COMPONENT_TO_LAYER))


def _verdict(record, components, statuses):
    if record["supported"] and any(statuses[c] != "supported" for c in components):
        raise ValueError("Only supported components may be confirmed. Otherwise report a provisional mechanism.")
    blocking = record["blocking_evidence"]
    if set(blocking).intersection(record["additional_evidence"]):
        raise ValueError("Keep blocking and optional evidence distinct")
    incomplete = (not record["links_to_symptom"] or
                  any(link["status"] == "unverified" for link in record["causal_links"]))
    if record["supported"] and (blocking or incomplete):
        raise ValueError("A supported mechanism needs verified causal links and no blocking gaps")
    if not record["supported"] and not blocking:
        raise ValueError("Identify the specific missing link preventing confirmation")
    if not blocking and record["safe_log_queries"]:
        raise ValueError("Only probe blocking gaps")
    if not record["alternatives"] and not record.get("no_alternatives_reason"):
        raise ValueError("Evaluate competing explanations or state why none are plausible")
    if record["alternatives"] and record.get("no_alternatives_reason"):
        raise ValueError("Provide alternatives or explain their absence, not both")
    if any(a["disposition"] == "rejected" and not a["evidence_ids"] for a in record["alternatives"]):
        raise ValueError("Rejected alternatives require current evidence IDs")


def evidence_supported(verdict):
    """§4.3.3: verify the primary chain independently of open alternatives."""
    if not (verdict["supported"] and verdict["components"] and verdict["root_cause"]
            and verdict["evidence_ids"] and verdict["causal_links"] and verdict["links_to_symptom"]
            and not verdict["blocking_evidence"]
            and all(link["status"] == "supported" for link in verdict["causal_links"])):
        return False
    if not verdict["alternatives"]:
        return bool(verdict.get("no_alternatives_reason"))
    return all(
        a.get("hypothesis") and a.get("basis") and (
            a["disposition"] == "unresolved" or
            (a["disposition"] == "rejected" and a.get("evidence_ids"))
        ) for a in verdict["alternatives"]
    )


def _cross_selection(records, hits, kind):
    """Take one hit per component before second hits; bound each source to 35 distinct records."""
    ranked = zip_longest(*(refs[kind] for refs in hits.values()))
    selected = {}
    for tier in ranked:
        for key in tier:
            if key is not None:
                selected[key] = records[key]
                if len(selected) == len(ALL_COMPONENTS):
                    return selected
    return selected


def select_known(candidates, matches, tau):
    """Cosine ranks the pool. Only semantic score AND pattern decide reuse."""
    _coverage([m["id"] for m in matches], [row["id"] for row in candidates])
    passing = {m["id"]: m["score"] for m in matches if m["same_pattern"] and m["score"] >= tau}
    return max((r for r in candidates if r["id"] in passing),
               key=lambda row: passing[row["id"]], default=None)


def _inputs(case, observations):
    fields = ("id", "text", "source_component", "timestamp", "event_type", "paired_id",
              "chain_id", "thread", "replay", "end_timestamp", "series_type", "matching_lines",
              "observed_through")
    sources, chains, rows = {}, {}, []
    for item in observations:
        row = {k: item[k] for k in fields if k in item}
        if item.get("source"):
            row["source_id"] = sources.setdefault(item["source"], f"log{len(sources) + 1}")
        if item.get("chain_id"):
            chains.setdefault(item["chain_id"], {})[item["event_type"]] = item["id"]
        rows.append(row)
    hops = ("request", "route_reply", "dispatch", "receive")
    return {"LCDRs": LAYERS, "symptoms": case["symptoms"],
            "observations": rows,
            "transaction_paths": [{hop: chain[hop] for hop in hops if hop in chain}
                                  for chain in chains.values()],
            "evidence_guide": (
                "Each source_id denotes one log, not an entire component. Compare the same operation, "
                "instance, time window and scope. Cluster totals cannot establish one worker's progress. "
                "An event_count is a number of matching lines, never a sampled quantity. Numeric "
                "values describe only the named field. Separate observed events from inferred links. "
                "source_component is the recorder, not necessarily the origin. paired_id links "
                "records with the same transaction key and close timestamps across components. "
                "chain_id groups request and reply hops. Compare both ends, event order and intervening "
                "state. Clocks may differ. A match does not prove causation. Thread aliases are scoped "
                "to a log and may be reused across restarts. Series count matching log lines, including "
                "marked replay events at their original times. Coverage may be discontinuous. Do not "
                "treat log silence as a blocked thread, a configured value as measured behavior, "
                "a fallback as a failed operation, or a later crash as the initial trigger."),
            "software_version": case.get("version"), "manual_revision": case.get("revision")}


class Diagnosis:
    def __init__(self, client, knowledge, graph, *, root: Path, excluded: set[str],
                 settings: Settings = Settings()):
        self.client, self.knowledge, self.graph = client, knowledge, graph
        self.root, self.excluded = root, set(excluded)
        self.settings = settings

    def _history(self, case, current):
        cfg = self.settings
        if cfg.ablation in ("no-hiom", "no-known"):
            return "bypassed", None
        candidates = self.knowledge.history(
            case["symptoms"], exclude_ids=self.excluded | {case["id"]},
            as_of=case.get("as_of"), include_lfhi=cfg.ablation != "no-lfhi",
        )
        if not candidates:
            if cfg.strict:
                raise ValueError("No eligible prior incidents for strict diagnosis")
            return "unassessed", None
        # The matcher sees no historical answers before making its decision.
        pool = [{k: row[k] for k in ("id", "symptoms", "evidence")} for row in candidates]
        result = ask(self.client, "known_novel", Matching,
                     "Compare symptoms AND diagnostic evidence for each prior incident. "
                     "Independently rate semantic agreement in [0,1] and determine whether "
                     "the failure pattern is the same. Return each id once.",
                     {**current, "history": pool}, check=lambda obj: _coverage(
                         [m["id"] for m in obj["matches"]], [r["id"] for r in pool]))
        match = select_known(candidates, result["matches"], cfg.tau)
        return ("known", match) if match else ("novel", None)

    def _resources(self, case, scope, *, previous=None):
        prior = previous or {}
        manuals = {m["id"]: m for m in prior.get("manual_leaves", [])}
        edges = {e["evidence_ref"]: dict(e) for e in prior.get("code_edges", [])}
        hits = dict(prior.get("retrieval_by_component", {}))
        cfg = self.settings
        for cid, name in scope.items():
            if cid in hits:
                continue
            query = f"{cid} {name} {case['symptoms']}"
            hits[cid] = {"manual": [], "graph": []}
            if cfg.ablation != "no-hiom":
                for m in self.knowledge.manual(query, version=case.get("version"),
                                               revision=case.get("revision"), top_k=10):
                    manuals[m["id"]] = _manual_context(m)
                    hits[cid]["manual"].append(m["id"])
            if cfg.ablation != "no-codegraph":
                for edge in self.graph.search(query, components=[cid], top_k=10):
                    ref = edge["evidence_ref"]
                    item = edges.setdefault(ref, {k: edge[k] for k in
                                                  ("source", "target", "relation", "evidence_ref")})
                    for key in ("matched_components", "call_paths"):
                        if key in edge:
                            values = list(item.get(key, []))
                            for value in edge[key]:
                                if value not in values:
                                    values.append(value)
                            item[key] = values
                    hits[cid]["graph"].append(ref)
        if previous is not None:
            manuals = _cross_selection(manuals, hits, "manual")
            edges = _cross_selection(edges, hits, "graph")
            hits = {cid: {"manual": [k for k in refs["manual"] if k in manuals],
                          "graph": [k for k in refs["graph"] if k in edges]}
                    for cid, refs in hits.items()}
        if cfg.strict:
            if cfg.ablation != "no-hiom" and not manuals:
                raise ValueError("Strict diagnosis found no version-matched manual leaves")
            if cfg.ablation != "no-codegraph" and not edges:
                raise ValueError("Strict diagnosis found no relevant graph relationships")
        return {"manual_leaves": list(manuals.values()), "code_edges": list(edges.values()),
                "retrieval_by_component": hits}

    def _resource_gaps(self, case, context):
        gaps = []
        if not context["manual_leaves"] and self.settings.ablation != "no-hiom":
            gaps.append("no_applicable_manual")
        if not context["code_edges"] and self.settings.ablation != "no-codegraph":
            gaps.append("no_code_graph_matches")
        if self.graph.truncated:
            gaps.append("code_graph_results_truncated")
        if context["manual_leaves"] and not (case.get("revision") and case.get("version")):
            gaps.append("manual_applicability_unverified")
        return gaps

    def run(self, case):
        cfg = self.settings
        self.graph.truncated = False
        observed = list(case["evidence"])
        if not observed or len({x["id"] for x in observed}) != len(observed):
            raise ValueError("Unique current observation IDs are required")
        report = {"id": case["id"], "observations": observed,
                  "resource_gaps": [], "remediation": None, "draft_remediation": None}
        follow_up = None
        for round_no in range(1, cfg.max_rounds + 1):
            current = _inputs(case, observed)
            if follow_up:
                current["previous_hypothesis_to_retest"] = follow_up
            layer = ask(self.client, "layer_location", Location,
                        "Select the most likely initial failure layer from the LCDRs using "
                        "the symptoms and observations. Compare layers using event order, repeated "
                        "transaction links and state changes. Distinguish the earliest plausible "
                        "source of a fault from the layer reporting its downstream effect. "
                        "Use a layer ID as the value of layer.",
                        current, check=_location)["layer"]
            scope = LAYERS[layer]["components"]
            classification, match = self._history(case, current)
            context = {**current, "initial_layer": layer, "required_components": list(scope),
                       "classification": classification}
            gaps = []
            if (not case.get("as_of") and self.knowledge.status()["history_available"]
                    and classification != "bypassed"):
                gaps.append("history_cutoff_unverified")
            if classification == "unassessed":
                gaps.append("no_eligible_history")
            history_gaps = list(gaps)
            if match:
                context["matched_history"] = {k: match[k] for k in
                                              ("id", "symptoms", "evidence", "root_cause", "remediation")}
            else:
                context.update(self._resources(case, scope))
                gaps.extend(self._resource_gaps(case, context))
                context["resource_gaps"] = gaps
                context["plan"] = ask(self.client, "diagnostic_steps", Plan,
                    "Plan up to six concise read-only checks covering all required components using available evidence, "
                    "manual prerequisites and actual call relationships. Identify missing sources. "
                    "Never assume that an absent source or record rules a cause out.", context)
            local = ask(self.client, "local_rca", Local,
                        "Assess every required component exactly once. Follow the diagnostic plan "
                        "or test the matched historical mechanism against current evidence. "
                        "Trace ordered state changes within a transaction, worker and service lifetime. "
                        "For a recurring operation that disappears, compare its last entry, possible "
                        "exit, wait, wakeup and next work on the same worker. Test a scheduling or "
                        "timing fault against normal inactivity and logging gaps. Assess other "
                        "explanations only if they can affect that operation in that window. "
                        "Distinguish positive evidence for the origin from a downstream effect. "
                        "Mark insufficient evidence unresolved. An unobserved peer alone does not "
                        "invalidate a supported chain.",
                        context, check=lambda obj: _components(obj, scope))
            review = {**current, "initial_layer": layer, "local": local, "resource_gaps": gaps}
            cross = False
            if cfg.ablation != "no-cross":
                conflict = ask(self.client, "local_cross", Consistency,
                    "Test whether the local findings conflict with current evidence. Compare each "
                    "explanation with upstream and downstream observations, both ends of linked "
                    "transactions, intervening state changes and supplied call paths. Does the "
                    "local account mistake a downstream reporter for the origin or contradict "
                    "observed behavior in another layer? If so set conflict=true, identify the "
                    "contradiction and cite the relevant observation IDs. Explicitly explain "
                    "any failure at a cross-layer boundary that the local cause cannot account for. "
                    "Test whether an apparently healthy peer could repeatedly forward invalid data. "
                    "Successful dispatch alone does not establish payload integrity. Explain "
                    "consistency otherwise. Mere proximity, a static dependency, another layer's "
                    "presence or missing data alone is not a conflict. Verify whether the proposed "
                    "mechanism accounts for the transitions seen by the other layers.",
                    {**review, "code_edges": context.get("code_edges", [])},
                    check=_consistency)
                cross = conflict["conflict"]
                review["consistency"] = conflict
            if cross:
                resources = self._resources(case, ALL_COMPONENTS, previous=context)
                context = {**context, **resources, "required_components": list(ALL_COMPONENTS)}
                if "plan" in context:
                    context["initial_layer_plan"] = context.pop("plan")
                gaps = history_gaps + self._resource_gaps(case, context)
                context["resource_gaps"] = review["resource_gaps"] = gaps
                ratings = ask(self.client, "cross_rca", Cross,
                    "Reconsider all layers, comparing plausible origins with downstream observations "
                    "and testing each boundary in repeated transaction paths. Distinguish a producer "
                    "error, an incompatible transformation by an intermediary and a receiver defect. "
                    "During a transition, test format/version compatibility without assuming actual versions. "
                    "Use the expanded manual and call paths. Give one short finding per layer and "
                    "one status per component across all nine layers and 35 components. "
                    "Mark uncertain components unresolved.", {**context, **review}, check=_cross_findings)
                review.update(ratings)
                statuses = ratings["component_status"]
            else:
                statuses = {item["component"]: item["status"] for item in local["components"]}

            comparison = self._localize(context, review, statuses)
            localization = [comparison["primary"], *comparison["joint_causes"]]
            components = [item["component"] for item in localization]
            diagnosis_input = {**context, **review, "component_status": statuses,
                               "localization": comparison}
            verdict = ask(self.client, "cross_synthesis" if cross else "local_synthesis", Verdict,
                "Explain ONE most likely failure mechanism for the primary component and any joint "
                "contributors, even if unconfirmed. In root_cause give the affected operation, "
                "failure_mode and symptom_effect as short phrases. Never substitute a list of components, an abstention or a "
                "symptom alone. Compare against the strongest alternative. Explain the missing "
                "prerequisite for progress. If uncertain, give a falsifiable provisional explanation. Treat the rank "
                "and any previous hypothesis as proposals, never evidence. Retest them against new "
                "observations. Cite exact IDs for each causal link, ordered from the suspected origin "
                "to the initial symptom. Mark an inferred link unverified and specify its missing test. "
                "Evidence for an unverified link is context only. Evaluate major plausible alternatives "
                "only. Reject with evidence or mark unresolved. If none, explain in no_alternatives_reason. "
                "Set supported=true only for a complete verified chain to the symptom, all selected "
                "components supported and no blocking gaps. An alternative blocks confirmation only if "
                "it prevents identifying the origin. Put such gaps and missing essential links in "
                "blocking_evidence. Put optional corroboration in additional_evidence. Do not require "
                "logs for unrelated peers or an entire knowledge base. Static paths alone cannot prove "
                "runtime behavior. For blocking gaps only, give up to five distinct literal ASCII log "
                "phrases or identifiers to distinguish hypotheses, or [] if no safe probe is useful. "
                "Use the observed operation names, transaction IDs and transition markers when available. "
                "Limit each evidence list to the most diagnostic IDs. "
                "Do not propose fixes here. Use concise JSON.",
                diagnosis_input, check=lambda obj: _verdict(obj, components, statuses))
            verdict["components"] = components
            accepted = evidence_supported(verdict)
            report.update(initial_layer=layer, classification=classification,
                          route="cross" if cross else "local", resource_gaps=gaps,
                          localization=localization, comparison=comparison["comparison"],
                          consistency=review.get("consistency"), verdict=verdict,
                          proposed_components=components,
                          status="supported" if accepted else "unresolved", rounds=round_no)
            if accepted:
                report["stop_reason"] = "supported"
                report["remediation"] = ask(self.client, "remediation", Actions,
                    "Propose remediation for this supported diagnosis for engineer review. Include version "
                    "constraints, preconditions, reversible actions, verification and rollback risks. "
                    "Never claim execution. No destructive commands. Separate proposals from observations.",
                    {**diagnosis_input, "diagnosis": verdict})
                return report
            terms = verdict["safe_log_queries"]
            if not terms or round_no == cfg.max_rounds:
                report["stop_reason"] = "no_safe_probe" if not terms else "budget_exhausted"
                break
            seen = {x["id"] for x in observed}
            new = collect_evidence(self.root, case["id"], terms, exclude_ids=seen,
                                   observed=observed, limit=5)
            if not new:
                report["stop_reason"] = "no_new_evidence"
                break
            observed.extend(new)
            observed.sort(key=lambda row: (row["timestamp"], row["id"]))
            follow_up = {"hypothesis": verdict["root_cause"], "blocking_evidence": verdict["blocking_evidence"],
                         "new_observations": [row["id"] for row in new]}

        report["draft_remediation"] = ask(self.client, "draft_remediation", DraftActions,
            "The leading hypothesis remains UNCONFIRMED. Draft an engineer-review proposal only. "
            "Cite observations. Begin with read-only checks that resolve the blocking gaps. For each "
            "proposed action, state the concrete finding and applicability checks required BEFORE it "
            "could be considered. For a plausible defect, specify a conditional correction to the "
            "affected operation and a regression test that reproduces the original trigger. State "
            "which observation would disprove it. If no correction is defensible, give targeted "
            "diagnostics only. Do not substitute generic escalation for a concrete check. "
            "Give up to four concise items per list and put exact observation IDs in evidence_ids. "
            "Include measurable recovery checks, risks and rollback or stop conditions. No commands, "
            "irreversible changes, execution claims, invented parameters or unsupported version claims.",
            {**diagnosis_input, "unconfirmed_hypothesis": verdict})
        return report

    def _localize(self, context, review, statuses):
        rejected = {cid for cid, status in statuses.items() if status == "rejected"}
        scope_ids = context["required_components"]
        eligible = [cid for cid in scope_ids if cid not in rejected]
        if not eligible:
            eligible = list(scope_ids)
        return ask(self.client, "component_localization", Localization,
            "Fill primary with exactly one component from eligible_components: the most likely "
            "origin given the observations, even when the mechanism is unresolved or evidence weak. "
            "Discuss competing explanations only in comparison. Compare the primary prediction "
            "with its strongest alternative. Use joint_causes=[] unless there is positive evidence "
            "that another component contributed to the SAME failure mechanism alongside primary. "
            "For each such contributor cite observations and explain their interaction in joint_effect. "
            "An alternative that cannot be ruled out is not a joint cause. Do not list the scope. "
            "Weigh component roles, the operations that failed, transaction endpoints, event "
            "order and state changes. Distinguish the likely origin from downstream effects. "
            "Rank by which hypothesis explains both the earliest anomaly and loss of progress "
            "with the fewest unsupported steps. For linked operations compare each sender, "
            "intermediary and receiver. Check causal direction against independent transactions. "
            "A component can remain available while producing incorrect data. For apparent stalls "
            "separate a worker's own timeline from configuration and unrelated background activity. "
            "Do not select by list order, log volume, symptom location or recorder alone. "
            "Cite exact current observation IDs and give each selection a confidence in [0,1]. "
            "If closely tied, make your best comparative choice, explain the uncertainty and "
            "use low confidence. If every hypothesis was rejected, explicitly describe that "
            "conflict and give the least contradicted prediction at low confidence. "
            "Localization does not confirm a root cause or authorize remediation.",
            {**context, **review, "component_status": statuses, "eligible_components": eligible,
             "layer_findings": review.get("layer_findings", {})},
            check=lambda obj: _localization(obj, eligible))


def prediction(report):
    v = report["verdict"]
    mechanism = v["root_cause"]
    hypothesis = " → ".join(mechanism[key] for key in ("operation", "failure_mode", "symptom_effect"))
    supported = report["status"] == "supported"
    modules = [item["component"] for item in report["localization"]]
    cited = set(v["evidence_ids"])
    for item in report["localization"]:
        cited.update(item["evidence_ids"])
    if report["consistency"]:
        cited.update(report["consistency"]["evidence_ids"])
    for entry in v["alternatives"] + v["causal_links"]:
        cited.update(entry["evidence_ids"])
    if report["draft_remediation"]:
        cited.update(report["draft_remediation"]["evidence_ids"])
    references = set(cited)
    chains = {row["chain_id"] for row in report["observations"]
              if row["id"] in cited and row.get("chain_id")}
    for item in report["observations"]:
        if item.get("chain_id") in chains:
            references.add(item["id"])
        if item["id"] in cited and item.get("paired_id"):
            references.add(item["paired_id"])
    return {"id": report["id"], "modules": modules,
            "localization": report["localization"], "comparison": report["comparison"],
            "local_cross": report["consistency"],
            "localization_status": "predicted" if modules else "unresolved",
            "root_cause_status": report["status"],
            "proposed_components": report["proposed_components"],
            "initial_layer": report["initial_layer"], "route": report["route"],
            "classification": report["classification"], "resource_gaps": report["resource_gaps"],
            "stop_reason": report["stop_reason"], "model": report.get("model"),
            "most_likely_root_cause": hypothesis, "root_cause_confidence": v["confidence"],
            "root_cause_evidence_ids": v["evidence_ids"],
            "causal_links": v["causal_links"], "alternatives": v["alternatives"],
            "blocking_evidence": v["blocking_evidence"], "additional_evidence": v["additional_evidence"],
            "draft_remediation": report["draft_remediation"],
            "root_cause": hypothesis if supported else "",
            "resolution": json.dumps(report["remediation"], ensure_ascii=False) if supported else "",
            "confidence": v["confidence"] if supported else 0.0,
            "evidence": [{"ref": x["id"], "cited": x["id"] in cited, **{k: x[k] for k in
                          ("source", "offset", "kind", "source_component", "timestamp",
                           "event_type", "paired_id", "chain_id", "thread", "replay",
                           "end_timestamp", "end_offset", "series_type", "matching_lines") if k in x},
                          **({"summary": x["text"]} if x["kind"] == "series" else {})}
                         for x in report["observations"] if x["id"] in references],
            "errors": [] if supported else [report["stop_reason"]]}
