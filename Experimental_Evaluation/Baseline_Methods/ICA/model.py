"""Saha & Hoi (ICSE-SEIP 2022) §§3.2–3.4, https://arxiv.org/pdf/2204.11598.

Inputs are pre-extracted LARS history records. Each target field is one merged
span. The caller excludes future and evaluation incidents before construction.
"""
from __future__ import annotations

from collections import defaultdict
import re

import numpy as np
from sklearn.cluster import AffinityPropagation, AgglomerativeClustering
from sklearn.metrics import silhouette_score
from scipy.cluster.hierarchy import cut_tree


def _encode(encoder, texts):
    result = np.asarray(encoder(texts), dtype=np.float64)
    if (result.ndim != 2 or result.shape[0] != len(texts) or not result.shape[1]
            or not np.isfinite(result).all() or (np.linalg.norm(result, axis=1) == 0).any()):
        raise ValueError("Expected one finite, nonzero vector per ICA text")
    return result


def _ward(points):
    """Choose a Ward cut by silhouette near the largest merge-distance gap."""
    x, index = np.unique(points, axis=0, return_inverse=True)
    index = index.ravel()
    if len(x) <= 2:
        return index
    tree = AgglomerativeClustering(n_clusters=None, distance_threshold=0, linkage="ward").fit(x)
    sizes = np.ones(2 * len(x) - 1)
    for i, (a, b) in enumerate(tree.children_):
        sizes[len(x) + i] = sizes[a] + sizes[b]
    linkage = np.column_stack([tree.children_, tree.distances_, sizes[len(x):]])
    elbow = len(x) - 1 - int(np.argmax(np.diff(tree.distances_)))
    cuts = range(max(2, elbow - 2), min(len(x), elbow + 3))
    labels = cut_tree(linkage, n_clusters=list(cuts)).T
    best = max(labels, key=lambda y: silhouette_score(x, y))
    return np.asarray(best[index], dtype=int)


def _affinity(points, seed):
    """Keep both exemplars when only two distinct outcomes are available."""
    vectors, index = np.unique(points, axis=0, return_inverse=True)
    index = index.ravel()
    if len(vectors) < 3:
        return index
    ap = AffinityPropagation(random_state=seed, damping=0.8, max_iter=500).fit(vectors)
    if (ap.labels_ < 0).any() or ap.n_iter_ == ap.max_iter:
        raise ValueError("ICA affinity propagation did not converge")
    return ap.labels_[index]


def _nodes(rows, key, encoder):
    """Share identical nodes across PRBs and retain the document-to-node edges."""
    texts = list(dict.fromkeys(r[key].strip() for r in rows))
    indices = {text: i for i, text in enumerate(texts)}
    node_ids = np.array([indices[r[key].strip()] for r in rows])
    return texts, node_ids, _encode(encoder, texts)


def _mean_neighbors(points, groups):
    # Each cluster is a clique with self-loops. D^(-1/2) A D^(-1/2) X equals
    # its mean, so a GCN can operate on one vector per clique without dense A.
    counts = np.bincount(groups)
    means = np.zeros((len(counts), points.shape[1]))
    np.add.at(means, groups, points)
    return means / counts[:, None]


def _softmax(scores):
    mass = np.exp(scores - scores.max(axis=-1, keepdims=True))
    return mass / mass.sum(axis=-1, keepdims=True)


def _train(source, target, links, src_count, dst_count, rng, epochs):
    """Train independent Linear(ReLU(GCN)) towers with sampled softmax NLL.

    Expanding each true link to one-hop neighbors on both sides yields every
    pair of nodes in the linked cliques. Collapse those pairs, retaining their
    multiplicities in the loss. Never sample a negative from an expanded link.
    """
    positive = defaultdict(set)
    for a, b in links:
        positive[a].add(b)
    pairs = [(a, b) for a, b in sorted(links) if len(positive[a]) < len(target)]
    if not pairs:
        raise ValueError("ICA requires historical graph links with negative candidates")
    left, right = np.array(pairs).T
    weights = src_count[left] * dst_count[right]
    weights = weights / weights.sum()
    # Draw uniformly over allowed *nodes*, including repeated cluster IDs.
    candidates = np.repeat(np.arange(len(target)), dst_count)
    pools = {a: candidates[~np.isin(candidates, list(positive[a]))] for a in set(left)}
    hidden = min(64, max(8, source.shape[1]))
    def layer(dim):
        return rng.normal(0, np.sqrt(2 / dim), (dim, hidden))
    params = [layer(source.shape[1]), layer(hidden), layer(target.shape[1]), layer(hidden)]
    moments = [np.zeros_like(p) for p in params]
    squares = [np.zeros_like(p) for p in params]
    for step in range(1, epochs + 1):
        negatives = np.array([rng.choice(pools[a], size=8) for a in left])
        batch = np.column_stack([right, negatives])
        sh = np.maximum(0, source @ params[0])
        th = np.maximum(0, target @ params[2])
        sx, tx = sh @ params[1], th @ params[3]
        # Gradient of -log p(positive | positive, sampled negatives).
        delta = _softmax(np.einsum("ij,ikj->ik", sx[left], tx[batch]))
        delta[:, 0] -= 1
        delta *= weights[:, None]
        ds, dt = np.zeros_like(sx), np.zeros_like(tx)
        np.add.at(ds, left, np.einsum("ik,ikj->ij", delta, tx[batch]))
        np.add.at(dt, batch, delta[:, :, None] * sx[left, None, :])
        gradients = [source.T @ ((ds @ params[1].T) * (sh > 0)), sh.T @ ds,
                     target.T @ ((dt @ params[3].T) * (th > 0)), th.T @ dt]
        for i, grad in enumerate(gradients):
            moments[i] = .9 * moments[i] + .1 * grad
            squares[i] = .999 * squares[i] + .001 * grad**2
            params[i] -= .01 * (moments[i] / (1 - .9**step)) / (
                np.sqrt(squares[i] / (1 - .999**step)) + 1e-8)
    src = np.maximum(0, source @ params[0]) @ params[1]
    dst = np.maximum(0, target @ params[2]) @ params[3]
    if not np.isfinite(src).all() or not np.isfinite(dst).all():
        raise ValueError("Nonfinite ICA trained vectors")
    return src, dst, set(left)


def _rank(scores, k):
    ranked = sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))[:k]
    total = sum(s for _, s in ranked)
    return [{"text": text, "score": float(score / total)} for text, score in ranked if score > 0]


class _Outcome:
    def __init__(self, rows, key, encoder, symptom_groups, symptom_vectors, counts, seed, epochs):
        self.texts, node_ids, vectors = _nodes(rows, key, encoder)
        self.groups = _affinity(vectors, seed)
        links = set(zip(symptom_groups, self.groups[node_ids]))
        self.model = _train(symptom_vectors, _mean_neighbors(vectors, self.groups), links,
                            counts, np.bincount(self.groups),
                            np.random.default_rng(seed), epochs)

    def predict(self, docs, clusters, scores, k):
        """Fuse each retrieved document's relevance with its graph predictions."""
        src, dst, trained = self.model
        if any(clusters[d] not in trained for d in docs):
            raise ValueError("ICA requires graph contrast for each retrieved symptom cluster")
        accumulated = defaultdict(float)
        for d in docs:
            prob = _softmax((dst @ src[clusters[d]])[self.groups])
            for j in np.argsort(-prob, kind="stable")[:k]:
                accumulated[self.texts[j]] += scores[d] * prob[j]
        return _rank(accumulated, k)


class ICA:
    """Fit the history-only ICA graph and sentence index once, then query both."""

    def __init__(self, rows, *, node_encoder, search_encoder, seed=0, epochs=50):
        if not rows or len({r["id"] for r in rows}) != len(rows):
            raise ValueError("ICA requires nonempty history with unique IDs")
        if not isinstance(epochs, int) or epochs <= 0:
            raise ValueError("ICA epochs must be positive")
        self.rows = rows
        self.search_encoder = search_encoder
        texts, owners = [], []
        for i, row in enumerate(rows):
            for key in ("symptoms", "evidence"):
                for phrase in re.split(r"[\r\n]+|(?<=[.!?])\s+|(?<=[\u3002\uff01\uff1f])", row[key]):
                    if phrase.strip():
                        texts.append(phrase.strip())
                        owners.append(i)
        self.owners = np.array(owners, dtype=int)
        self.index = _encode(search_encoder, texts)
        _, ids, vectors = _nodes(rows, "symptoms", node_encoder)
        groups = _ward(vectors)
        self.clusters = groups[ids]
        means = _mean_neighbors(vectors, groups)
        self.targets = {
            label: _Outcome(rows, field, node_encoder, self.clusters, means, np.bincount(groups), seed, epochs)
            for label, field in (("root_causes", "root_cause"), ("remediations", "remediation"))
        }

    def query(self, symptoms: str, top_k=10):
        """Max-pool sentence inner products per record before selecting hits."""
        if not isinstance(top_k, int) or top_k <= 0 or not symptoms.strip():
            raise ValueError("ICA requires a symptom and positive top_k")
        query = _encode(self.search_encoder, [symptoms])[0]
        scores = np.zeros(len(self.rows))
        np.maximum.at(scores, self.owners, self.index @ query)
        docs = [i for i in np.argsort(-scores, kind="stable")[:top_k] if scores[i] > 0]
        if not docs:
            raise ValueError("No positive ICA history match")
        fields = ("id", "symptoms", "components", "root_cause", "remediation")
        result = {"hits": [{**{key: self.rows[i][key] for key in fields}, "score": float(scores[i])}
                           for i in docs]}
        for label, target in self.targets.items():
            result[label] = target.predict(docs, self.clusters, scores, top_k)
        return result
