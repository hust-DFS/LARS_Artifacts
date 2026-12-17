"""Local ICA embeddings. No remote downloads or online inference."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import re

import numpy as np


def tokens(text):
    return re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", text.lower())


def glove_encoder(path: Path, rows):
    """Stream only tokens used by the training graph. Repeated words count by TF."""
    needed = {t for row in rows for key in ("symptoms", "root_cause", "remediation")
              for t in tokens(row[key])}
    vectors = {}
    with path.open(encoding="utf-8-sig") as f:
        for line in f:
            word, _, numbers = line.rstrip().partition(" ")
            if word in needed:
                vectors[word] = np.asarray(numbers.split(), dtype=float)
                needed.remove(word)
                if not needed:
                    break

    def encode(texts):
        out = []
        for text in texts:
            counts = Counter(t for t in tokens(text) if t in vectors)
            if not counts:
                raise ValueError("A graph node has no tokens in the given GloVe vocabulary")
            out.append(np.average([vectors[t] for t in counts], axis=0,
                                  weights=list(counts.values())))
        return np.stack(out)
    return encode


def roberta_encoder(directory: Path):
    """Mean pool contextual token states without padding, BOS or EOS."""
    try:
        import torch
        from transformers import RobertaModel, RobertaTokenizerFast
    except ImportError as exc:
        raise ValueError("Local RoBERTa requires torch and transformers") from exc
    if not directory.is_dir():
        raise ValueError("Supply a local RoBERTa checkpoint directory")
    tokenizer = RobertaTokenizerFast.from_pretrained(str(directory), local_files_only=True)
    model = RobertaModel.from_pretrained(str(directory), local_files_only=True,
                                         use_safetensors=True).eval()
    limit = min(tokenizer.model_max_length, model.config.max_position_embeddings
                - model.config.pad_token_id - 1) - 2
    if limit <= 0:
        raise ValueError("Invalid RoBERTa context size")

    @torch.inference_mode()
    def encode(texts):
        rows = []
        for text in texts:
            ids = tokenizer.encode(text, add_special_tokens=False, verbose=False)
            if not ids:
                raise ValueError("No RoBERTa tokens")
            total = 0
            for start in range(0, len(ids), limit):
                chunk = tokenizer.build_inputs_with_special_tokens(ids[start:start + limit])
                states = model(input_ids=torch.tensor([chunk])).last_hidden_state[0, 1:-1]
                total = total + states.sum(dim=0)
            rows.append((total / len(ids)).cpu().numpy())
        return np.stack(rows)
    return encode


def cached_encoders(path: Path):
    """Read the node and search vectors keyed by the exact input text."""
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or any(not isinstance(data.get(k), dict)
                                         for k in ("node", "search")):
        raise ValueError("Embedding cache needs node and search dictionaries")

    def lookup(table):
        def encode(texts):
            rows = []
            for text in texts:
                row = data[table].get(text)
                if not isinstance(row, list) or any(type(x) not in (int, float) for x in row):
                    raise ValueError(f"Missing or invalid {table} embedding")
                rows.append(row)
            return np.asarray(rows, dtype=float)
        return encode
    return lookup("node"), lookup("search")
