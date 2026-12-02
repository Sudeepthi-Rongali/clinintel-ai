"""ETL: FHIR R4 bundles -> validated relational tables (SQLite by default).

Pipeline: extract (read bundles) -> transform (flatten resources to rows)
-> validate (clinintel.quality rules) -> load (good rows to tables, bad rows
to a quarantine table with the reason).
"""
from __future__ import annotations

import base64
import json
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import quality

SCHEMA = """
CREATE TABLE IF NOT EXISTS patients (
    patient_id TEXT PRIMARY KEY, name TEXT, gender TEXT, birth_date TEXT, age INTEGER,
    city TEXT, state TEXT);
CREATE TABLE IF NOT EXISTS encounters (
    encounter_id TEXT PRIMARY KEY, patient_id TEXT REFERENCES patients(patient_id),
    encounter_type TEXT, start_date TEXT);
CREATE TABLE IF NOT EXISTS conditions (
    condition_id TEXT PRIMARY KEY, patient_id TEXT REFERENCES patients(patient_id),
    snomed_code TEXT, display TEXT, onset_date TEXT);
CREATE TABLE IF NOT EXISTS observations (
    observation_id TEXT PRIMARY KEY, patient_id TEXT, encounter_id TEXT,
    loinc_code TEXT, display TEXT, value REAL, unit TEXT, effective_date TEXT);
CREATE TABLE IF NOT EXISTS medications (
    medication_id TEXT PRIMARY KEY, patient_id TEXT, encounter_id TEXT,
    rxnorm_code TEXT, display TEXT, authored_on TEXT);
CREATE TABLE IF NOT EXISTS notes (
    note_id TEXT PRIMARY KEY, patient_id TEXT, encounter_id TEXT, note_date TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS quarantine (
    resource_type TEXT, resource_id TEXT, rule TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS dq_issues (
    rule TEXT, severity TEXT, resource_type TEXT, resource_id TEXT, detail TEXT);
CREATE INDEX IF NOT EXISTS ix_enc_patient ON encounters(patient_id);
CREATE INDEX IF NOT EXISTS ix_obs_patient_code ON observations(patient_id, loinc_code);
CREATE INDEX IF NOT EXISTS ix_cond_display ON conditions(display);
CREATE INDEX IF NOT EXISTS ix_notes_patient ON notes(patient_id);
"""


@dataclass
class ETLReport:
    bundles_read: int = 0
    resources_read: int = 0
    rows_loaded: dict = field(default_factory=dict)
    quarantined: int = 0
    issues: list = field(default_factory=list)
    seconds: float = 0.0

    @property
    def resources_per_second(self) -> float:
        return self.resources_read / self.seconds if self.seconds else 0.0


def _ref_id(ref: dict | None) -> str | None:
    if not ref or "reference" not in ref:
        return None
    return ref["reference"].split("/", 1)[1]


def _age(birth: str | None, today: date) -> int | None:
    if not birth:
        return None
    b = date.fromisoformat(birth)
    return today.year - b.year - ((today.month, today.day) < (b.month, b.day))


def transform(bundles: list[dict], today: date) -> dict[str, list[dict]]:
    rows: dict[str, list[dict]] = {k: [] for k in
                                   ("patients", "encounters", "conditions", "observations", "medications", "notes")}
    for b in bundles:
        for e in b["entry"]:
            r = e["resource"]
            t = r["resourceType"]
            if t == "Patient":
                addr = (r.get("address") or [{}])[0]
                rows["patients"].append({
                    "patient_id": r["id"], "name": r["name"][0]["text"], "gender": r.get("gender"),
                    "birth_date": r.get("birthDate"), "age": _age(r.get("birthDate"), today),
                    "city": addr.get("city"), "state": addr.get("state")})
            elif t == "Encounter":
                rows["encounters"].append({
                    "encounter_id": r["id"], "patient_id": _ref_id(r.get("subject")),
                    "encounter_type": r["type"][0]["text"], "start_date": r["period"]["start"]})
            elif t == "Condition":
                coding = (r["code"].get("coding") or [{}])[0]
                rows["conditions"].append({
                    "condition_id": r["id"], "patient_id": _ref_id(r.get("subject")),
                    "snomed_code": coding.get("code"), "display": coding.get("display") or r["code"].get("text"),
                    "onset_date": r.get("onsetDateTime")})
            elif t == "Observation":
                c = r["code"]["coding"][0]
                rows["observations"].append({
                    "observation_id": r["id"], "patient_id": _ref_id(r.get("subject")),
                    "encounter_id": _ref_id(r.get("encounter")), "loinc_code": c["code"], "display": c["display"],
                    "value": r["valueQuantity"]["value"], "unit": r["valueQuantity"]["unit"],
                    "effective_date": r["effectiveDateTime"]})
            elif t == "MedicationRequest":
                c = r["medicationCodeableConcept"]["coding"][0]
                rows["medications"].append({
                    "medication_id": r["id"], "patient_id": _ref_id(r.get("subject")),
                    "encounter_id": _ref_id(r.get("encounter")), "rxnorm_code": c["code"],
                    "display": c["display"], "authored_on": r["authoredOn"]})
            elif t == "DocumentReference":
                att = r["content"][0]["attachment"]
                rows["notes"].append({
                    "note_id": r["id"], "patient_id": _ref_id(r.get("subject")),
                    "encounter_id": _ref_id(r["context"]["encounter"][0]), "note_date": r["date"],
                    "text": base64.b64decode(att["data"]).decode()})
    return rows


def load_bundles(paths_or_bundles, db_path: str | Path = ":memory:", today: date = date(2026, 11, 30)):
    """Run the full pipeline. Returns (sqlite connection, ETLReport)."""
    t0 = time.perf_counter()
    report = ETLReport()
    bundles = []
    for item in paths_or_bundles:
        bundles.append(json.loads(Path(item).read_text()) if isinstance(item, (str, Path)) else item)
    report.bundles_read = len(bundles)
    report.resources_read = sum(len(b["entry"]) for b in bundles)

    rows = transform(bundles, today)
    clean, issues = quality.validate(rows, today)
    report.issues = issues

    con = sqlite3.connect(str(db_path))
    con.executescript(SCHEMA)
    for table, recs in clean.items():
        if not recs:
            continue
        cols = list(recs[0].keys())
        con.executemany(f"INSERT OR REPLACE INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                        [tuple(r[c] for c in cols) for r in recs])
        report.rows_loaded[table] = len(recs)
    con.executemany("INSERT INTO dq_issues VALUES (?,?,?,?,?)",
                    [(i.rule, i.severity, i.resource_type, i.resource_id, i.detail) for i in issues])
    q = [(i.resource_type, i.resource_id, i.rule, i.detail) for i in issues if i.severity == "error"]
    con.executemany("INSERT INTO quarantine VALUES (?,?,?,?)", q)
    report.quarantined = len(q)
    con.commit()
    report.seconds = time.perf_counter() - t0
    return con, report
