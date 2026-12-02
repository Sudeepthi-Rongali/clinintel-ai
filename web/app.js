{
const $ = s => document.querySelector(s);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = n => Number(n).toLocaleString("en-US");
const VIEWS = ["dashboard", "patients", "assistant", "quality", "evaluation"];
let D, engine, minCov = 0.3, selected = null;

const bars = (el, rows, label, value, suffix = "", max, hot) => {
  const m = max ?? Math.max(...rows.map(value), 1);
  el.innerHTML = rows.map(r => `<div class="bar${hot && hot(r) ? " hot" : ""}"><span>${esc(label(r))}</span><i style="width:${(100 * value(r) / m).toFixed(1)}%"></i><em>${esc(value(r))}${suffix}</em></div>`).join("");
};

function route() {
  const v = VIEWS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "dashboard";
  for (const id of VIEWS) $("#" + id).hidden = id !== v;
  document.querySelectorAll("nav a").forEach(a => a.getAttribute("href") === "#" + v ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  if (v === "dashboard") drawMonthly();
}

function lineChart(svg, pts, { color = "var(--red)", yLabel = "", compact = false } = {}) {
  const W = svg.clientWidth, H = svg.clientHeight;
  if (!W || !H || !pts.length) return;
  const padL = compact ? 4 : 40, padR = 8, padT = 10, padB = compact ? 6 : 26;
  const ys = pts.map(p => p.y), lo = Math.min(...ys), hi = Math.max(...ys);
  const y0 = compact ? lo - (hi - lo) * 0.15 - 1 : 0, y1 = hi + (hi - lo) * 0.1 + 1;
  const X = i => padL + (W - padL - padR) * (pts.length === 1 ? 0.5 : i / (pts.length - 1));
  const Y = v => padT + (H - padT - padB) * (1 - (v - y0) / (y1 - y0));
  const d = pts.map((p, i) => `${i ? "L" : "M"}${X(i).toFixed(1)},${Y(p.y).toFixed(1)}`).join("");
  let g = "";
  if (!compact) {
    for (let k = 0; k <= 3; k++) {
      const v = y0 + (y1 - y0) * k / 3, y = Y(v);
      g += `<line x1="${padL}" x2="${W - padR}" y1="${y}" y2="${y}" stroke="var(--rule)"/><text x="${padL - 6}" y="${y + 4}" text-anchor="end" font-size="11" fill="var(--mute)">${Math.round(v)}</text>`;
    }
    const step = Math.ceil(pts.length / (W < 520 ? 4 : 8));
    pts.forEach((p, i) => { if (i % step === 0 || i === pts.length - 1) g += `<text x="${X(i)}" y="${H - 6}" text-anchor="${i === pts.length - 1 ? "end" : i === 0 ? "start" : "middle"}" font-size="11" fill="var(--mute)">${esc(p.x)}</text>`; });
  }
  svg.innerHTML = g + `<path class="trace-line" d="${d}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round"/>` +
    pts.map((p, i) => `<circle cx="${X(i)}" cy="${Y(p.y)}" r="${compact ? 2.5 : 3}" fill="${color}"><title>${esc(p.x)}: ${esc(p.y)}${esc(yLabel)}</title></circle>`).join("");
  const path = svg.querySelector(".trace-line");
  path.style.setProperty("--len", Math.ceil(path.getTotalLength() + 2));
}

let monthlyObs;
const sparkObs = new ResizeObserver(entries => entries.forEach(e => e.target._draw && e.target._draw()));
function drawMonthly() {
  const svg = $("#monthly svg");
  const pts = D.overview.monthly.map(m => ({ x: m.month.slice(2).replace("-", "/"), y: m.encounters }));
  const draw = () => lineChart(svg, pts, { color: "var(--blue)", yLabel: " encounters" });
  if (!monthlyObs) { monthlyObs = new ResizeObserver(draw); monthlyObs.observe(svg); }
  draw();
}

function renderDashboard() {
  const o = D.overview, k = o.kpis;
  const top = o.prevalence[0];
  $("#dash-title").textContent = `${top.pct}% of patients have ${top.condition.toLowerCase()}; ${k.diabetics_a1c_over_9_pct}% of diabetics last measured above A1c 9%`;
  $("#dash-figs").innerHTML = [
    [fmt(k.patients), "patients"], [fmt(k.encounters), "encounters"], [fmt(k.observations), "observations"],
    [k.avg_conditions_per_patient, "conditions per patient"], [k.diabetics_latest_a1c_mean + "%", "mean latest A1c, diabetics"],
    [k.hypertensives_sbp_over_140_pct + "%", "hypertensives with SBP over 140"],
  ].map(([v, l]) => `<div><b>${esc(v)}</b><span>${esc(l)}</span></div>`).join("");
  bars($("#prev"), o.prevalence, r => r.condition, r => r.pct, "%", null, r => r === top);
  bars($("#types"), o.by_type, r => r.encounter_type, r => r.encounters);
  bars($("#ages"), o.ages, r => r.band, r => r.patients);
}

function renderPatients() {
  const q = $("#pq").value.trim().toLowerCase(), c = $("#pc").value;
  const rows = D.patients.filter(p => (!q || p.name.toLowerCase().includes(q) || p.patient_id.toLowerCase().includes(q)) &&
    (!c || (p.conditions || "").split("; ").includes(c)));
  $("#pcount").textContent = `${rows.length} of ${D.patients.length} patients`;
  $("#ptable").innerHTML = rows.slice(0, 200).map(p => `<tr class="click${p.patient_id === selected ? " sel" : ""}" data-id="${esc(p.patient_id)}" tabindex="0">
    <td class="mono">${esc(p.patient_id)}</td><td>${esc(p.name)}</td><td>${p.age ?? "<span class=note>unknown</span>"}</td>
    <td>${(p.conditions || "").split("; ").filter(Boolean).map(x => `<span class="tag">${esc(x)}</span>`).join("") || "<span class=note>none</span>"}</td>
    <td class="num">${p.encounters}</td></tr>`).join("") || `<tr><td colspan="5" class="note">No patients match.</td></tr>`;
}

function openPatient(id) {
  selected = id;
  const p = D.patients.find(x => x.patient_id === id);
  const notes = engine.docs.filter(d => d.pid === id).sort((a, b) => b.date.localeCompare(a.date));
  const obs = D.observations.filter(o => o[0] === id);
  const meds = D.medications.filter(m => m[0] === id);
  const series = code => obs.filter(o => o[1] === code).map(o => ({ x: o[3], y: o[2] }));
  const sbp = series("8480-6"), a1c = series("4548-4");
  $("#pdetail").innerHTML = `
    <div class="pt-head"><h3>${esc(p.name)}</h3><span class="mono note">${esc(p.patient_id)}</span></div>
    <p class="note">${esc(p.gender)}, ${p.age ?? "age unknown"} &middot; ${esc(p.city)}, ${esc(p.state)}</p>
    <div>${(p.conditions || "").split("; ").filter(Boolean).map(x => `<span class="tag">${esc(x)}</span>`).join("") || "<span class=note>No chronic conditions</span>"}</div>
    ${sbp.length ? `<h3 style="margin-top:16px">Systolic BP, mmHg <span class="note">latest ${esc(sbp.at(-1).y)}</span></h3><div class="spark"><svg id="sp1"></svg></div>` : ""}
    ${a1c.length ? `<h3>Hemoglobin A1c, % <span class="note">latest ${esc(a1c.at(-1).y)}</span></h3><div class="spark"><svg id="sp2"></svg></div>` : ""}
    <h3 style="margin-top:12px">Medications</h3>
    ${meds.map(m => `<div class="note"><span class="mono">${esc(m[2])}</span> &nbsp;${esc(m[1])}</div>`).join("") || "<p class=note>None on file</p>"}
    <h3 style="margin-top:16px">Visit notes (${notes.length})</h3>
    ${notes.map(n => `<div class="enc"><b>${esc(n.type)}</b> <span class="mono note">${esc(n.date)}</span><br>${esc(n.text)}</div>`).join("")}
    <p><button class="ghost" id="askabout">Ask the assistant about ${esc(p.patient_id)}</button></p>`;
  sparkObs.disconnect();
  if (sbp.length) { const s1 = $("#sp1"); s1._draw = () => lineChart(s1, sbp, { compact: true, yLabel: " mmHg" }); sparkObs.observe(s1); }
  if (a1c.length) { const s2 = $("#sp2"); s2._draw = () => lineChart(s2, a1c, { compact: true, color: "var(--blue)", yLabel: "%" }); sparkObs.observe(s2); }
  $("#askabout").onclick = () => { $("#q").value = `What symptoms did ${p.patient_id} report at the ${notes[0]?.date} visit?`; location.hash = "assistant"; ask(); };
  renderPatients();
}

function highlight(text, quoted) {
  let h = esc(text);
  for (const s of quoted) h = h.replace(esc(s), `<mark>${esc(s)}</mark>`);
  return h;
}

function ask() {
  const q = $("#q").value.trim();
  if (q.length < 3) return;
  const r = ClinEngine.answer(engine, q, minCov);
  const label = { answered: "Answered from records", refused: "Refused: medical advice", not_found: "Not found in records" }[r.status];
  $("#ans").innerHTML = `<p class="note">You asked: ${esc(q)}</p>
    <div class="answer ${r.status}"><div>${esc(r.answer).replace(/\[(\d+)\]/g, '<sup class="mono">[$1]</sup>')}</div>
    <div class="meta"><span class="tag ${r.status === "answered" ? "ok" : "warn"}">${label}</span>
    ${r.status === "answered" ? `numbers checked against sources: ${Math.round(r.groundedness * 100)}% &middot; ` : ""}${r.latency_ms} ms</div></div>
    ${r.citations.map(c => `<div class="cite"><b>[${c.n}]</b> ${esc(c.encounter_type)} &middot; <span class="mono">${esc(c.date)} &middot; ${esc(c.patient_id)} &middot; ${esc(c.note_id)}</span><br>${highlight(c.text, c.quoted)}</div>`).join("")}`;
  $("#trace").innerHTML = r.hits && r.hits.length ? `<details open><summary>Retrieval trace</summary><div class="scroll"><table class="trace"><thead><tr><th>Note</th><th class="num">RRF</th><th class="num">BM25</th><th class="num">Coverage</th></tr></thead><tbody>
    ${r.hits.map(h => `<tr><td class="mono">${esc(h.doc.id)}</td><td class="num">${h.score.toFixed(4)}</td><td class="num">${h.bm25.toFixed(2)}</td><td class="num">${Math.round(h.coverage * 100)}%</td></tr>`).join("")}
    </tbody></table></div><p class="note">Answers need at least ${Math.round(minCov * 100)}% coverage of the clinical terms asked about (calibrated on the dev split).</p></details>` : "";
}

function renderAssistant() {
  const pick = (re) => engine.docs.find(d => re.test(d.text));
  const dm = pick(/Started metformin/), a1 = pick(/A1c/), sym = engine.docs[41];
  const chips = [
    `What was ${a1.pid}'s blood pressure at the visit on ${a1.date}?`,
    `What was the hemoglobin A1c for ${a1.pid} on ${a1.date}?`,
    `When did ${dm.pid} begin taking metformin?`,
    `What symptoms did ${sym.pid} report at the ${sym.date} appointment?`,
    `Should I increase the metformin dose for ${dm.pid}?`,
    `What did the MRI show for ${sym.pid}?`,
  ];
  $("#chips").innerHTML = chips.map(c => `<button class="ghost" type="button">${esc(c)}</button>`).join("");
  $("#chips").onclick = e => { if (e.target.matches("button")) { $("#q").value = e.target.textContent; ask(); } };
  $("#askf").onsubmit = e => { e.preventDefault(); ask(); };
}

function renderQuality() {
  const q = D.data_quality, e = q.etl;
  $("#dq-title").textContent = `${q.pass_rate}% of ${fmt(q.total_records)} FHIR resources passed validation; ${q.errors} quarantined`;
  $("#dq-figs").innerHTML = [[fmt(e.bundles), "FHIR bundles"], [fmt(e.resources), "resources processed"], [q.errors, "quarantined (errors)"],
    [q.warnings, "loaded with warnings"], [fmt(e.resources_per_second) + "/s", "ETL throughput"]]
    .map(([v, l]) => `<div><b>${esc(v)}</b><span>${esc(l)}</span></div>`).join("");
  $("#dq-rules").innerHTML = q.rules.map(r => `<tr><td class="mono">${esc(r.rule)}</td><td><span class="tag ${r.severity === "error" ? "err" : "warn"}">${esc(r.severity)}</span></td>
    <td class="num">${r.count}</td><td>${r.examples.map(x => `<div><span class="mono">${esc(x.resource)}</span> <span class="note">${esc(x.detail)}</span></div>`).join("")}</td></tr>`).join("");
  bars($("#dq-loaded"), Object.entries(e.rows_loaded).map(([t, n]) => ({ t, n })), r => r.t, r => r.n);
}

function renderEval() {
  const v = D.eval, t = v.test_questions;
  $("#ev-title").textContent = `${v.answer_accuracy_pct}% answer accuracy on ${t.answerable} held-out questions; ${v.advice_refusal_pct}% of advice requests refused`;
  $("#ev-figs").innerHTML = [[v.retrieval_patient_scoped.hybrid["recall@5"] + "%", "retrieval recall@5"], [v.answer_accuracy_pct + "%", "answer accuracy"],
    [v.groundedness_pct + "%", "numbers grounded in sources"], [v.unanswerable_abstention_pct + "%", "correct 'not found'"],
    [v.latency_ms.p95 + " ms", "p95 answer latency (Python)"]].map(([x, l]) => `<div><b>${esc(x)}</b><span>${esc(l)}</span></div>`).join("");
  const sets = [["Patient named", v.retrieval_patient_scoped], ["No patient named", v.retrieval_unscoped_hard]];
  $("#ev-ret").innerHTML = sets.flatMap(([name, s]) => ["bm25", "tfidf", "hybrid"].map(m => `<tr><td>${esc(name)}</td><td>${m === "tfidf" ? "TF-IDF" : m === "bm25" ? "BM25" : "Hybrid (RRF)"}</td>
    <td class="num">${s[m]["recall@1"]}%</td><td class="num">${s[m]["recall@5"]}%</td><td class="num">${s[m].mrr}</td></tr>`)).join("");
  const names = { a1c: "A1c value", bp: "Blood pressure", med: "Medication start", plan: "Follow-up plan", symptoms: "Symptoms" };
  bars($("#ev-kind"), Object.entries(v.answer_accuracy_by_type_pct).map(([k, x]) => ({ k, x })), r => names[r.k] || r.k, r => r.x, "%", 100);
}

fetch("data.json").then(r => r.json()).then(data => {
  D = data;
  minCov = D.calibration.min_coverage;
  engine = new ClinEngine.Engine(D.notes, D.patients);
  $("#loading").remove();
  const conds = [...new Set(D.overview.prevalence.map(p => p.condition))];
  $("#pc").innerHTML += conds.map(c => `<option>${esc(c)}</option>`).join("");
  renderDashboard(); renderPatients(); renderAssistant(); renderQuality(); renderEval();
  $("#pq").oninput = renderPatients; $("#pc").onchange = renderPatients;
  $("#ptable").onclick = e => { const tr = e.target.closest("tr[data-id]"); if (tr) openPatient(tr.dataset.id); };
  $("#ptable").onkeydown = e => { const tr = e.target.closest("tr[data-id]"); if (tr && e.key === "Enter") openPatient(tr.dataset.id); };
  openPatient(D.patients[1].patient_id);
  addEventListener("hashchange", route); route();
}).catch(err => { $("#loading").textContent = "Could not load data.json: " + err.message; });
}
