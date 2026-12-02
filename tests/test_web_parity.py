"""The browser demo (web/engine.js) must give the same answers as the Python assistant."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from clinintel import analytics, assistant, evaluate

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_js_engine_matches_python(db, retriever, tmp_path):
    con, _ = db
    answerable, oos, hard = evaluate.build_questions(con, retriever, n_answerable=120)
    questions = [q["q"] for q in answerable + oos + hard]
    notes = [list(r) for r in con.execute("""SELECT n.note_id, n.patient_id, n.note_date, e.encounter_type, n.text
                                             FROM notes n JOIN encounters e USING (encounter_id) ORDER BY n.note_id""")]
    patients = analytics.search_patients(con, limit=100000)
    (tmp_path / "in.json").write_text(json.dumps({"notes": notes, "patients": patients, "questions": questions}))
    script = f"""
      const E = require({json.dumps(str(ROOT / 'web' / 'engine.js'))});
      const d = JSON.parse(require('fs').readFileSync({json.dumps(str(tmp_path / 'in.json'))}));
      const eng = new E.Engine(d.notes, d.patients);
      const out = d.questions.map(q => {{ const r = E.answer(eng, q, {assistant.MIN_COVERAGE});
        return [r.status, r.answer, r.citations.map(c => c.note_id)]; }});
      console.log(JSON.stringify(out));"""
    js = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    mismatches = []
    for q, j in zip(questions, js):
        p = assistant.answer(retriever, q)
        if [p["status"], p["answer"], [c["note_id"] for c in p["citations"]]] != j:
            mismatches.append((q, p["status"], j[0]))
    assert len(questions) > 300
    assert not mismatches, mismatches[:5]
