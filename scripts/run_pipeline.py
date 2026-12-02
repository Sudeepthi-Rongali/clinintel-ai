"""End-to-end pipeline: generate FHIR -> ETL + validation -> analytics -> evaluation -> web export.

    python scripts/run_pipeline.py            # 300 patients (default)
    python scripts/run_pipeline.py --patients 1000
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from clinintel import analytics, etl, evaluate, quality, synth  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--patients", type=int, default=300)
    args = ap.parse_args()

    fhir_dir, db_path = ROOT / "data" / "fhir", ROOT / "data" / "clinintel.db"
    reports, web = ROOT / "reports", ROOT / "web"
    reports.mkdir(exist_ok=True)
    for old in fhir_dir.glob("*.json"):
        old.unlink()
    db_path.unlink(missing_ok=True)

    bundles = synth.generate(args.patients)
    synth.write_bundles(bundles, fhir_dir)
    con, rep = etl.load_bundles(sorted(fhir_dir.glob("*.json")), db_path)
    dq = quality.summarize(rep.issues, rep.resources_read)
    dq["etl"] = {"bundles": rep.bundles_read, "resources": rep.resources_read, "rows_loaded": rep.rows_loaded,
                 "quarantined": rep.quarantined, "seconds": round(rep.seconds, 3),
                 "resources_per_second": round(rep.resources_per_second)}
    print(f"ETL: {rep.resources_read} resources in {rep.seconds:.2f}s, {rep.quarantined} quarantined")

    retriever = analytics.build_retriever(con)
    ev = evaluate.run(con, retriever)
    print("Eval:", json.dumps({k: ev[k] for k in ("answer_accuracy_pct", "advice_refusal_pct",
                                                    "unanswerable_abstention_pct", "latency_ms")}))
    (reports / "data_quality.json").write_text(json.dumps(dq, indent=2))
    (reports / "eval.json").write_text(json.dumps(ev, indent=2))

    # Compact export for the static web demo.
    ov = analytics.overview(con)
    patients = analytics.search_patients(con, limit=100000)
    rows = lambda sql: [list(r) for r in con.execute(sql)]  # noqa: E731
    export = {
        "generated": "2026-11-30", "overview": ov, "data_quality": dq, "eval": ev,
        "calibration": {"min_coverage": ev["calibrated_min_coverage"]},
        "patients": patients,
        "notes": rows("""SELECT n.note_id, n.patient_id, n.note_date, e.encounter_type, n.text
                         FROM notes n JOIN encounters e USING (encounter_id) ORDER BY n.note_id"""),
        "observations": rows("""SELECT patient_id, loinc_code, value, effective_date FROM observations
                                WHERE loinc_code IN ('8480-6','4548-4','39156-5') ORDER BY patient_id, effective_date"""),
        "medications": rows("SELECT patient_id, display, authored_on FROM medications ORDER BY patient_id, authored_on"),
    }
    (web / "data.json").write_text(json.dumps(export, separators=(",", ":")))
    print(f"Web export: {(web / 'data.json').stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
