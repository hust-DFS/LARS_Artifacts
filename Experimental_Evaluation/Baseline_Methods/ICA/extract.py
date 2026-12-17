"""Extract ICA history from independent PRB records using local QA checkpoints."""
from __future__ import annotations

import json
from pathlib import Path
import re

from Deployment.Offline_Setup.Incidents_Analysis.lars.paper_retrieval import (
    _records, _required, _time_us,
)
from Deployment.Online_Diagnosis.lars.paper_cases import CASE_IDS

TASKS = {
    "root_cause": ("root_cause_document", "What caused {}?"),
    "remediation": ("resolution_document", "What action resolved {}?"),
}


def _reader(path):
    """Read four overlapping windows at a time, limiting answers to 32 tokens."""
    if not path.is_dir():
        raise ValueError("Supply a local QA checkpoint directory")
    from transformers import AutoTokenizer, AutoModelForQuestionAnswering
    import torch
    tokenizer = AutoTokenizer.from_pretrained(str(path), use_fast=True, local_files_only=True,
                                              trust_remote_code=False)
    if not tokenizer.is_fast:
        raise ValueError("QA requires a fast tokenizer for passage offsets")
    model = AutoModelForQuestionAnswering.from_pretrained(
        str(path), use_safetensors=True, local_files_only=True, trust_remote_code=False).eval()

    @torch.inference_mode()
    def answer(question, text):
        limit = min(384, tokenizer.model_max_length, model.config.max_position_embeddings)
        if len(tokenizer.encode(question)) + 100 >= limit:
            raise ValueError("Subject too long for QA window")
        data = tokenizer(question, text, truncation="only_second", max_length=limit,
                         stride=96, padding=True, return_offsets_mapping=True,
                         return_overflowing_tokens=True, return_tensors="pt")
        offsets = data.pop("offset_mapping")
        data.pop("overflow_to_sample_mapping")
        best = (0., "")
        for base in range(0, len(offsets), 4):
            pred = model(**{k: v[base:base+4] for k, v in data.items()})
            for i, (left, right) in enumerate(zip(pred.start_logits, pred.end_logits), base):
                ix = [j for j, seq in enumerate(data.sequence_ids(i)) if seq == 1]
                if not ix:
                    continue
                start, end = left[ix].softmax(0), right[ix].softmax(0)
                scores = (start[:, None] * end[None, :]).triu().tril(31)
                a, b = divmod(int(scores.argmax()), len(ix))
                span = text[int(offsets[i, ix[a], 0]):int(offsets[i, ix[b], 1])].strip()
                if span and float(scores[a, b]) > best[0]:
                    best = float(scores[a, b]), span
        return best
    return answer


def _strings(row, field):
    items = row.get(field, [])
    if not isinstance(items, list) or any(not isinstance(s, str) or not s.strip() for s in items):
        raise ValueError(f"{field} must be an array of nonempty strings")
    return [s.strip() for s in items]


def _eligible(records, cutoff):
    """Never send evaluation cases or future incident text into a reader."""
    seen = set()
    for row in records:
        if not isinstance(row, dict):
            raise ValueError("Expected a PRB object per line")
        if row.get("split") not in ("train", "history"):
            continue
        key = _required(row, "id").strip()
        if key in CASE_IDS or not 0 < _time_us(row.get("timestamp")) < cutoff:
            continue
        if key in seen:
            raise ValueError("Duplicate PRB ID")
        seen.add(key)
        subject = _required(row, "subject")
        for host in sorted(_strings(row, "hosts"), key=len, reverse=True):
            subject = re.sub(r"(?<!\w)" + re.escape(host) + r"(?!\w)", " ", subject, flags=re.I)
        symptom = " ".join(subject.split())
        summary = row.get("summary", "")
        if not symptom or not isinstance(summary, str):
            raise ValueError("Check the PRB subject and summary")
        parts = [_required(row, "investigation"), *_strings(row, "topics"), summary]
        item = dict(id=key, split=row["split"], timestamp=row["timestamp"],
                    symptoms=symptom, evidence="\n".join(p for p in parts if p.strip()),
                    components=_strings(row, "components"), spans={k: {} for k in TASKS})
        if not item["components"]:
            raise ValueError("Provide the historical component IDs")
        yield item, {k: _required(row, field) for k, (field, _) in TASKS.items()}


def extract(records, as_of, checkpoints):
    """Pool matching spans by maximum confidence across sequential readers."""
    cutoff = _time_us(as_of)
    if cutoff <= 0:
        raise ValueError("Expected positive ISO cutoff")
    pairs = list(_eligible(records, cutoff))
    if not pairs or not checkpoints:
        raise ValueError("Supply eligible PRB records and at least one QA checkpoint")
    for path in checkpoints:
        answer = _reader(path)
        for item, passages in pairs:
            for key, (_, template) in TASKS.items():
                score, text = answer(template.format(item["symptoms"]), passages[key])
                if not text.strip() or not 0 < score <= 1 or text not in passages[key]:
                    raise ValueError("QA failed to return an extractive span")
                spans = item["spans"][key]
                canonical = " ".join(text.casefold().split())
                if canonical not in spans or score > spans[canonical]["score"]:
                    spans[canonical] = dict(text=text, score=score)
        del answer
    history = []
    for item, _ in pairs:
        for key, spans in item["spans"].items():
            ranked = sorted(spans.values(), key=lambda x: -x["score"])
            item["spans"][key] = ranked
            item[key] = ranked[0]["text"]
        history.append(item)
    data = {"history": history}
    _records(data)
    return data


def extract_file(source: Path, output: Path, as_of: str, checkpoints):
    """Convert independent PRB JSONL to a new LARS history snapshot."""
    if output.exists():
        raise FileExistsError(output)
    with source.open(encoding="utf-8-sig") as stream:
        data = extract((json.loads(s) for s in stream if s.strip()), as_of, checkpoints)
    with output.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, allow_nan=False)
