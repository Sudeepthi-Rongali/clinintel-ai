"""Cohort analytics and patient lookups over the loaded tables."""
from __future__ import annotations

import sqlite3

from .retrieval import Doc, HybridRetriever


def _rows(con: sqlite3.Connection, sql: str, args=()) -> list[dict]:
    cur = con.execute(sql, args)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def build_retriever(con: sqlite3.Connection) -> HybridRetriever:
    notes = _rows(con, """SELECT n.note_id, n.patient_id, n.note_date, n.text, e.encounter_type
                          FROM notes n JOIN encounters e USING (encounter_id) ORDER BY n.note_id""")
    docs = [Doc(r["note_id"], r["patient_id"], r["text"],
                {"date": r["note_date"], "encounter_type": r["encounter_type"]}) for r in notes]
    names = {r["patient_id"]: r["name"] for r in _rows(con, "SELECT patient_id, name FROM patients")}
    return HybridRetriever(docs, names)


def overview(con: sqlite3.Connection) -> dict:
    one = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    n_pat = one("SELECT COUNT(*) FROM patients")
    prevalence = _rows(con, """SELECT display AS condition, COUNT(DISTINCT patient_id) AS patients
                               FROM conditions GROUP BY display ORDER BY patients DESC""")
    for p in prevalence:
        p["pct"] = round(100 * p["patients"] / n_pat, 1)
    monthly = _rows(con, """SELECT substr(start_date,1,7) AS month, COUNT(*) AS encounters
                            FROM encounters WHERE start_date <= '2026-11-30' GROUP BY month ORDER BY month""")
    if len(monthly) > 2:
        monthly = monthly[1:]  # the first month of the 2-year window is partial
    by_type = _rows(con, """SELECT encounter_type, COUNT(*) AS encounters FROM encounters
                            GROUP BY encounter_type ORDER BY encounters DESC""")
    ages = _rows(con, """SELECT CASE WHEN age IS NULL THEN 'Unknown' WHEN age < 18 THEN '0-17'
                                WHEN age < 35 THEN '18-34' WHEN age < 50 THEN '35-49'
                                WHEN age < 65 THEN '50-64' ELSE '65+' END AS band, COUNT(*) AS patients
                         FROM patients GROUP BY band ORDER BY band""")
    gender = _rows(con, "SELECT gender, COUNT(*) AS patients FROM patients GROUP BY gender")
    # Latest value per patient for a LOINC code, restricted to a condition cohort.
    latest = """WITH last AS (
                  SELECT o.patient_id, o.value, ROW_NUMBER() OVER (PARTITION BY o.patient_id
                         ORDER BY o.effective_date DESC) AS rn
                  FROM observations o WHERE o.loinc_code = ?
                    AND o.patient_id IN (SELECT patient_id FROM conditions WHERE display = ?))
                SELECT COUNT(*) AS n, AVG(value) AS mean, SUM(value > ?) AS above FROM last WHERE rn = 1"""
    a1c = con.execute(latest, ("4548-4", "Type 2 diabetes mellitus", 9.0)).fetchone()
    sbp = con.execute(latest, ("8480-6", "Hypertension", 140)).fetchone()
    return {
        "kpis": {
            "patients": n_pat,
            "encounters": one("SELECT COUNT(*) FROM encounters"),
            "observations": one("SELECT COUNT(*) FROM observations"),
            "notes": one("SELECT COUNT(*) FROM notes"),
            "avg_conditions_per_patient": round(one("SELECT COUNT(*) FROM conditions") / n_pat, 2),
            "diabetics_latest_a1c_mean": round(a1c[1], 2) if a1c[0] else None,
            "diabetics_a1c_over_9_pct": round(100 * a1c[2] / a1c[0], 1) if a1c[0] else None,
            "hypertensives_sbp_over_140_pct": round(100 * sbp[2] / sbp[0], 1) if sbp[0] else None,
        },
        "prevalence": prevalence, "monthly": monthly, "by_type": by_type, "ages": ages, "gender": gender,
    }


def search_patients(con: sqlite3.Connection, q: str = "", condition: str | None = None, limit: int = 50) -> list[dict]:
    sql = """SELECT p.patient_id, p.name, p.gender, p.age, p.city, p.state,
                    (SELECT GROUP_CONCAT(display, '; ') FROM conditions c WHERE c.patient_id = p.patient_id) AS conditions,
                    (SELECT COUNT(*) FROM encounters e WHERE e.patient_id = p.patient_id) AS encounters
             FROM patients p WHERE (p.name LIKE ? OR p.patient_id LIKE ?)"""
    args: list = [f"%{q}%", f"%{q}%"]
    if condition:
        sql += " AND p.patient_id IN (SELECT patient_id FROM conditions WHERE display = ?)"
        args.append(condition)
    return _rows(con, sql + " ORDER BY p.patient_id LIMIT ?", (*args, limit))


def patient_detail(con: sqlite3.Connection, patient_id: str) -> dict | None:
    p = _rows(con, "SELECT * FROM patients WHERE patient_id = ?", (patient_id,))
    if not p:
        return None
    return {
        **p[0],
        "conditions": _rows(con, "SELECT display, snomed_code, onset_date FROM conditions WHERE patient_id=? ORDER BY onset_date", (patient_id,)),
        "medications": _rows(con, "SELECT display, rxnorm_code, authored_on FROM medications WHERE patient_id=? ORDER BY authored_on", (patient_id,)),
        "encounters": _rows(con, """SELECT e.encounter_id, e.encounter_type, e.start_date, n.text AS note
                                   FROM encounters e LEFT JOIN notes n USING (encounter_id)
                                   WHERE e.patient_id=? ORDER BY e.start_date DESC""", (patient_id,)),
        "observations": _rows(con, """SELECT loinc_code, display, value, unit, effective_date FROM observations
                                     WHERE patient_id=? ORDER BY effective_date""", (patient_id,)),
    }
