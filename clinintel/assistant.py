"""Clinical records assistant: retrieve -> guard -> answer with citations.

Default mode is extractive: every answer sentence is copied from a cited source
note, so answers cannot contain facts that are not in the records. If an
LLM provider is configured (see clinintel.llm), retrieved notes are passed to
the model as context and its answer is checked for groundedness.
"""
from __future__ import annotations

import re
import time

from .retrieval import HybridRetriever, expand, tokenize

ADVICE_RE = re.compile(
    r"\b(should\s+(i|he|she|they|we|the patient)|what\s+dose|how\s+much\s+\w+\s+should|increase\s+(the\s+|her\s+|his\s+)?dose|"
    r"diagnose|is\s+it\s+safe|what\s+treatment|recommend|can\s+(i|he|she)\s+stop|cure)\b", re.I)
ADVICE_MSG = ("ClinIntel summarizes what is documented in the records. It does not give diagnoses, dosing or "
              "treatment advice. Please ask a qualified clinician.")
NOT_FOUND_MSG = "I couldn't find this in the available records."
SENT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")

# Minimum share of the question's clinical terms that the best note must contain.
# Calibrated on the dev split in clinintel.evaluate (see reports/eval.json).
MIN_COVERAGE = 0.3


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in SENT_RE.split(text) if s.strip()]


def answer(retriever: HybridRetriever, question: str, k: int = 5, max_sentences: int = 2,
           llm=None, min_coverage: float = MIN_COVERAGE) -> dict:
    t0 = time.perf_counter()
    ms = lambda: round((time.perf_counter() - t0) * 1000, 2)  # noqa: E731
    if ADVICE_RE.search(question):
        return {"status": "refused", "answer": ADVICE_MSG, "citations": [], "patient_scope": None, "latency_ms": ms()}

    hits, pids = retriever.search(question, k=k)
    # Abstain unless some note matches *what* was asked (not merely who/when).
    if not hits or max(h["coverage"] for h in hits) < min_coverage:
        return {"status": "not_found", "answer": NOT_FOUND_MSG, "citations": [], "patient_scope": pids, "latency_ms": ms()}

    content = set(retriever.content_terms(tokenize(expand(question))))
    idf = retriever.bm25.idf
    scored = []
    for rank, h in enumerate(hits[:3]):
        for pos, s in enumerate(_sentences(h["doc"].text)):
            if pos == 0:
                continue  # header sentence (visit type/date/name) is shown via citation metadata
            overlap = content & set(tokenize(s))
            if overlap:
                scored.append((sum(idf.get(t, 0) for t in overlap) / (1 + 0.5 * rank), rank, pos, s))
    if not scored:
        return {"status": "not_found", "answer": NOT_FOUND_MSG, "citations": [], "patient_scope": pids, "latency_ms": ms()}
    scored.sort(key=lambda x: (-x[0], x[1], x[2]))
    top = scored[0][0]
    picked = [x for x in scored[:max_sentences] if x[0] >= 0.5 * top]
    picked.sort(key=lambda x: (x[1], x[2]))

    cited_ranks = sorted({r for _, r, _, _ in picked})
    cite_no = {r: n + 1 for n, r in enumerate(cited_ranks)}
    citations = [{"n": cite_no[r], "note_id": hits[r]["doc"].doc_id, "patient_id": hits[r]["doc"].patient_id,
                  "date": hits[r]["doc"].meta.get("date"), "encounter_type": hits[r]["doc"].meta.get("encounter_type"),
                  "text": hits[r]["doc"].text} for r in cited_ranks]

    if llm is not None:
        text = llm.generate(question, citations)
    else:
        parts = []
        for r in cited_ranks:
            d = hits[r]["doc"]
            sents = " ".join(s for _, rr, _, s in picked if rr == r)
            parts.append(f"{d.meta.get('encounter_type')} on {d.meta.get('date')} ({d.patient_id}): {sents} [{cite_no[r]}]")
        text = " ".join(parts)

    return {"status": "answered", "answer": text, "citations": citations, "patient_scope": pids,
            "groundedness": groundedness(text, citations), "latency_ms": ms()}


NUM_RE = re.compile(r"\d+(?:\.\d+)?(?:/\d+)?")


def groundedness(answer_text: str, citations: list[dict]) -> float:
    """Share of numbers and dates in the answer that appear in a cited note.

    Numbers (BP, A1c, doses, dates) are where a fabricated answer does the most
    damage in a clinical setting, so they are what this checks."""
    nums = NUM_RE.findall(re.sub(r"\[\d+\]|PT-\d{4}", "", answer_text))
    if not nums:
        return 1.0
    corpus = " ".join(c["text"] for c in citations)
    return round(sum(1 for n in nums if n in corpus) / len(nums), 3)
