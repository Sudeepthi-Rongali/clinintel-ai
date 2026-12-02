"""Hybrid lexical retrieval over clinical notes: BM25 + TF-IDF cosine, fused with
Reciprocal Rank Fusion (RRF), with patient scoping and clinical query expansion.

Written without external search libraries so the exact same algorithm can be
ported to the browser demo (web/app.js) and checked for identical results.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

STOP = set("""a an the and or of to in on for with at by from is are was were be been it its this that
these those as about what which who whom when where why how did does do has have had any all
me my i you your our we patient patients please show tell give list after during before""".split())

TOKEN_RE = re.compile(r"pt-\d{4}|\d{4}-\d{2}-\d{2}|\d+(?:\.\d+)?|[a-z][a-z0-9]*")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Lay / paraphrased terms -> the vocabulary used in clinical notes.
SYNONYMS = {
    "blood pressure": "bp", "hemoglobin a1c": "a1c", "hba1c": "a1c", "glucose control": "a1c",
    "kidney function": "egfr", "renal function": "egfr", "cholesterol": "ldl cholesterol",
    "symptom": "report", "symptoms": "report", "complain": "report", "complaint": "report",
    "begin taking": "started", "began taking": "started", "put on": "started", "prescribed": "started",
    "follow-up plan": "plan", "next steps": "plan", "weight": "bmi",
    "appointment": "visit", "heart rate irregular": "palpitations",
}


def expand(text: str, replace: bool = False) -> str:
    """Map lay phrases to note vocabulary. append (default) keeps the original words
    for ranking; replace swaps them, which is what coverage checks need."""
    t = text.lower()
    for phrase, repl in SYNONYMS.items():
        pat = rf"\b{re.escape(phrase)}\b"
        if re.search(pat, t):
            t = re.sub(pat, repl, t) if replace else t + " " + repl
    return t


def tokenize(text: str) -> list[str]:
    toks = TOKEN_RE.findall(text.lower())
    return [_stem(t) for t in toks if t not in STOP]


def _stem(t: str) -> str:
    """Tiny suffix stripper so 'headaches'/'headache', 'started'/'start' match."""
    if len(t) <= 4 or not t.isalpha():
        return t
    for suf in ("ing", "ed", "es", "s"):
        if t.endswith(suf) and len(t) - len(suf) >= 4:
            return t[: -len(suf)]
    return t


@dataclass
class Doc:
    doc_id: str
    patient_id: str
    text: str
    meta: dict


class BM25:
    def __init__(self, docs_tokens: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(t) for t in docs_tokens]
        self.len = [len(t) for t in docs_tokens]
        self.avgdl = sum(self.len) / max(1, len(self.len))
        df = Counter(term for t in docs_tokens for term in set(t))
        n = len(docs_tokens)
        self.idf = {term: math.log(1 + (n - f + 0.5) / (f + 0.5)) for term, f in df.items()}

    def score(self, q: list[str], idx: int) -> float:
        tf, dl, s = self.tf[idx], self.len[idx], 0.0
        for term in q:
            f = tf.get(term)
            if f:
                s += self.idf[term] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
        return s


class TfIdf:
    def __init__(self, docs_tokens: list[list[str]]):
        n = len(docs_tokens)
        df = Counter(term for t in docs_tokens for term in set(t))
        self.idf = {term: math.log((1 + n) / (1 + f)) + 1 for term, f in df.items()}
        self.vecs = [self.vec(t) for t in docs_tokens]

    def vec(self, toks: list[str]) -> dict[str, float]:
        tf = Counter(toks)
        v = {t: (1 + math.log(c)) * self.idf.get(t, 0.0) for t, c in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / norm for t, x in v.items()}

    def score(self, qvec: dict[str, float], idx: int) -> float:
        d = self.vecs[idx]
        return sum(w * d.get(t, 0.0) for t, w in qvec.items())


class HybridRetriever:
    RRF_K = 60

    def __init__(self, docs: list[Doc], patient_names: dict[str, str] | None = None):
        self.docs = docs
        toks = [tokenize(d.text) for d in docs]
        self.bm25 = BM25(toks)
        self.tfidf = TfIdf(toks)
        self.by_patient: dict[str, list[int]] = defaultdict(list)
        for i, d in enumerate(docs):
            self.by_patient[d.patient_id].append(i)
        self.name_to_pids: dict[str, list[str]] = defaultdict(list)
        self.name_tokens: set[str] = set()
        for pid, name in sorted((patient_names or {}).items()):
            self.name_to_pids[name.lower()].append(pid)
            self.name_tokens.update(tokenize(name))

    def scope(self, query: str) -> list[str] | None:
        """Patients named in the question (by id, or by full name - which may match
        several patients who share it). None means search everyone."""
        q = query.lower()
        ids = [m.upper() for m in re.findall(r"pt-\d{4}", q)]
        if ids:
            return ids
        pids = [pid for name, ps in self.name_to_pids.items() if name in q for pid in ps]
        return pids or None

    def content_terms(self, q_tokens: list[str]) -> list[str]:
        """Query terms that describe *what* is asked (not who or when)."""
        return [t for t in q_tokens
                if t not in self.name_tokens and not t.startswith("pt-") and not DATE_RE.match(t)]

    def search(self, query: str, k: int = 5, mode: str = "hybrid", scope="auto"):
        pids = self.scope(query) if scope == "auto" else scope
        q = tokenize(expand(query))
        if pids:
            q = [t for t in q if t not in self.name_tokens and not t.startswith("pt-")]
        cands = sorted({i for p in pids for i in self.by_patient.get(p, [])}) if pids else range(len(self.docs))
        dates = {t for t in tokenize(query) if DATE_RE.match(t)}
        if dates:
            # A dated question is about that visit: filter to notes from that date when any exist.
            dated = [i for i in cands if self.docs[i].meta.get("date") in dates]
            if dated:
                cands = dated
        content = self.content_terms(q)
        asked = set(self.content_terms(tokenize(expand(query, replace=True))))
        if not q or not cands:
            return [], pids
        bm = sorted(((self.bm25.score(q, i), i) for i in cands), key=lambda x: (-x[0], x[1]))
        qv = self.tfidf.vec(q)
        tf = sorted(((self.tfidf.score(qv, i), i) for i in cands), key=lambda x: (-x[0], x[1]))
        if mode == "bm25":
            ranked = [(s, i) for s, i in bm if s > 0]
        elif mode == "tfidf":
            ranked = [(s, i) for s, i in tf if s > 0]
        else:
            fused: dict[int, float] = defaultdict(float)
            for lst in (bm, tf):
                for rank, (s, i) in enumerate(lst):
                    if s > 0:
                        fused[i] += 1 / (self.RRF_K + rank + 1)
            ranked = sorted(((s, i) for i, s in fused.items()), key=lambda x: (-x[0], x[1]))
        out = [{"doc": self.docs[i], "score": round(s, 6),
                "content_bm25": round(self.bm25.score(content, i), 4),
                # share of the asked-about terms that this note actually contains
                "coverage": round(sum(1 for t in asked if t in self.bm25.tf[i]) / len(asked), 4) if asked else 0.0}
               for s, i in ranked[:k]]
        return out, pids
