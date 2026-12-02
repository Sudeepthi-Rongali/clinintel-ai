"""Data-quality rules for flattened FHIR rows.

severity "error"   -> row is quarantined (not loaded)
severity "warning" -> row is loaded but flagged
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

# Physiologically plausible ranges by LOINC code (wide on purpose: catch entry errors, not disease).
PLAUSIBLE = {
    "8480-6": (50, 260),    # systolic BP
    "8462-4": (25, 160),    # diastolic BP
    "39156-5": (10, 80),    # BMI
    "4548-4": (3, 20),      # HbA1c %
    "18262-6": (10, 400),   # LDL
    "33914-3": (2, 150),    # eGFR
}


@dataclass(frozen=True)
class Issue:
    rule: str
    severity: str
    resource_type: str
    resource_id: str
    detail: str


def validate(rows: dict[str, list[dict]], today: date) -> tuple[dict[str, list[dict]], list[Issue]]:
    issues: list[Issue] = []
    clean: dict[str, list[dict]] = {k: [] for k in rows}

    # Patients
    patient_ids = set()
    for p in rows["patients"]:
        if p["patient_id"] in patient_ids:
            issues.append(Issue("duplicate_id", "error", "Patient", p["patient_id"], "Duplicate patient id"))
            continue
        patient_ids.add(p["patient_id"])
        if not p["birth_date"]:
            issues.append(Issue("missing_birth_date", "warning", "Patient", p["patient_id"], "birthDate is missing; age unknown"))
        clean["patients"].append(p)

    # Encounters
    enc_ids = set()
    for e in rows["encounters"]:
        if e["encounter_id"] in enc_ids:
            issues.append(Issue("duplicate_id", "error", "Encounter", e["encounter_id"], "Duplicate encounter id"))
            continue
        if e["patient_id"] not in patient_ids:
            issues.append(Issue("orphan_reference", "error", "Encounter", e["encounter_id"],
                                f"References unknown patient {e['patient_id']}"))
            continue
        if date.fromisoformat(e["start_date"]) > today:
            issues.append(Issue("future_date", "warning", "Encounter", e["encounter_id"],
                                f"Encounter dated {e['start_date']} is in the future"))
        enc_ids.add(e["encounter_id"])
        clean["encounters"].append(e)

    # Conditions
    for c in rows["conditions"]:
        if not c["snomed_code"]:
            issues.append(Issue("missing_code", "error", "Condition", c["condition_id"],
                                f"Condition '{c['display']}' has no SNOMED code"))
            continue
        clean["conditions"].append(c)

    # Observations
    for o in rows["observations"]:
        lo, hi = PLAUSIBLE.get(o["loinc_code"], (float("-inf"), float("inf")))
        if o["value"] is None or not (lo <= o["value"] <= hi):
            issues.append(Issue("implausible_value", "error", "Observation", o["observation_id"],
                                f"{o['display']} = {o['value']} {o['unit']} outside [{lo}, {hi}]"))
            continue
        if o["encounter_id"] not in enc_ids:
            issues.append(Issue("orphan_reference", "error", "Observation", o["observation_id"],
                                f"References quarantined/unknown encounter {o['encounter_id']}"))
            continue
        clean["observations"].append(o)

    # Medications and notes: must point at a loaded encounter
    for table, rtype, key in (("medications", "MedicationRequest", "medication_id"),
                              ("notes", "DocumentReference", "note_id")):
        for r in rows[table]:
            if r["encounter_id"] not in enc_ids:
                issues.append(Issue("orphan_reference", "error", rtype, r[key],
                                    f"References quarantined/unknown encounter {r['encounter_id']}"))
                continue
            clean[table].append(r)

    return clean, issues


def summarize(issues: list[Issue], total_records: int) -> dict:
    by_rule: dict[str, dict] = {}
    for i in issues:
        d = by_rule.setdefault(i.rule, {"rule": i.rule, "severity": i.severity, "count": 0, "examples": []})
        d["count"] += 1
        if len(d["examples"]) < 3:
            d["examples"].append({"resource": f"{i.resource_type}/{i.resource_id}", "detail": i.detail})
    errors = sum(1 for i in issues if i.severity == "error")
    return {"total_records": total_records, "issues": len(issues), "errors": errors,
            "warnings": len(issues) - errors,
            "pass_rate": round(100 * (1 - errors / total_records), 2) if total_records else 100.0,
            "rules": sorted(by_rule.values(), key=lambda d: -d["count"])}
