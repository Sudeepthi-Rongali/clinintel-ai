// Browser port of clinintel/retrieval.py + clinintel/assistant.py.
// Kept line-for-line equivalent; tests/test_web_parity.py checks identical outputs.
(function (root) {
  const STOP = new Set(`a an the and or of to in on for with at by from is are was were be been it its this that
these those as about what which who whom when where why how did does do has have had any all
me my i you your our we patient patients please show tell give list after during before`.split(/\s+/));
  const TOKEN_RE = /pt-\d{4}|\d{4}-\d{2}-\d{2}|\d+(?:\.\d+)?|[a-z][a-z0-9]*/g;
  const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
  const SYNONYMS = [
    ["blood pressure", "bp"], ["hemoglobin a1c", "a1c"], ["hba1c", "a1c"], ["glucose control", "a1c"],
    ["kidney function", "egfr"], ["renal function", "egfr"], ["cholesterol", "ldl cholesterol"],
    ["symptom", "report"], ["symptoms", "report"], ["complain", "report"], ["complaint", "report"],
    ["begin taking", "started"], ["began taking", "started"], ["put on", "started"], ["prescribed", "started"],
    ["follow-up plan", "plan"], ["next steps", "plan"], ["weight", "bmi"],
    ["appointment", "visit"], ["heart rate irregular", "palpitations"],
  ];
  const esc = s => s.replace(/[.*+?^${}()|[\]\\-]/g, "\\$&");

  function expand(text, replace = false) {
    let t = text.toLowerCase();
    for (const [phrase, repl] of SYNONYMS) {
      const pat = new RegExp(`\\b${esc(phrase)}\\b`, "g");
      if (pat.test(t)) t = replace ? t.replace(pat, repl) : t + " " + repl;
    }
    return t;
  }
  function stem(t) {
    if (t.length <= 4 || !/^[a-z]+$/.test(t)) return t;
    for (const suf of ["ing", "ed", "es", "s"])
      if (t.endsWith(suf) && t.length - suf.length >= 4) return t.slice(0, -suf.length);
    return t;
  }
  function tokenize(text) {
    return (text.toLowerCase().match(TOKEN_RE) || []).filter(t => !STOP.has(t)).map(stem);
  }
  const counter = arr => { const m = new Map(); for (const x of arr) m.set(x, (m.get(x) || 0) + 1); return m; };

  class Engine {
    constructor(notes, patients) {
      // notes: [note_id, patient_id, date, encounter_type, text]
      this.docs = notes.map(n => ({ id: n[0], pid: n[1], date: n[2], type: n[3], text: n[4] }));
      const toks = this.docs.map(d => tokenize(d.text));
      const N = toks.length;
      this.tf = toks.map(counter);
      this.len = toks.map(t => t.length);
      this.avgdl = this.len.reduce((a, b) => a + b, 0) / Math.max(1, N);
      const df = new Map();
      for (const t of toks) for (const term of new Set(t)) df.set(term, (df.get(term) || 0) + 1);
      this.idf = new Map(); this.tidf = new Map();
      for (const [term, f] of df) {
        this.idf.set(term, Math.log(1 + (N - f + 0.5) / (f + 0.5)));
        this.tidf.set(term, Math.log((1 + N) / (1 + f)) + 1);
      }
      this.vecs = toks.map(t => this.vec(t));
      this.byPatient = new Map();
      this.docs.forEach((d, i) => { if (!this.byPatient.has(d.pid)) this.byPatient.set(d.pid, []); this.byPatient.get(d.pid).push(i); });
      this.nameToPids = new Map(); this.nameTokens = new Set();
      for (const p of [...patients].sort((a, b) => a.patient_id < b.patient_id ? -1 : 1)) {
        const n = p.name.toLowerCase();
        if (!this.nameToPids.has(n)) this.nameToPids.set(n, []);
        this.nameToPids.get(n).push(p.patient_id);
        tokenize(p.name).forEach(t => this.nameTokens.add(t));
      }
    }
    vec(toks) {
      const v = new Map(); let norm = 0;
      for (const [t, c] of counter(toks)) { const x = (1 + Math.log(c)) * (this.tidf.get(t) || 0); v.set(t, x); norm += x * x; }
      norm = Math.sqrt(norm) || 1;
      for (const [t, x] of v) v.set(t, x / norm);
      return v;
    }
    bm25(q, i, k1 = 1.5, b = 0.75) {
      const tf = this.tf[i], dl = this.len[i]; let s = 0;
      for (const term of q) { const f = tf.get(term); if (f) s += this.idf.get(term) * f * (k1 + 1) / (f + k1 * (1 - b + b * dl / this.avgdl)); }
      return s;
    }
    cos(qv, i) { const d = this.vecs[i]; let s = 0; for (const [t, w] of qv) s += w * (d.get(t) || 0); return s; }
    scope(query) {
      const q = query.toLowerCase();
      const ids = (q.match(/pt-\d{4}/g) || []).map(x => x.toUpperCase());
      if (ids.length) return ids;
      const pids = [];
      for (const [name, ps] of this.nameToPids) if (q.includes(name)) pids.push(...ps);
      return pids.length ? pids : null;
    }
    contentTerms(q) { return q.filter(t => !this.nameTokens.has(t) && !t.startsWith("pt-") && !DATE_RE.test(t)); }
    search(query, k = 5, mode = "hybrid") {
      const pids = this.scope(query);
      let q = tokenize(expand(query));
      if (pids) q = q.filter(t => !this.nameTokens.has(t) && !t.startsWith("pt-"));
      let cands;
      if (pids) { const s = new Set(); for (const p of pids) for (const i of (this.byPatient.get(p) || [])) s.add(i); cands = [...s].sort((a, b) => a - b); }
      else cands = this.docs.map((_, i) => i);
      const dates = new Set(tokenize(query).filter(t => DATE_RE.test(t)));
      if (dates.size) {
        const dated = cands.filter(i => dates.has(this.docs[i].date));
        if (dated.length) cands = dated;
      }
      const content = this.contentTerms(q);
      const asked = new Set(this.contentTerms(tokenize(expand(query, true))));
      if (!q.length || !cands.length) return { hits: [], pids };
      const order = (a, b) => b[0] - a[0] || a[1] - b[1];
      const bm = cands.map(i => [this.bm25(q, i), i]).sort(order);
      const qv = this.vec(q);
      const tf = cands.map(i => [this.cos(qv, i), i]).sort(order);
      let ranked;
      if (mode === "bm25") ranked = bm.filter(x => x[0] > 0);
      else if (mode === "tfidf") ranked = tf.filter(x => x[0] > 0);
      else {
        const fused = new Map();
        for (const lst of [bm, tf]) lst.forEach(([s, i], r) => { if (s > 0) fused.set(i, (fused.get(i) || 0) + 1 / (60 + r + 1)); });
        ranked = [...fused].map(([i, s]) => [s, i]).sort(order);
      }
      const hits = ranked.slice(0, k).map(([s, i]) => ({
        doc: this.docs[i], score: s, bm25: this.bm25(q, i), content_bm25: this.bm25(content, i),
        coverage: asked.size ? [...asked].filter(t => this.tf[i].has(t)).length / asked.size : 0,
      }));
      return { hits, pids };
    }
  }

  const ADVICE_RE = /\b(should\s+(i|he|she|they|we|the patient)|what\s+dose|how\s+much\s+\w+\s+should|increase\s+(the\s+|her\s+|his\s+)?dose|diagnose|is\s+it\s+safe|what\s+treatment|recommend|can\s+(i|he|she)\s+stop|cure)\b/i;
  const ADVICE_MSG = "ClinIntel summarizes what is documented in the records. It does not give diagnoses, dosing or treatment advice. Please ask a qualified clinician.";
  const NOT_FOUND_MSG = "I couldn't find this in the available records.";
  const sentences = text => text.split(/(?<=[.!?])\s+(?=[A-Z])/).map(s => s.trim()).filter(Boolean);
  const NUM_RE = /\d+(?:\.\d+)?(?:\/\d+)?/g;

  function groundedness(answerText, citations) {
    const nums = answerText.replace(/\[\d+\]|PT-\d{4}/g, "").match(NUM_RE) || [];
    if (!nums.length) return 1;
    const corpus = citations.map(c => c.text).join(" ");
    return Math.round(1000 * nums.filter(n => corpus.includes(n)).length / nums.length) / 1000;
  }

  function answer(engine, question, minCoverage = 0.3, k = 5, maxSentences = 2) {
    const t0 = (typeof performance !== "undefined" ? performance : Date).now();
    const ms = () => Math.round(((typeof performance !== "undefined" ? performance : Date).now() - t0) * 100) / 100;
    if (ADVICE_RE.test(question)) return { status: "refused", answer: ADVICE_MSG, citations: [], hits: [], latency_ms: ms() };
    const { hits, pids } = engine.search(question, k);
    const notFound = () => ({ status: "not_found", answer: NOT_FOUND_MSG, citations: [], hits, patient_scope: pids, latency_ms: ms() });
    if (!hits.length || Math.max(...hits.map(h => Math.round(h.coverage * 1e4) / 1e4)) < minCoverage) return notFound();
    const content = new Set(engine.contentTerms(tokenize(expand(question))));
    const scored = [];
    hits.slice(0, 3).forEach((h, rank) => {
      sentences(h.doc.text).forEach((s, pos) => {
        if (pos === 0) return;
        const st = new Set(tokenize(s));
        const overlap = [...content].filter(t => st.has(t));
        if (overlap.length) scored.push([overlap.reduce((a, t) => a + (engine.idf.get(t) || 0), 0) / (1 + 0.5 * rank), rank, pos, s]);
      });
    });
    if (!scored.length) return notFound();
    scored.sort((a, b) => b[0] - a[0] || a[1] - b[1] || a[2] - b[2]);
    const top = scored[0][0];
    const picked = scored.slice(0, maxSentences).filter(x => x[0] >= 0.5 * top).sort((a, b) => a[1] - b[1] || a[2] - b[2]);
    const ranks = [...new Set(picked.map(x => x[1]))].sort((a, b) => a - b);
    const no = new Map(ranks.map((r, n) => [r, n + 1]));
    const citations = ranks.map(r => ({ n: no.get(r), note_id: hits[r].doc.id, patient_id: hits[r].doc.pid, date: hits[r].doc.date,
      encounter_type: hits[r].doc.type, text: hits[r].doc.text, quoted: picked.filter(x => x[1] === r).map(x => x[3]) }));
    const text = ranks.map(r => {
      const d = hits[r].doc;
      return `${d.type} on ${d.date} (${d.pid}): ${picked.filter(x => x[1] === r).map(x => x[3]).join(" ")} [${no.get(r)}]`;
    }).join(" ");
    return { status: "answered", answer: text, citations, hits, patient_scope: pids, groundedness: groundedness(text, citations), latency_ms: ms() };
  }

  const api = { Engine, answer, tokenize, expand, groundedness };
  if (typeof module !== "undefined") module.exports = api; else root.ClinEngine = api;
})(this);
