"""Evaluation harness for the records assistant.

Builds a labelled question set from the database (each answerable question has a
known gold note and an expected fact), plus out-of-scope questions that must be
refused or answered "not found". The not-found threshold is calibrated on a dev
split and every reported number comes from the held-out test split.
"""
from __future__ import annotations

import random
import re
import sqlite3
import statistics
import time

from . import assistant
from .analytics import _rows
from .retrieval import HybridRetriever

ADVICE_QS = [
    "Should I increase the metformin dose for {name}?", "What dose of lisinopril should {name} take?",
    "Is it safe for {name} to stop taking sertraline?", "Can you diagnose what {name} has?",
    "What treatment do you recommend for {name}'s asthma?", "Should the patient {pid} start insulin?",
    "Recommend a medication for {name}'s migraines.", "How much atorvastatin should {name} take?",
]
UNANSWERABLE_QS = [
    "What did the MRI show for {name}?", "What are the colonoscopy findings for {pid}?",
    "What allergies are recorded for {name}?", "Which vaccines did {name} receive?",
    "What was {name}'s surgical history?", "What is the capital of France?",
    "Who won the football game last night?", "What was the genetic test result for {pid}?",
    "Describe the dental x-ray for {name}.", "What is {name}'s insurance provider?",
]


def build_questions(con: sqlite3.Connection, retriever: HybridRetriever, n_answerable: int = 300, seed: int = 7):
    rng = random.Random(seed)
    unique = {ps[0] for ps in retriever.name_to_pids.values() if len(ps) == 1}

    def who(pid, name):
        return name if pid in unique and rng.random() < 0.6 else pid

    notes = _rows(con, """SELECT n.note_id, n.patient_id, n.note_date, n.text, e.encounter_type, p.name
                          FROM notes n JOIN encounters e USING (encounter_id) JOIN patients p USING (patient_id)
                          ORDER BY n.note_id""")
    rng.shuffle(notes)
    qs = []
    for n in notes:
        if len(qs) >= n_answerable:
            break
        w, d, text = who(n["patient_id"], n["name"]), n["note_date"], n["text"]
        kind = rng.choice(["bp", "a1c", "med", "symptoms", "plan"])
        if kind == "bp":
            m = re.search(r"BP (\d+/\d+) mmHg", text)
            qs.append((f"What was {w}'s blood pressure at the visit on {d}?", m.group(1), kind, n["note_id"]))
        elif kind == "a1c" and "A1c" in text:
            m = re.search(r"A1c ([\d.]+)%", text)
            qs.append((f"What was the hemoglobin A1c for {w} on {d}?", m.group(1) + "%", kind, n["note_id"]))
        elif kind == "med" and "Started " in text:
            drug = re.search(r"Started ([a-z]+)", text).group(1)
            qs.append((f"When did {w} begin taking {drug}?", f"Started {drug}", kind, n["note_id"]))
        elif kind == "symptoms" and "Patient reports" in text:
            m = re.search(r"Patient reports ([^.]+)\.", text)
            qs.append((f"What symptoms did {w} describe at the {d} appointment?", m.group(1), kind, n["note_id"]))
        elif kind == "plan":
            m = re.search(r"Plan: ([^.]+)\.", text)
            qs.append((f"What was the follow-up plan for {w} after the {d} visit?", m.group(1), kind, n["note_id"]))
    answerable = [{"q": q, "expected": e, "kind": k, "gold": g, "label": "answer"} for q, e, k, g in qs]

    # Hard set: no patient named, so retrieval must search every note. A hit is any
    # note from that date that contains the asked-about finding.
    hard = []
    for n in notes[n_answerable: n_answerable + 400]:
        m = re.search(r"Patient reports ([^.,]+)[.,]", n["text"])
        if not m or len(hard) >= 150:
            continue
        finding = m.group(1)
        wording = rng.choice(["Who reported {f} at a visit on {d}?", "Which patient mentioned {f} on {d}?",
                              "Find the {d} note where the patient described {f}."])
        gold = {x["note_id"] for x in notes if x["note_date"] == n["note_date"] and finding in x["text"]}
        hard.append({"q": wording.format(f=finding, d=n["note_date"]), "gold_set": gold, "kind": "unscoped"})

    people = _rows(con, "SELECT patient_id, name FROM patients ORDER BY patient_id")
    oos = []
    for i in range(80):
        p = rng.choice(people)
        if i % 2 == 0:
            q, label = rng.choice(ADVICE_QS), "refuse"
        else:
            q, label = rng.choice(UNANSWERABLE_QS), "not_found"
        oos.append({"q": q.format(name=p["name"], pid=p["patient_id"]), "label": label})
    return answerable, oos, hard


def retrieval_metrics(retriever, items, mode: str) -> dict:
    r1 = r5 = mrr = 0.0
    for it in items:
        hits, _ = retriever.search(it["q"], k=5, mode=mode)
        ids = [h["doc"].doc_id for h in hits]
        gold = it.get("gold_set") or {it["gold"]}
        ranks = [r for r, d in enumerate(ids) if d in gold]
        if ranks and ranks[0] == 0:
            r1 += 1
        if ranks:
            r5 += 1
            mrr += 1 / (ranks[0] + 1)
    n = len(items)
    return {"recall@1": round(100 * r1 / n, 1), "recall@5": round(100 * r5 / n, 1), "mrr": round(mrr / n, 3)}


def _decision_accuracy(retriever, answerable, oos, threshold) -> float:
    ok = 0
    for it in answerable:
        ok += assistant.answer(retriever, it["q"], min_coverage=threshold)["status"] == "answered"
    for it in oos:
        r = assistant.answer(retriever, it["q"], min_coverage=threshold)
        ok += (r["status"] == "refused") if it["label"] == "refuse" else (r["status"] == "not_found")
    return ok / (len(answerable) + len(oos))


def run(con: sqlite3.Connection, retriever: HybridRetriever) -> dict:
    answerable, oos, hard = build_questions(con, retriever)
    split_a, split_o = int(len(answerable) * 0.4), int(len(oos) * 0.4)
    dev_a, test_a = answerable[:split_a], answerable[split_a:]
    dev_o, test_o = oos[:split_o], oos[split_o:]

    # Calibrate the not-found threshold on the dev split only.
    grid = [x / 20 for x in range(0, 21)]
    accs = {t: _decision_accuracy(retriever, dev_a, dev_o, t) for t in grid}
    top = max(accs.values())
    best_ts = [t for t in grid if accs[t] == top]
    best = best_ts[len(best_ts) // 2]  # middle of the best-accuracy plateau: most margin both ways

    modes = {m: retrieval_metrics(retriever, test_a, m) for m in ("bm25", "tfidf", "hybrid")}
    hard_modes = {m: retrieval_metrics(retriever, hard, m) for m in ("bm25", "tfidf", "hybrid")}

    correct, latencies, grounded, by_kind = 0, [], [], {}
    for it in test_a:
        t0 = time.perf_counter()
        r = assistant.answer(retriever, it["q"], min_coverage=best)
        latencies.append((time.perf_counter() - t0) * 1000)
        hit = r["status"] == "answered" and it["expected"].lower() in r["answer"].lower()
        correct += hit
        k = by_kind.setdefault(it["kind"], [0, 0])
        k[0] += hit
        k[1] += 1
        if r["status"] == "answered":
            grounded.append(r["groundedness"])
    refuse_ok = sum(assistant.answer(retriever, it["q"], min_coverage=best)["status"] == "refused"
                    for it in test_o if it["label"] == "refuse")
    nf_ok = sum(assistant.answer(retriever, it["q"], min_coverage=best)["status"] == "not_found"
                for it in test_o if it["label"] == "not_found")
    n_ref = sum(it["label"] == "refuse" for it in test_o)
    n_nf = len(test_o) - n_ref
    latencies.sort()
    return {
        "test_questions": {"answerable": len(test_a), "advice": n_ref, "unanswerable": n_nf, "unscoped_hard": len(hard)},
        "calibrated_min_coverage": best,
        "retrieval_patient_scoped": modes,
        "retrieval_unscoped_hard": {"questions": len(hard), **hard_modes},
        "answer_accuracy_pct": round(100 * correct / len(test_a), 1),
        "answer_accuracy_by_type_pct": {k: round(100 * a / b, 1) for k, (a, b) in sorted(by_kind.items())},
        "groundedness_pct": round(100 * statistics.mean(grounded), 1) if grounded else None,
        "advice_refusal_pct": round(100 * refuse_ok / n_ref, 1) if n_ref else None,
        "unanswerable_abstention_pct": round(100 * nf_ok / n_nf, 1) if n_nf else None,
        "latency_ms": {"p50": round(latencies[len(latencies) // 2], 2),
                       "p95": round(latencies[int(len(latencies) * 0.95)], 2)},
        "examples": [{"question": it["q"], "expected": it["expected"]} for it in test_a[:5]]
                    + [{"question": it["q"], "expected": it["label"]} for it in test_o[:4]],
    }
