"""Turn a graded run into one HTML page you can open in a browser to see how each answer was graded.

    python scripts/view_grades.py runs/eval/set11_gpt-oss-20b_handbook-recall-hard-100

Writes viewer.html into that folder (no server needed; the data is inside the page) and prints its path.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>__TITLE__</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#f6f7f9;--panel:#fff;--ink:#1b1f24;--muted:#667085;--line:#e1e4ea;--ok:#12805c;--okbg:#e5f5ee;--bad:#b42318;--badbg:#fdecea;--warn:#8a5a00;--warnbg:#fdf3d8;--sel:#eaf1ff}
@media(prefers-color-scheme:dark){:root{--bg:#14161a;--panel:#1c1f25;--ink:#e8eaee;--muted:#98a1b0;--line:#2c313a;--ok:#4cc79a;--okbg:#143328;--bad:#ff8a7d;--badbg:#3b1a17;--warn:#f0c060;--warnbg:#3a2f12;--sel:#22304a}}
*{box-sizing:border-box}body{margin:0;font:14px/1.5 -apple-system,Segoe UI,Arial,sans-serif;background:var(--bg);color:var(--ink);height:100vh;display:flex;flex-direction:column}
header{padding:10px 16px;background:var(--panel);border-bottom:1px solid var(--line)}
h1{font-size:15px;margin:0 0 6px}.stats{display:flex;gap:18px;flex-wrap:wrap;color:var(--muted);font-size:13px}.stats b{color:var(--ink)}
.bar{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px;align-items:center}
select,input{font:inherit;padding:4px 8px;border:1px solid var(--line);border-radius:6px;background:var(--panel);color:var(--ink)}input{flex:1;min-width:160px}
main{flex:1;display:flex;min-height:0}
#list{width:380px;max-width:42%;overflow:auto;border-right:1px solid var(--line);background:var(--panel)}
.row{padding:8px 12px;border-bottom:1px solid var(--line);cursor:pointer}.row.sel{background:var(--sel)}
.row .q{color:var(--muted);font-size:12.5px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.tag{display:inline-block;padding:0 7px;border-radius:99px;font-size:11.5px;font-weight:600;margin-right:4px;border:1px solid var(--line);color:var(--muted)}
.pass{background:var(--okbg);color:var(--ok);border-color:transparent}.fail{background:var(--badbg);color:var(--bad);border-color:transparent}.raise,.ungraded{background:var(--warnbg);color:var(--warn);border-color:transparent}
#detail{flex:1;overflow:auto;padding:16px 22px}
h2{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);margin:18px 0 6px}
.box{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:10px 14px;white-space:pre-wrap;overflow-wrap:anywhere}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:12px}@media(max-width:900px){.cols{grid-template-columns:1fr}}
table{border-collapse:collapse;width:100%;background:var(--panel);border:1px solid var(--line);border-radius:8px}
th,td{padding:6px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top;font-size:13px}th{color:var(--muted);font-weight:600}
td.c{text-align:center;width:64px}.y{color:var(--ok);font-weight:700}.n{color:var(--bad);font-weight:700}
.verdict{font-size:16px;font-weight:700}details{margin-top:6px}summary{cursor:pointer;color:var(--muted)}
.muted{color:var(--muted)}.empty{padding:40px;color:var(--muted)}
</style></head><body>
<header><h1>__TITLE__</h1><div class="stats" id="stats"></div>
<div class="bar"><select id="fv"><option value="">All verdicts</option><option value="pass">Accurate</option><option value="fail">Not accurate</option><option value="complete">Complete</option><option value="incomplete">Accurate but not complete</option><option value="overturned">Passed by the blind check</option><option value="upheld">Failed by the blind check</option></select>
<select id="ft"><option value="">All types</option></select><select id="fd"><option value="">Decided by anyone</option></select>
<input id="fs" placeholder="Search questions, answers, reasons, ids"><span class="muted" id="count"></span></div></header>
<main><div id="list"></div><div id="detail"><div class="empty">Pick a question on the left. Arrow keys move up and down.</div></div></main>
<script>
const D = __DATA__;
const $ = s => document.querySelector(s), esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const rep = D.report, R = D.rows, pct = x => x == null ? "n/a" : (100 * x).toFixed(0) + "%";
$("#stats").innerHTML = `<span>Accuracy <b>${rep.accuracy.count}/${rep.accuracy.questions} (${pct(rep.accuracy.rate)})</b></span>
 ${rep.accuracy_after_review ? `<span>After review <b>${rep.accuracy_after_review.count}/${rep.accuracy_after_review.questions} (${pct(rep.accuracy_after_review.rate)})</b> · ${rep.accuracy_after_review.overturned} passed by blind check</span>` : ""}
 <span>Completeness <b>${rep.completeness.count}/${rep.completeness.questions} (${pct(rep.completeness.rate)})</b></span>
 <span>Sent to ${esc(rep.grading.senior)} <b>${rep.grading.sent_to_senior}</b></span>
 ${rep.system ? `<span>System <b>${esc(rep.system.system)} · ${esc(rep.system.llm_model)}</b></span>` : ""}`;
const uniq = k => [...new Set(R.map(r => r[k]).filter(Boolean))].sort();
$("#ft").innerHTML += uniq("question_type").map(t => `<option>${esc(t)}</option>`).join("");
$("#fd").innerHTML += uniq("decided_by").map(t => `<option value="${esc(t)}">Decided by ${esc(t)}</option>`).join("");
let shown = [], cur = null;
const tag = (v, text) => `<span class="tag ${esc(v)}">${esc(text ?? v)}</span>`;
const mark = v => v === true ? '<span class="y">✓</span>' : v === false ? '<span class="n">✕</span>' : '<span class="muted">–</span>';
function filter() {
  const v = $("#fv").value, t = $("#ft").value, d = $("#fd").value, s = $("#fs").value.toLowerCase();
  shown = R.filter(r => (!v || (v === "complete" ? r.complete : v === "incomplete" ? r.accuracy === "pass" && !r.complete
      : v === "overturned" ? r.review && r.review.counted : v === "upheld" ? r.review && !r.review.counted : r.accuracy === v))
    && (!t || r.question_type === t) && (!d || r.decided_by === d)
    && (!s || [r.id, r.question, r.response, r.reference_answer, r.why, r.contradiction].join(" ").toLowerCase().includes(s)));
  $("#count").textContent = `${shown.length} of ${R.length}`;
  $("#list").innerHTML = shown.map(r => `<div class="row${r.id === cur ? " sel" : ""}" data-id="${esc(r.id)}">
    ${tag(r.accuracy, r.accuracy === "pass" ? "accurate" : r.accuracy === "fail" ? "not accurate" : r.accuracy)}${r.complete ? tag("pass", "complete") : ""}
    ${r.review && r.review.counted ? tag("pass", "blind check: pass") : ""}<span class="tag">${esc(r.question_type)}</span>${r.escalated ? `<span class="tag raise">${esc(D.senior)}</span>` : ""}<span class="muted">${esc(r.id)}</span>
    <div class="q">${esc(r.question)}</div></div>`).join("") || '<div class="empty">Nothing matches.</div>';
  document.querySelectorAll(".row").forEach(e => e.onclick = () => show(e.dataset.id));
}
function show(id) {
  cur = id; const r = R.find(x => x.id === id), x = D.extra[id] || {}, gs = Object.keys(r.graders || {});
  document.querySelectorAll(".row").forEach(e => e.classList.toggle("sel", e.dataset.id === id));
  const who = [...gs, ...(r.senior ? [D.senior] : [])];
  const verdicts = gs.map(g => { const a = r.graders[g]; return `<tr><td><b>${esc(g)}</b></td><td>${a ? tag(a.verdict) : '<span class="muted">no answer</span>'}</td><td>${esc(a && a.why)}${a && a.contradiction ? `<div class="n" style="font-weight:400">Contradiction: ${esc(a.contradiction)}</div>` : ""}</td></tr>`; }).join("")
    + (r.senior ? `<tr><td><b>${esc(D.senior)}</b> <span class="muted">(final)</span></td><td>${tag(r.senior.verdict)}</td><td>${esc(r.senior.why)}${r.senior.contradiction ? `<div class="n" style="font-weight:400">Contradiction: ${esc(r.senior.contradiction)}</div>` : ""}</td></tr>` : "");
  $("#detail").innerHTML = `<div><span class="verdict">${esc(r.id)}</span> &nbsp;${tag(r.accuracy, r.accuracy === "pass" ? "accurate" : r.accuracy === "fail" ? "not accurate" : r.accuracy)}
    ${tag(r.complete ? "pass" : "", r.complete ? "complete" : "not complete")}<span class="tag">${esc(r.question_type)}</span><span class="tag">${esc(r.difficulty)}</span>
    <span class="muted">decided by ${esc(r.decided_by)}${r.escalated ? " · " + esc(r.escalated) : ""}</span></div>
   <h2>Question</h2><div class="box">${esc(r.question)}</div>
   <div class="cols"><div><h2>System's response</h2><div class="box">${esc(r.response) || '<span class="muted">no response</span>'}</div></div>
   <div><h2>Reference answer</h2><div class="box">${esc(r.reference_answer)}</div></div></div>
   <h2>Key points · required ${esc(r.required_covered ?? "–")} · optional ${esc(r.optional_covered ?? "–")}</h2>
   <table><tr><th>Key point</th><th>Role</th>${who.map(g => `<th class="c">${esc(g)}</th>`).join("")}<th class="c">Counted</th></tr>
   ${r.key_points.map(k => `<tr><td>${esc(k.text)}</td><td>${esc(k.role)}</td>${who.map(g => `<td class="c">${mark(k[g])}</td>`).join("")}<td class="c">${mark(k.covered)}</td></tr>`).join("")}</table>
   <h2>Graders</h2>${verdicts ? `<table><tr><th>Grader</th><th>Verdict</th><th>Reason</th></tr>${verdicts}</table>` : `<div class="box">${esc(r.why)}</div>`}
   ${r.review ? `<h2>Blind check · ${esc(rep.accuracy_after_review ? rep.accuracy_after_review.reviewer : "")} saw only the question and the response, with the ECE and SGS handbooks and the supplement</h2>
     <div class="box">${tag(r.review.counted ? "pass" : "fail", r.review.counted ? "pass: counts as accurate after review" : "fail: still not accurate")}
     <span class="tag">${esc(r.review.category)}</span>\n${esc(r.review.why)}${r.review.quote ? `\n\n<b>${esc({ece: "ECE handbook", sgs: "SGS handbook", supplement: "Supplemental Information"}[r.review.source] || "Source")}${r.review.quote_found === false ? " (quote NOT found)" : ""}:</b> “${esc(r.review.quote)}”` : ""}</div>` : ""}
   ${x.chunks ? `<h2>Retrieval · ${x.evidence_retrieved}/${x.evidence_quotes} evidence quotes found · ${x.total_seconds ? x.total_seconds.toFixed(0) + " s" : ""}</h2>
     ${x.chunks.map(c => `<details><summary>Chunk ${esc(c.rank)} · ${esc((c.metadata || {}).section || (c.metadata || {}).source || c.id)} · distance ${c.distance == null ? "" : c.distance.toFixed(3)}</summary><div class="box">${esc(c.text)}</div></details>`).join("")}` : ""}`;
  $("#detail").scrollTop = 0;
}
["fv","ft","fd"].forEach(i => $("#" + i).onchange = filter); $("#fs").oninput = filter;
document.onkeydown = e => { if (e.target.tagName === "INPUT" || !["ArrowDown","ArrowUp"].includes(e.key)) return; e.preventDefault();
  const i = shown.findIndex(r => r.id === cur), n = shown[Math.max(0, Math.min(shown.length - 1, i + (e.key === "ArrowDown" ? 1 : -1)))];
  if (n) { show(n.id); document.querySelector(".row.sel")?.scrollIntoView({block: "nearest"}); } };
filter(); if (shown[0]) show(shown[0].id);
</script></body></html>"""


def build(run_dir: Path) -> Path:
    load = lambda p: [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
    rows = load(run_dir / "graded.jsonl")
    report = json.loads((run_dir / "report.json").read_text())
    keep = ("chunks", "evidence_quotes", "evidence_retrieved", "total_seconds", "error")
    extra = {r["id"]: {k: r[k] for k in keep if k in r} for r in load(run_dir / "responses.jsonl")} if (run_dir / "responses.jsonl").exists() else {}
    data = {"rows": rows, "report": report, "extra": extra, "senior": report["grading"]["senior"]}
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    out = run_dir / "viewer.html"
    out.write_text(PAGE.replace("__TITLE__", f"Grading: {run_dir.name}").replace("__DATA__", blob))
    return out


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    print(build(Path(sys.argv[1]).resolve()))
