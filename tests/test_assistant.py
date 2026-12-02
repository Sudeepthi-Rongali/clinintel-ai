import re

from clinintel import assistant
from clinintel.retrieval import tokenize


def test_tokenizer_keeps_ids_dates_and_numbers():
    toks = tokenize("PT-0042 BP 150/92 on 2025-03-02, A1c 8.1%")
    assert "pt-0042" in toks and "2025-03-02" in toks and "8.1" in toks


def test_patient_scope_by_id_and_shared_names(retriever):
    assert retriever.scope("notes for PT-0003") == ["PT-0003"]
    shared = [ps for ps in retriever.name_to_pids.values() if len(ps) > 1]
    if shared:
        name = next(n for n, ps in retriever.name_to_pids.items() if ps == shared[0])
        assert sorted(retriever.scope(f"what happened to {name}")) == sorted(shared[0])


def test_answer_is_cited_and_grounded(db, retriever):
    con, _ = db
    pid, d, text = con.execute("SELECT patient_id, note_date, text FROM notes ORDER BY note_id LIMIT 1").fetchone()
    bp = re.search(r"BP (\d+/\d+)", text).group(1)
    r = assistant.answer(retriever, f"What was {pid}'s blood pressure at the visit on {d}?")
    assert r["status"] == "answered"
    assert bp in r["answer"] and "[1]" in r["answer"]
    assert r["citations"][0]["patient_id"] == pid
    assert r["groundedness"] == 1.0


def test_refuses_medical_advice(retriever):
    r = assistant.answer(retriever, "Should I increase the metformin dose for PT-0001?")
    assert r["status"] == "refused" and not r["citations"]


def test_abstains_when_records_do_not_cover_question(retriever):
    for q in ["What did the MRI show for PT-0001?", "What is the capital of France?"]:
        assert assistant.answer(retriever, q)["status"] == "not_found"


def test_groundedness_flags_invented_numbers():
    cites = [{"text": "Vitals: BP 150/92 mmHg, BMI 31.2."}]
    assert assistant.groundedness("BP was 150/92 [1]", cites) == 1.0
    assert assistant.groundedness("BP was 180/110 [1]", cites) == 0.0
