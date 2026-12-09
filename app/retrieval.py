"""Hybrid retrieval: BM25 (keywords) fused with latent semantic similarity (TF-IDF + SVD).

LSA is a light stand-in for neural embeddings: it needs no model download or API, but it only learns
word relationships from the documents that are loaded. This limitation is documented in the README.
"""
import math
from collections import Counter

import numpy as np
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer

from .metrics import normalise


class Index:
    def __init__(self, chunks):
        """chunks: dicts with text plus any metadata (document, locator, years, facilities...)."""
        self.chunks = [c for c in chunks if normalise(c["text"])]
        texts = [normalise(c["text"]) for c in self.chunks]
        self.tokens = [Counter(t.split()) for t in texts]
        self.df = Counter(w for t in self.tokens for w in t)
        self.avg = (sum(sum(t.values()) for t in self.tokens) / len(texts)) if texts else 1
        self.svd = None
        if texts:
            self.vectorizer = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
            matrix = self.vectorizer.fit_transform(texts)
            size = min(128, min(matrix.shape) - 1)
            if size >= 2:
                self.svd = TruncatedSVD(n_components=size, random_state=0)
                matrix = self.svd.fit_transform(matrix)
            else:
                matrix = matrix.toarray()
            self.matrix = matrix / np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-9)

    def bm25(self, words, i, k=1.5, b=0.75):
        doc, n = self.tokens[i], len(self.tokens)
        length = sum(doc.values())
        return sum(math.log(1 + (n - self.df[w] + 0.5) / (self.df[w] + 0.5)) *
                   doc[w] * (k + 1) / (doc[w] + k * (1 - b + b * length / self.avg)) for w in words if w in doc)

    def search(self, query, top=5, year=None, facility=None, company=None):
        if not self.chunks:
            return []
        words = normalise(query).split()
        vec = self.vectorizer.transform([normalise(query)])
        vec = self.svd.transform(vec) if self.svd else vec.toarray()
        vec = vec[0] / max(np.linalg.norm(vec[0]), 1e-9)
        semantic = self.matrix @ vec
        keyword = [self.bm25(words, i) for i in range(len(self.chunks))]
        allowed = [i for i, c in enumerate(self.chunks)
                   if (not year or not c.get("years") or year in c["years"])
                   and (not facility or facility.lower() in c["text"].lower())
                   and (not company or company.lower() in (c["text"] + c.get("document", "")).lower())]
        # reciprocal rank fusion
        score = {i: 0.0 for i in allowed}
        for ranking in (sorted(allowed, key=lambda i: -semantic[i]), sorted(allowed, key=lambda i: -keyword[i])):
            for rank, i in enumerate(ranking):
                score[i] += 1 / (60 + rank)
        best = sorted(allowed, key=lambda i: (-score[i], self.chunks[i].get("source_type") != "primary"))[:top]
        content = {w for w in words if len(w) > 3}
        return [dict(self.chunks[i], score=round(score[i], 5), semantic=round(float(semantic[i]), 3),
                     overlap=round(len(content & set(self.tokens[i])) / max(len(content), 1), 2)) for i in best]
