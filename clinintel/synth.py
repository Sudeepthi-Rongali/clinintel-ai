"""Synthetic FHIR R4 data generator.

Produces one FHIR transaction Bundle per patient (Patient, Encounter, Condition,
Observation, MedicationRequest, DocumentReference) using a fixed random seed, so
every run is reproducible. All people, notes and values are fictional.

A small, known fraction of records is deliberately corrupted (missing birth
dates, implausible vitals, duplicate encounter ids, orphan references, missing
codes) so the data-quality layer has real problems to catch.
"""
from __future__ import annotations

import base64
import json
import random
from datetime import date, timedelta
from pathlib import Path

SEED = 42

FIRST = ["Ava", "Liam", "Maya", "Noah", "Zara", "Ethan", "Priya", "Lucas", "Amara", "Mateo",
         "Chloe", "Arjun", "Elena", "Omar", "Grace", "Hiro", "Leila", "Samuel", "Nina", "Diego",
         "Ruth", "Kofi", "Ingrid", "Tariq", "Mei", "Felix", "Anika", "Jonah", "Sofia", "Malik"]
LAST = ["Rivera", "Chen", "Okafor", "Patel", "Novak", "Haddad", "Larsen", "Mendes", "Kim",
        "Byrne", "Silva", "Ahmed", "Fischer", "Tanaka", "Moreau", "Osei", "Kowalski", "Reyes",
        "Nair", "Lindqvist", "Abara", "Costa", "Weber", "Iyer", "Duarte"]
CITIES = [("Austin", "TX"), ("Seattle", "WA"), ("Buffalo", "NY"), ("San Jose", "CA"),
          ("Chicago", "IL"), ("Denver", "CO"), ("Atlanta", "GA"), ("Phoenix", "AZ")]

# (SNOMED code, display, base prevalence, min age)
CONDITIONS = [
    ("38341003", "Hypertension", 0.32, 25),
    ("44054006", "Type 2 diabetes mellitus", 0.14, 25),
    ("55822004", "Hyperlipidemia", 0.25, 25),
    ("195967001", "Asthma", 0.09, 5),
    ("13645005", "Chronic obstructive pulmonary disease", 0.06, 40),
    ("53741008", "Coronary artery disease", 0.07, 40),
    ("35489007", "Depressive disorder", 0.11, 15),
    ("414916001", "Obesity", 0.22, 10),
    ("49436004", "Atrial fibrillation", 0.04, 50),
    ("709044004", "Chronic kidney disease", 0.06, 40),
    ("40930008", "Hypothyroidism", 0.07, 20),
    ("396275006", "Osteoarthritis", 0.12, 40),
    ("37796009", "Migraine", 0.08, 12),
]
# Illustrative RxNorm codes for the demo; not a prescribing reference.
MEDS = {
    "Hypertension": ("314076", "lisinopril 10 MG Oral Tablet"),
    "Type 2 diabetes mellitus": ("860975", "metformin 500 MG Oral Tablet"),
    "Hyperlipidemia": ("617312", "atorvastatin 20 MG Oral Tablet"),
    "Asthma": ("745679", "albuterol 90 MCG/ACTUAT inhaler"),
    "Chronic obstructive pulmonary disease": ("896188", "tiotropium inhalation powder"),
    "Coronary artery disease": ("243670", "aspirin 81 MG Oral Tablet"),
    "Depressive disorder": ("312940", "sertraline 50 MG Oral Tablet"),
    "Atrial fibrillation": ("1364435", "apixaban 5 MG Oral Tablet"),
    "Hypothyroidism": ("966222", "levothyroxine 50 MCG Oral Tablet"),
    "Migraine": ("313782", "sumatriptan 50 MG Oral Tablet"),
}
# (LOINC, display, unit)
OBS = {
    "sbp": ("8480-6", "Systolic blood pressure", "mm[Hg]"),
    "dbp": ("8462-4", "Diastolic blood pressure", "mm[Hg]"),
    "bmi": ("39156-5", "Body mass index", "kg/m2"),
    "a1c": ("4548-4", "Hemoglobin A1c", "%"),
    "ldl": ("18262-6", "LDL cholesterol", "mg/dL"),
    "egfr": ("33914-3", "eGFR", "mL/min/1.73m2"),
}
ENC_TYPES = ["Primary care follow-up", "Annual wellness visit", "Urgent care visit",
             "Specialist consultation", "Telehealth visit", "Emergency department visit"]
SYMPTOMS = {
    "Hypertension": ["occasional morning headaches", "no chest pain", "home BP readings mostly in range"],
    "Type 2 diabetes mellitus": ["increased thirst", "fatigue after meals", "tingling in both feet"],
    "Hyperlipidemia": ["no muscle aches on statin", "recent dietary changes"],
    "Asthma": ["wheezing with exercise", "night-time cough twice weekly", "uses rescue inhaler"],
    "Chronic obstructive pulmonary disease": ["shortness of breath on stairs", "productive cough"],
    "Coronary artery disease": ["exertional chest tightness", "no rest angina"],
    "Depressive disorder": ["low mood", "poor sleep", "reduced appetite", "PHQ-9 score of 12"],
    "Obesity": ["interest in a nutrition program", "walking 20 minutes daily"],
    "Atrial fibrillation": ["intermittent palpitations", "no syncope"],
    "Chronic kidney disease": ["ankle swelling", "reviewed renal function trend"],
    "Hypothyroidism": ["cold intolerance", "weight gain", "dry skin"],
    "Osteoarthritis": ["right knee pain worse with stairs", "morning stiffness under 30 minutes"],
    "Migraine": ["throbbing unilateral headache", "photophobia", "two episodes per month"],
}
PLANS = ["continue current regimen", "increase dose and recheck in 6 weeks",
         "start new medication and review in 4 weeks", "referred to specialist",
         "lifestyle counselling provided", "repeat labs in 3 months",
         "medication reconciled, no changes"]


def _iso(d: date) -> str:
    return d.isoformat()


def _vitals(rng: random.Random, conds: set[str], age: int) -> dict:
    sbp = rng.gauss(150 if "Hypertension" in conds else 122, 12)
    dbp = rng.gauss(92 if "Hypertension" in conds else 78, 8)
    bmi = rng.gauss(34 if "Obesity" in conds else 26, 3.5)
    a1c = rng.gauss(8.1 if "Type 2 diabetes mellitus" in conds else 5.4, 1.1 if "Type 2 diabetes mellitus" in conds else 0.3)
    ldl = rng.gauss(155 if "Hyperlipidemia" in conds else 105, 22)
    egfr = rng.gauss(48 if "Chronic kidney disease" in conds else max(60, 110 - age * 0.6), 10)
    return {"sbp": round(sbp), "dbp": round(dbp), "bmi": round(bmi, 1), "a1c": round(a1c, 1),
            "ldl": round(ldl), "egfr": round(max(egfr, 8))}


def _note(rng, name, age, sex, enc_type, d, conds, v, med_changes) -> str:
    focus = rng.sample(sorted(conds), k=min(2, len(conds))) if conds else []
    lines = [f"{enc_type} on {d.isoformat()} for {name}, {age}-year-old {sex}."]
    if focus:
        sym = [rng.choice(SYMPTOMS[c]) for c in focus]
        lines.append(f"Reviewed {' and '.join(c.lower() for c in focus)}. Patient reports {', '.join(sym)}.")
    else:
        lines.append("No chronic conditions on file. Patient reports feeling well.")
    lines.append(f"Vitals: BP {v['sbp']}/{v['dbp']} mmHg, BMI {v['bmi']}.")
    if "Type 2 diabetes mellitus" in conds:
        lines.append(f"Hemoglobin A1c {v['a1c']}%.")
    if "Chronic kidney disease" in conds:
        lines.append(f"eGFR {v['egfr']} mL/min/1.73m2.")
    if "Hyperlipidemia" in conds:
        lines.append(f"LDL cholesterol {v['ldl']} mg/dL.")
    for drug in med_changes:
        lines.append(f"Started {drug}.")
    lines.append(f"Plan: {rng.choice(PLANS)}.")
    return " ".join(lines)


def generate(n_patients: int = 300, seed: int = SEED, today: date = date(2026, 11, 30),
             return_manifest: bool = False):
    rng = random.Random(seed)
    bundles = []
    for i in range(1, n_patients + 1):
        pid = f"PT-{i:04d}"
        sex = rng.choice(["female", "male"])
        age = max(3, min(92, int(rng.gauss(52, 19))))
        birth = today - timedelta(days=age * 365 + rng.randint(0, 364))
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        city, state = rng.choice(CITIES)
        conds: set[str] = set()
        for code, disp, p, min_age in CONDITIONS:
            boost = 1.0 + max(0, age - 50) / 40
            if age >= min_age and rng.random() < p * boost:
                conds.add(disp)
        if "Type 2 diabetes mellitus" in conds and rng.random() < 0.5:
            conds.add("Obesity")

        patient = {"resourceType": "Patient", "id": pid,
                   "name": [{"text": name, "family": name.split()[1], "given": [name.split()[0]]}],
                   "gender": sex, "birthDate": _iso(birth),
                   "address": [{"city": city, "state": state, "country": "US"}]}
        entries = [patient]
        onset_base = today - timedelta(days=rng.randint(400, 2500))
        for code, disp, *_ in CONDITIONS:
            if disp in conds:
                entries.append({"resourceType": "Condition", "id": f"{pid}-C-{code}",
                                "subject": {"reference": f"Patient/{pid}"},
                                "code": {"coding": [{"system": "http://snomed.info/sct", "code": code, "display": disp}], "text": disp},
                                "clinicalStatus": {"coding": [{"code": "active"}]},
                                "onsetDateTime": _iso(onset_base + timedelta(days=rng.randint(0, 300)))})

        n_enc = rng.randint(3, 6) + len(conds)
        enc_dates = sorted(today - timedelta(days=rng.randint(0, 730)) for _ in range(n_enc))
        started: set[str] = set()
        for k, d in enumerate(enc_dates, 1):
            eid = f"{pid}-E{k:02d}"
            etype = rng.choices(ENC_TYPES, weights=[40, 15, 12, 15, 13, 5])[0]
            v = _vitals(rng, conds, age)
            new_meds = []
            for c in sorted(conds):
                if c in MEDS and c not in started and rng.random() < 0.45:
                    started.add(c)
                    new_meds.append(MEDS[c])
            entries.append({"resourceType": "Encounter", "id": eid, "status": "finished",
                            "type": [{"text": etype}], "subject": {"reference": f"Patient/{pid}"},
                            "period": {"start": _iso(d), "end": _iso(d)}})
            for key, (loinc, disp, unit) in OBS.items():
                if key == "a1c" and "Type 2 diabetes mellitus" not in conds and rng.random() > 0.15:
                    continue
                if key in ("ldl", "egfr") and rng.random() > 0.45:
                    continue
                entries.append({"resourceType": "Observation", "id": f"{eid}-O-{key}", "status": "final",
                                "code": {"coding": [{"system": "http://loinc.org", "code": loinc, "display": disp}]},
                                "subject": {"reference": f"Patient/{pid}"}, "encounter": {"reference": f"Encounter/{eid}"},
                                "effectiveDateTime": _iso(d),
                                "valueQuantity": {"value": v[key], "unit": unit}})
            for rx, rxname in new_meds:
                entries.append({"resourceType": "MedicationRequest", "id": f"{eid}-M-{rx}", "status": "active",
                                "intent": "order", "subject": {"reference": f"Patient/{pid}"},
                                "encounter": {"reference": f"Encounter/{eid}"}, "authoredOn": _iso(d),
                                "medicationCodeableConcept": {"coding": [{"system": "http://www.nlm.nih.gov/research/umls/rxnorm", "code": rx, "display": rxname}]}})
            note = _note(rng, name, age, sex, etype, d, conds, v, [m[1] for m in new_meds])
            entries.append({"resourceType": "DocumentReference", "id": f"{eid}-N", "status": "current",
                            "type": {"text": "Clinical progress note"}, "subject": {"reference": f"Patient/{pid}"},
                            "context": {"encounter": [{"reference": f"Encounter/{eid}"}]}, "date": _iso(d),
                            "content": [{"attachment": {"contentType": "text/plain",
                                                        "data": base64.b64encode(note.encode()).decode()}}]})
        bundles.append({"resourceType": "Bundle", "type": "transaction", "id": f"B-{pid}",
                        "entry": [{"resource": r} for r in entries]})

    manifest = _inject_defects(bundles, rng)
    return (bundles, manifest) if return_manifest else bundles


def _inject_defects(bundles: list[dict], rng: random.Random) -> list[tuple[str, str]]:
    """Corrupt a small, known set of records so validation has something real to find.

    Returns a manifest of (rule, resource_id) pairs: the ground truth the
    data-quality tests check against."""
    manifest: list[tuple[str, str]] = []
    res = lambda b: [e["resource"] for e in b["entry"]]  # noqa: E731
    picks = rng.sample(range(len(bundles)), k=min(len(bundles), 24))
    for j, idx in enumerate(picks):
        b = bundles[idx]
        kind = j % 6
        if kind == 0:  # missing birth date
            res(b)[0].pop("birthDate", None)
            manifest.append(("missing_birth_date", res(b)[0]["id"]))
        elif kind == 1:  # implausible vital sign
            for r in res(b):
                if r["resourceType"] == "Observation" and r["code"]["coding"][0]["code"] == "8480-6":
                    r["valueQuantity"]["value"] = rng.choice([400, 7, -20])
                    manifest.append(("implausible_value", r["id"]))
                    break
        elif kind == 2:  # duplicate encounter id
            encs = [r for r in res(b) if r["resourceType"] == "Encounter"]
            b["entry"].append({"resource": json.loads(json.dumps(encs[0]))})
            manifest.append(("duplicate_id", encs[0]["id"]))
        elif kind == 3:  # orphan reference to a patient that does not exist
            for r in res(b):
                if r["resourceType"] == "Encounter":
                    r["subject"]["reference"] = "Patient/PT-9999"
                    manifest.append(("orphan_reference", r["id"]))
                    break
        elif kind == 4:  # condition missing its code
            for r in res(b):
                if r["resourceType"] == "Condition":
                    r["code"] = {"text": r["code"]["text"]}
                    manifest.append(("missing_code", r["id"]))
                    break
        else:  # encounter dated in the future
            for r in res(b):
                if r["resourceType"] == "Encounter":
                    r["period"]["start"] = r["period"]["end"] = "2027-08-15"
                    manifest.append(("future_date", r["id"]))
                    break
    return manifest


def write_bundles(bundles: list[dict], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for b in bundles:
        (out_dir / f"{b['id']}.json").write_text(json.dumps(b))
