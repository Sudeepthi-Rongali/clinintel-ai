"""ClinIntel AI REST API.

    uvicorn api.main:app --reload        # http://localhost:8000/docs

On startup it builds the database from synthetic FHIR data if none exists, then
serves analytics, patient lookup, data-quality, evaluation and the assistant.
The static web app in /web is served at / so one process runs the whole demo.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from clinintel import analytics, assistant, etl, llm, quality, synth  # noqa: E402

STATE: dict = {}


def init_state(db_path: Path | None = None) -> None:
    db_path = db_path or ROOT / "data" / "clinintel.db"
    if not db_path.exists():
        db_path.parent.mkdir(parents=True, exist_ok=True)
        con, rep = etl.load_bundles(synth.generate(), db_path)
        con.close()
    con = sqlite3.connect(str(db_path), check_same_thread=False)
    STATE["con"] = con
    STATE["retriever"] = analytics.build_retriever(con)
    STATE["llm"] = llm.from_env()
    eval_path = ROOT / "reports" / "eval.json"
    STATE["eval"] = json.loads(eval_path.read_text()) if eval_path.exists() else None


@asynccontextmanager
async def lifespan(_: FastAPI):
    if "con" not in STATE:  # tests may initialise state with their own database first
        init_state()
    yield


app = FastAPI(title="ClinIntel AI", version="1.0.0", lifespan=lifespan,
              description="Clinical intelligence over synthetic FHIR records: analytics, data quality and a cited records assistant.")


class AskRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=500,
                          examples=["What was PT-0005's blood pressure at the most recent visit?"])


@app.get("/api/health")
def health():
    return {"status": "ok", "notes_indexed": len(STATE["retriever"].docs), "llm": STATE["llm"] is not None}


@app.get("/api/analytics/overview")
def overview():
    return analytics.overview(STATE["con"])


@app.get("/api/patients")
def patients(q: str = "", condition: str | None = None, limit: int = Query(50, le=500)):
    return analytics.search_patients(STATE["con"], q, condition, limit)


@app.get("/api/patients/{patient_id}")
def patient(patient_id: str):
    d = analytics.patient_detail(STATE["con"], patient_id)
    if d is None:
        raise HTTPException(404, f"Patient {patient_id} not found")
    return d


@app.get("/api/data-quality")
def data_quality():
    con = STATE["con"]
    issues = [quality.Issue(*r) for r in con.execute("SELECT rule, severity, resource_type, resource_id, detail FROM dq_issues")]
    total = sum(con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("patients", "encounters", "conditions", "observations", "medications", "notes"))
    return quality.summarize(issues, total + len([i for i in issues if i.severity == "error"]))


@app.get("/api/evaluation")
def evaluation():
    if STATE["eval"] is None:
        raise HTTPException(404, "Run scripts/run_pipeline.py to produce reports/eval.json")
    return STATE["eval"]


@app.post("/api/ask")
def ask(req: AskRequest):
    return assistant.answer(STATE["retriever"], req.question, llm=STATE["llm"])


web_dir = ROOT / "web"
if web_dir.exists():
    app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")
