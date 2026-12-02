import json

from clinintel import analytics, synth


def test_generator_is_deterministic():
    a = synth.generate(20)
    b = synth.generate(20)
    assert json.dumps(a) == json.dumps(b)


def test_bundles_are_fhir_shaped(generated):
    bundles, _ = generated
    types = {e["resource"]["resourceType"] for b in bundles for e in b["entry"]}
    assert {"Patient", "Encounter", "Condition", "Observation", "DocumentReference"} <= types
    assert all(b["resourceType"] == "Bundle" for b in bundles)


def test_every_planted_defect_is_detected(generated, db):
    _, manifest = generated
    _, report = db
    found = {(i.rule, i.resource_id) for i in report.issues}
    missed = [m for m in manifest if m not in found]
    assert manifest and not missed


def test_errors_are_quarantined_not_loaded(db):
    con, report = db
    bad_obs = [i.resource_id for i in report.issues if i.rule == "implausible_value"]
    for oid in bad_obs:
        assert con.execute("SELECT COUNT(*) FROM observations WHERE observation_id=?", (oid,)).fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0] == report.quarantined


def test_referential_integrity_after_load(db):
    con, _ = db
    orphans = con.execute("""SELECT COUNT(*) FROM encounters e
                             LEFT JOIN patients p USING (patient_id) WHERE p.patient_id IS NULL""").fetchone()[0]
    assert orphans == 0
    obs_orphans = con.execute("""SELECT COUNT(*) FROM observations o
                                 LEFT JOIN encounters e USING (encounter_id) WHERE e.encounter_id IS NULL""").fetchone()[0]
    assert obs_orphans == 0


def test_overview_kpis(db):
    ov = analytics.overview(db[0])
    assert ov["kpis"]["patients"] == 120
    assert ov["prevalence"][0]["patients"] >= ov["prevalence"][-1]["patients"]
    assert 0 <= ov["kpis"]["diabetics_a1c_over_9_pct"] <= 100


def test_patient_detail(db):
    d = analytics.patient_detail(db[0], "PT-0002")
    assert d["patient_id"] == "PT-0002" and d["encounters"]
    assert analytics.patient_detail(db[0], "PT-9999") is None
