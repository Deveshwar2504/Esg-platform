const $ = (s) => document.querySelector(s);
// every value that comes from a document or the server is escaped before it reaches the page
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const tag = (s) => `<span class="tag ${esc(s)}">${esc(s).replace(/_/g, " ")}</span>`;
const table = (head, rows) => rows.length
  ? `<table><thead><tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table>`
  : "<p>Nothing here yet.</p>";
const TABS = ["Overview", "Workflow", "Documents", "Answers", "Conflicts", "Calculations", "Compliance", "Evidence Search", "Monitoring", "Audit", "Report", "Agents"];
const ALL_PIPELINE = ["orchestrator", "planner", "research", "web_search", "web_scraping", "document_extraction", "esg_mapping", "rag", "calculation", "compliance", "verification", "report_generation"];
let runId = null, docId = null, tab = "Workflow", data = null, last = "", lastStatus = "";
let docsCache = [], answerFilter = "all", answerQuery = "";

function say(text) {
  const box = $("#message");
  box.textContent = text;
  box.style.display = "block";
  clearTimeout(say.timer);
  say.timer = setTimeout(() => (box.style.display = "none"), 6000);
}

async function api(url, options = {}) {
  options.headers = { ...(options.headers || {}), "X-App-Token": $("#token").value };
  const response = await fetch(url, options);
  const isJson = response.headers.get("content-type")?.includes("json");
  const body = isJson ? await response.json() : await response.text();
  if (!response.ok) throw new Error(body.detail || response.statusText);
  return body;
}
const postJson = (url, body) => api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

async function refreshLists() {
  const [docs, runs] = await Promise.all([api("/api/documents"), api("/api/runs")]);
  docsCache = docs;
  $("#docs").innerHTML = docs.map((d) => {
    const warn = (d.warnings || []).length ? ` <span class="tag needs_review" title="${esc(d.warnings.join('; '))}">${d.warnings.length} warn</span>` : "";
    const roleTag = d.doc_role && d.doc_role !== "company_evidence" ? ` · ${tag(d.doc_role)}` : "";
    return `<li><button class="plain" data-doc="${d.id}">${esc(d.name)}</button>${warn}<br><small>${d.facts} facts · ${tag(d.source_type)}${roleTag}${d.duplicate_of ? " · duplicate" : ""}</small></li>`;
  }).join("") || "<li><small>No documents uploaded yet.</small></li>";
  $("#runs").innerHTML = runs.map((r) => `<li><button class="plain" data-run="${r.id}">Run ${r.id}</button> ${tag(r.status)}<br><small>${esc(r.objective)}</small></li>`).join("") || "<li><small>No runs yet.</small></li>";
}

function stackedBar(title, segments) {
  const total = segments.reduce((s, x) => s + x.count, 0);
  if (!total) return "";
  return `<div class="chart-card"><b>${esc(title)}</b><div class="stacked">` +
    segments.filter((s) => s.count > 0).map((s) => `<span style="width:${(100 * s.count / total).toFixed(1)}%;background:${s.color}" title="${esc(s.label)}: ${s.count}"></span>`).join("") +
    `</div><div class="legend">${segments.map((s) => `<span><i style="background:${s.color}"></i>${esc(s.label)}: <b>${s.count}</b></span>`).join("")}</div></div>`;
}

function pipelineHtml(tasks) {
  const byName = Object.fromEntries(tasks.map((t) => [t.agent, t]));
  const planned = tasks.some((t) => t.seq >= 2);
  return `<div class="pipeline">${ALL_PIPELINE.map((name, idx) => {
    const t = byName[name];
    const st = t ? t.status : (planned ? "skipped" : "pending");
    return `${idx ? '<span class="arrow">→</span>' : ""}<span class="step ${esc(st)}">${esc(name.replace(/_/g, " "))} <small>(${esc(st)})</small></span>`;
  }).join("")}</div>`;
}

function renderMarkdown(md) {
  const lines = String(md || "").split("\n");
  let html = "", inTable = false, inList = false;
  const closeBlocks = () => {
    if (inTable) { html += "</tbody></table>"; inTable = false; }
    if (inList) { html += "</ul>"; inList = false; }
  };
  for (let i = 0; i < lines.length; i++) {
    const ln = lines[i];
    if (ln.startsWith("# ")) { closeBlocks(); html += `<h1>${esc(ln.slice(2))}</h1>`; }
    else if (ln.startsWith("## ")) { closeBlocks(); html += `<h2>${esc(ln.slice(3))}</h2>`; }
    else if (ln.startsWith("|")) {
      if (inList) { html += "</ul>"; inList = false; }
      const cells = ln.slice(1, -1).split("|").map((c) => c.trim());
      if (/^[\-\s|]+$/.test(ln)) continue;
      if (!inTable) {
        inTable = true;
        html += `<table><thead><tr>${cells.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>`;
      } else {
        html += `<tr>${cells.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`;
      }
    } else if (ln.startsWith("- ")) {
      if (inTable) { html += "</tbody></table>"; inTable = false; }
      if (!inList) { html += "<ul>"; inList = true; }
      html += `<li>${esc(ln.slice(2))}</li>`;
    } else if (ln.trim()) {
      closeBlocks();
      html += `<p>${esc(ln)}</p>`;
    } else {
      closeBlocks();
    }
  }
  closeBlocks();
  return html;
}

function answerRowsHtml() {
  const q = answerQuery.trim().toLowerCase();
  const filtered = data.answers.filter((a) =>
    (answerFilter === "all" || a.status === answerFilter) &&
    (!q || `${a.qid} ${a.question} ${a.metric} ${a.value} ${a.facility}`.toLowerCase().includes(q)));
  return table(["ID", "Question", "Status", "Answer", "Evidence", "Review"], filtered.map((a) => [
    esc(a.qid),
    esc(a.question) + `<br><small>${esc(a.metric)} ${esc(a.year)} ${esc(a.facility)}</small>`,
    tag(a.status) + `<br><small>confidence ${a.confidence}</small>`,
    `${esc(a.value).slice(0, 200)} ${esc(a.unit)}<br><small>${esc(a.note)}</small>`,
    a.evidence.map((e) => `<details><summary>${esc(e.document)}, ${esc(e.locator)}</summary><pre>${esc(e.snippet)}</pre></details>`).join(""),
    `<button class="plain" data-review="approved" data-id="${a.id}">Approve</button> ` +
    `<button class="plain" data-review="rejected" data-id="${a.id}">Reject</button> ` +
    `<button class="plain" data-edit-ans="${a.id}" data-val="${esc(a.value)}" data-unit="${esc(a.unit)}">Edit</button> ` +
    `<button class="plain" data-lineage="${a.id}">Lineage</button>`
  ]));
}

function renderLineage(info) {
  const sources = (info.sources || []).filter(Boolean).map((s) =>
    `<li><b>${esc(s.name)}</b> (${esc(s.locator)}, conf ${s.confidence})<br><small>sha256: ${esc((s.sha256 || "").slice(0, 16))}…${s.url ? ` · ${esc(s.url)}` : ""}</small></li>`).join("");
  const approvals = (info.approvals || []).map((a) =>
    `<li>${tag(a.action)} by <b>${esc(a.actor)}</b> at ${esc(a.ts)}${a.note ? ` — ${esc(a.note)}` : ""}</li>`).join("");
  return `<h3>Audit lineage: ${esc(info.question.qid)}</h3>
    <div class="lineage-grid">
      <div class="lineage-card"><b>1. Question</b><p>${esc(info.question.text)}</p></div>
      <div class="lineage-card"><b>2. Agent task</b><p>${info.agent_task ? `${esc(info.agent_task.agent)} (#${info.agent_task.id})<br><small>${esc(info.agent_task.started_at)} → ${esc(info.agent_task.finished_at)}</small>` : "—"}</p></div>
      <div class="lineage-card"><b>3. Answer</b><p>${tag(info.answer.status)} ${esc(info.answer.value)} ${esc(info.answer.unit)}<br><small>${esc(info.answer.note)}</small></p></div>
      <div class="lineage-card"><b>4. Calculation</b><p>${info.calculation ? `${esc(info.calculation.formula)}<br><small>Factor version: ${esc(info.calculation.factor_version)}</small>` : "Direct extracted fact / passage"}</p></div>
      <div class="lineage-card"><b>5. Sources</b><ul>${sources || "<li>None</li>"}</ul></div>
      <div class="lineage-card"><b>6. Approvals</b><ul>${approvals || "<li>No human review recorded yet</li>"}</ul></div>
    </div>
    <details><summary>Raw lineage JSON</summary><pre>${esc(JSON.stringify(info, null, 2))}</pre></details>`;
}

const VIEWS = {
  Overview: () => {
    const totalFacts = docsCache.reduce((s, d) => s + (d.facts || 0), 0);
    const companyDocs = docsCache.filter((d) => !d.doc_role || d.doc_role === "company_evidence").length;
    const answers = data?.answers || [];
    const conflicts = data?.conflicts || [];
    const calcs = data?.calculations || [];
    const comp = data?.compliance || [];
    return `<h2>Platform Overview</h2>` +
      `<div class="cards">` +
      `<div><b>${docsCache.length}</b>uploaded docs (${companyDocs} evidence)</div>` +
      `<div><b>${totalFacts}</b>extracted ESG facts</div>` +
      `<div><b>${answers.length}</b>questionnaire items</div>` +
      `<div><b>${answers.filter((a) => a.status === "answered").length}</b>verified answers</div>` +
      `<div><b>${answers.filter((a) => a.status === "needs_review").length}</b>pending verification</div>` +
      `<div><b>${answers.filter((a) => a.status === "missing").length}</b>missing evidence</div>` +
      `<div><b>${conflicts.filter((c) => c.status === "open").length}</b>open conflicts</div>` +
      `<div><b>${calcs.length}</b>calculations</div></div>` +
      (data ? pipelineHtml(data.tasks) +
        stackedBar("Compliance summary", [
          { label: "Disclosed", count: comp.filter((c) => c.status === "disclosed").length, color: "#1f6f4a" },
          { label: "Missing", count: comp.filter((c) => c.status === "missing_disclosure").length, color: "#78909c" },
          { label: "Insufficient", count: comp.filter((c) => c.status === "insufficient_evidence").length, color: "#b8843f" },
          { label: "Non-compliance", count: comp.filter((c) => c.status === "non_compliance").length, color: "#9e4740" },
        ]) : `<p>Upload evidence in step 1 and click <b>Start run</b> to execute the 12-agent workflow.</p>`);
  },

  Documents: () => {
    return `<h2>Document Management (${docsCache.length})</h2>` +
      table(["ID", "Document", "Kind", "Source", "Role", "Facts", "Warnings", "Actions"], docsCache.map((d) => [
        d.id,
        `<button class="plain" data-doc="${d.id}">${esc(d.name)}</button>`,
        esc(d.kind),
        tag(d.source_type),
        tag(d.doc_role || "company_evidence"),
        d.facts,
        `<small>${esc((d.warnings || []).join("; ") || "-")}</small>`,
        `<button class="danger" data-del-doc="${d.id}">Delete</button>`,
      ]));
  },

  Workflow: () => {
    const totalFacts = docsCache.reduce((s, d) => s + (d.facts || 0), 0);
    const openConflicts = data.conflicts.filter((c) => c.status === "open").length;
    const overview = `<div class="cards">` +
      `<div><b>${docsCache.length}</b>documents</div>` +
      `<div><b>${totalFacts}</b>extracted facts</div>` +
      `<div><b>${data.answers.length}</b>questions</div>` +
      `<div><b>${data.answers.filter((a) => a.status === "answered").length}</b>verified answers</div>` +
      `<div><b>${openConflicts}</b>open conflicts</div>` +
      `<div><b>${data.calculations.length}</b>calculations</div></div>`;
    return `<div class="toolbar"><h2 style="margin:0;flex:1">Run ${runId} ${tag(data.run.status)}</h2>` +
      (data.run.status === "failed" ? `<button data-resume>Resume from failed agent</button> ` : "") +
      `<button class="danger" data-del-run="${runId}">Delete run</button></div>` +
      overview + pipelineHtml(data.tasks) +
      table(["#", "Agent", "Status", "Attempts", "Time (ms)", "Output / error"], data.tasks.map((t, i) => [
        i + 1, esc(t.agent), tag(t.status), t.attempts, t.latency_ms ?? "",
        t.error ? `<span class="tag failed">error</span> ${esc(t.error)}` : t.output ? `<details><summary>view</summary><pre>${esc(JSON.stringify(t.output, null, 2).slice(0, 4000))}</pre></details>` : ""]));
  },

  Answers: () => {
    const count = (s) => data.answers.filter((a) => a.status === s).length;
    const answered = data.answers.filter((a) => a.status === "answered");
    const withEv = answered.filter((a) => a.evidence && a.evidence.length).length;
    const evPct = answered.length ? Math.round((100 * withEv) / answered.length) : 0;
    const vTask = data.tasks.find((t) => t.agent === "verification" && t.output);
    const vOut = vTask?.output;
    const vPct = vOut && vOut.checked ? `${vOut.passed}/${vOut.checked} (${Math.round((100 * vOut.passed) / vOut.checked)}%)` : "—";
    const bar = stackedBar("Questionnaire coverage breakdown", [
      { label: "Answered", count: count("answered"), color: "#1f6f4a" },
      { label: "Needs review", count: count("needs_review"), color: "#4b7f8c" },
      { label: "Conflict", count: count("conflict"), color: "#9e4740" },
      { label: "Missing", count: count("missing"), color: "#a6b2ac" },
    ]);
    return `<div class="cards">${["answered", "needs_review", "conflict", "missing"].map((s) => `<div><b>${count(s)}</b>${s.replace("_", " ")}</div>`).join("")}` +
      `<div><b>${answered.length ? `${withEv}/${answered.length} (${evPct}%)` : "—"}</b>evidence coverage</div>` +
      `<div><b>${vPct}</b>validation pass</div></div>` + bar +
      `<div class="toolbar">` +
      `<select id="ans-filter">${["all", "answered", "needs_review", "conflict", "missing"].map((s) => `<option value="${s}"${answerFilter === s ? " selected" : ""}>Filter: ${s.replace("_", " ")}</option>`).join("")}</select>` +
      `<input id="ans-search" type="search" value="${esc(answerQuery)}" placeholder="Search questions or values…">` +
      `<a class="btn plain" href="/api/runs/${runId}/answers.csv">Download CSV</a>` +
      `</div><div id="ans-table">${answerRowsHtml()}</div><div id="lineage"></div>`;
  },

  Conflicts: () => data.conflicts.length ? data.conflicts.map((c) =>
    `<h2>${esc(c.metric)} ${esc(c.year)} ${esc(c.facility)} ${tag(c.status)}</h2><p>${esc(c.reason)}<br>${esc(c.request)}</p>` +
    table(["Value", "Facility", "Source", "Type", "Text", ""], c.candidates.map((x) => [
      `${x.value} ${esc(x.unit)}<br><small>${esc(x.raw)}, ${esc(x.basis)}</small>`, esc(x.facility || "company"),
      `${esc(x.document)}, ${esc(x.locator)}`, tag(x.source_type), esc(x.snippet),
      c.status === "open" && x.facility === c.facility ? `<button data-choose="${c.id}" data-fact="${x.fact_id}">Use this value</button>` : c.chosen_fact === x.fact_id ? tag("resolved") : ""]))).join("") : "<p>No conflicts detected.</p>",

  Calculations: async () => {
    const f = await api("/api/factors");
    const ghg = data.calculations.filter((c) => c.unit === "tCO2e");
    const maxGhg = Math.max(1, ...ghg.map((c) => c.value || 0));
    const chart = ghg.length
      ? `<div class="chart-card"><b>Emissions breakdown (tCO2e)</b>${ghg.map((c) =>
          `<div class="hbar-row"><span>${esc(c.metric.replace(/_/g, " "))} (${esc(c.year)})</span>` +
          `<div class="hbar-track"><div class="hbar-fill" style="width:${Math.max(2, Math.round(100 * c.value / maxGhg))}%"></div></div>` +
          `<b>${c.value} tCO2e</b></div>`).join("")}</div>`
      : "";
    return `<h2>Computed KPIs &amp; Emissions</h2>` + chart +
      table(["Metric", "Year", "Facility", "Value", "Formula", "Factors"], data.calculations.map((c) => [
        esc(c.metric), esc(c.year), esc(c.facility || "company"), `${c.value} ${esc(c.unit)}`, esc(c.formula),
        c.inputs.filter((i) => i.factor_id).map((i) => `<small>${esc(i.factor_id)}: ${esc(i.factor_source)}</small>`).join("<br>") + `<br><small>version ${esc(c.factor_version)}</small>`])) +
      `<h3>Versioned emission factors (${esc(f.version)})</h3><p><small>${esc(f.note)}</small></p>` +
      table(["Factor ID", "Activity", "Year", "kgCO2e / unit", "Source", "Verification"], f.factors.map((x) => [
        esc(x.id), esc(x.activity), esc(x.year), `${x.kgco2e_per_unit} / ${esc(x.unit)}`, esc(x.source), esc(x.verified)]));
  },

  Compliance: () => {
    const count = (s) => data.compliance.filter((c) => c.status === s).length;
    const statuses = ["disclosed", "missing_disclosure", "insufficient_evidence", "non_compliance", "pending_review", "not_applicable", "not_material"];
    const bar = stackedBar("Compliance status distribution", [
      { label: "Disclosed", count: count("disclosed"), color: "#1f6f4a" },
      { label: "Missing disclosure", count: count("missing_disclosure"), color: "#78909c" },
      { label: "Insufficient evidence", count: count("insufficient_evidence"), color: "#b8843f" },
      { label: "Non-compliance", count: count("non_compliance"), color: "#9e4740" },
      { label: "Pending review", count: count("pending_review"), color: "#4b7f8c" },
      { label: "N/A or Not material", count: count("not_applicable") + count("not_material"), color: "#b8c2bc" },
    ]);
    return `<div class="cards">${statuses.map((s) => `<div><b>${count(s)}</b>${s.replace(/_/g, " ")}</div>`).join("")}</div>` + bar +
      table(["Framework", "Code", "Requirement", "Status", "Reason"], data.compliance.map((c) =>
        [esc(c.framework), esc(c.code), esc(c.title), tag(c.status), esc(c.reason)]));
  },

  "Evidence Search": () => `<form id="search-form" class="toolbar">
    <input name="q" required placeholder="Search evidence (e.g. anti-bribery, scope 1, water)" style="min-width:260px">
    <input name="year" placeholder="Year (e.g. FY2024-25)" style="width:130px">
    <input name="facility" placeholder="Facility" style="width:120px">
    <input name="company" placeholder="Company" style="width:120px">
    <button type="submit">Hybrid search</button>
  </form><div id="search-results"><p>Enter a query to run BM25 + LSA hybrid retrieval across non-duplicate documents.</p></div>`,

  Monitoring: () => {
    const u = data.usage, max = Math.max(1, ...data.tasks.map((t) => t.latency_ms || 0));
    return `<div class="cards">${Object.entries({ "agent time (ms)": u.agent_ms, "tool calls": u.tool_calls, "LLM calls": u.llm_calls, tokens: u.tokens, "cost (USD)": u.cost_usd, retries: u.retries, errors: u.errors })
      .map(([k, v]) => `<div><b>${v}</b>${k}</div>`).join("")}</div><h2>Execution timeline</h2>` +
      table(["Agent", "Started (UTC)", "Duration", ""], data.tasks.map((t) => [esc(t.agent), esc((t.started_at || "").slice(11, 19)),
        `<div class="bar ${t.status}" style="width:${Math.round(240 * (t.latency_ms || 0) / max)}px"></div>`, `${t.latency_ms ?? "-"} ms`])) +
      "<h2>Calls and errors</h2>" + table(["Type", "Name", "ms", "Tokens", "OK", "Detail"], data.events.map((e) => [
        esc(e.type), esc(e.name), e.latency_ms, e.tokens_in + e.tokens_out, e.ok ? "yes" : "no", `<small>${esc(e.detail).slice(0, 300)}</small>`]));
  },

  Audit: () => table(["When (UTC)", "Who", "Target", "Action", "Note"], data.approvals.map((a) =>
    [esc(a.ts), esc(a.actor), `${esc(a.target_type)} ${a.target_id}`, esc(a.action), esc(a.note)])),

  Report: async () => {
    const text = await api(`/api/runs/${runId}/report`);
    return `<div class="toolbar">` +
      `<a class="btn" href="/api/runs/${runId}/report.pdf">Download PDF</a>` +
      `<a class="btn plain" download="esg-report-run-${runId}.md" href="data:text/markdown;charset=utf-8,${encodeURIComponent(text)}">Download Markdown</a>` +
      `<a class="btn plain" href="/api/runs/${runId}/answers.csv">Download Answers CSV</a>` +
      `</div><div class="md-report">${renderMarkdown(text)}</div>` +
      `<details><summary>Raw Markdown source</summary><pre>${esc(text)}</pre></details>`;
  },

  Agents: async () => table(["ID", "Agent", "Status", "Role", "Inputs", "Outputs", "Tools", "Runs / failures (avg ms)"], (await api("/api/agents")).map((a) => [
    esc(a.agent_id || ""), esc(a.name), tag(a.status || "ready"), esc(a.description), esc(JSON.stringify(a.inputs)), esc(JSON.stringify(a.outputs)), esc(a.tools.join(", ")),
    `${a.stats.runs || 0} / ${a.stats.failures || 0}${a.stats.avg_ms != null ? ` (${Math.round(a.stats.avg_ms)} ms)` : ""}${a.last_error ? `<br><small>${esc(a.last_error.slice(0, 100))}</small>` : ""}`])),

  Document: async () => {
    const info = await api(`/api/documents/${docId}`);
    const d = info.document;
    return `<div class="toolbar"><h2 style="margin:0;flex:1">${esc(d.name)} ${tag(d.source_type)} ${tag(d.doc_role || "company_evidence")}</h2>` +
      `<button class="danger" data-del-doc="${d.id}">Delete document</button></div>` +
      `<p><small>Type: ${esc(d.kind)} · SHA256: ${esc(d.sha256)} · Retrieved: ${esc(d.retrieved_at)}${d.url ? ` · URL: ${esc(d.url)}` : ""}${d.duplicate_of ? ` · Duplicate of #${d.duplicate_of}` : ""}</small></p>` +
      (d.warnings.length ? `<p><b>Warnings:</b> ${d.warnings.map((w) => tag("needs_review") + " " + esc(w)).join(" ")}</p>` : "") +
      `<h3>Extracted facts (${info.facts.length})</h3>` +
      table(["Metric", "Value", "Raw", "Year", "Facility", "Basis", "Locator", "Conf"], info.facts.map((f) => [
        esc(f.metric), `${f.value} ${esc(f.unit)}`, `${esc(f.raw_value)} ${esc(f.raw_unit)}`,
        esc(f.year), esc(f.facility || "company"), esc(f.basis), esc(f.locator), f.confidence])) +
      `<h3>Text chunks (${info.chunks.length})</h3>` +
      info.chunks.map((c) => `<details><summary>${esc(c.locator)}</summary><pre>${esc(c.text.slice(0, 3000))}</pre></details>`).join("");
  }
};

async function render(force) {
  $("#tabs").innerHTML = TABS.map((t) => `<button class="plain" data-tab="${t}" aria-current="${t === tab}">${t}</button>`).join("");
  const noRunNeeded = tab === "Agents" || tab === "Evidence Search" || tab === "Document" || tab === "Documents" || (tab === "Overview" && !runId);
  if (!noRunNeeded && !runId) return;
  try {
    if (runId && tab !== "Document") {
      data = await api(`/api/runs/${runId}`);
      if (data?.run?.status && data.run.status !== lastStatus) {
        lastStatus = data.run.status;
        refreshLists();
      }
    }
    const stamp = JSON.stringify([tab, docId, docsCache.length, data?.run, data?.tasks, data?.approvals, data?.conflicts]);
    if (!force && stamp === last) return;
    last = stamp;
    $("#view").innerHTML = await VIEWS[tab]();
  } catch (error) {
    $("#view").innerHTML = `<p>${esc(error.message)}</p>`;
  }
}

function askReviewer(title, requireNote, editInit = null) {
  return new Promise((resolve) => {
    const dlg = $("#review-modal");
    $("#review-title").textContent = title;
    const editWrap = $("#rev-edit-wrap");
    if (editInit) {
      editWrap.hidden = false;
      $("#rev-value").required = true;
      $("#rev-value").value = editInit.value || "";
      $("#rev-unit").value = editInit.unit || "";
    } else {
      editWrap.hidden = true;
      $("#rev-value").required = false;
    }
    $("#rev-actor").value = localStorage.getItem("esg_reviewer") || "";
    $("#rev-note").value = "";
    $("#rev-note").required = !!requireNote;
    const cleanup = (val) => { dlg.close(); resolve(val); };
    $("#rev-cancel").onclick = () => cleanup(null);
    dlg.oncancel = () => cleanup(null);
    $("#review-form").onsubmit = (e) => {
      e.preventDefault();
      const actor = $("#rev-actor").value.trim();
      const note = $("#rev-note").value.trim();
      const edited_value = $("#rev-value").value.trim();
      const edited_unit = $("#rev-unit").value.trim();
      if (!actor || (requireNote && !note) || (editInit && !edited_value)) return;
      localStorage.setItem("esg_reviewer", actor);
      cleanup(editInit ? { actor, note, edited_value, edited_unit } : { actor, note });
    };
    dlg.showModal();
  });
}

document.addEventListener("input", (event) => {
  if (event.target.id === "ans-search" && data) {
    answerQuery = event.target.value;
    $("#ans-table").innerHTML = answerRowsHtml();
  }
});

document.addEventListener("change", (event) => {
  if (event.target.id === "ans-filter" && data) {
    answerFilter = event.target.value;
    $("#ans-table").innerHTML = answerRowsHtml();
  }
});

document.addEventListener("submit", async (event) => {
  if (event.target.id !== "search-form") return;
  event.preventDefault();
  const params = new URLSearchParams(new FormData(event.target));
  try {
    const hits = await api(`/api/search?${params}`);
    $("#search-results").innerHTML = table(["Document", "Type", "Locator", "Scores", "Text"], hits.map((h) => [
      esc(h.document), tag(h.source_type), esc(h.locator),
      `RRF ${h.score}<br><small>sem ${h.semantic} · ovl ${h.overlap}</small>`,
      `<pre>${esc(h.text.slice(0, 800))}</pre>`
    ]));
  } catch (error) { say(error.message); }
});

document.addEventListener("click", async (event) => {
  const b = event.target.closest("button");
  if (!b) return;
  const d = b.dataset;
  try {
    if (d.tab) { tab = d.tab; await render(true); }
    else if (d.run) { runId = Number(d.run); if (tab === "Document") tab = "Workflow"; await render(true); }
    else if (d.doc) { docId = Number(d.doc); tab = "Document"; await render(true); }
    else if (d.delDoc) {
      await api(`/api/documents/${d.delDoc}`, { method: "DELETE" });
      docId = null; tab = "Workflow";
      await refreshLists();
      $("#view").innerHTML = "<p>Document deleted.</p>";
      say("Document deleted");
    } else if (d.delRun) {
      await api(`/api/runs/${d.delRun}`, { method: "DELETE" });
      runId = null; data = null; last = ""; lastStatus = "";
      await refreshLists();
      $("#view").innerHTML = "<p>Run deleted. Upload documents or select/start a run.</p>";
      say("Run deleted");
    } else if ("resume" in d) {
      await api(`/api/runs/${runId}/resume`, { method: "POST" });
      if (data?.run) data.run.status = "running";
      lastStatus = "running";
      say("Resuming run from failed agent");
      setTimeout(async () => { await render(true); await refreshLists(); }, 400);
    } else if (d.choose) {
      const who = await askReviewer("Resolve conflict: confirm primary evidence", true);
      if (who) { await postJson(`/api/conflicts/${d.choose}/resolve`, { ...who, fact_id: Number(d.fact) }); await render(true); say("Decision recorded"); }
    } else if (d.review) {
      const who = await askReviewer(`${d.review === "approved" ? "Approve" : "Reject"} answer`, false);
      if (who) { await postJson(`/api/answers/${d.id}/review`, { ...who, action: d.review }); await render(true); say(`Answer ${d.review}`); }
    } else if (d.editAns) {
      const who = await askReviewer("Edit suggested answer", false, { value: d.val, unit: d.unit });
      if (who) { await postJson(`/api/answers/${d.editAns}/review`, { ...who, action: "edited" }); await render(true); say("Answer updated"); }
    } else if (d.lineage) {
      const info = await api(`/api/answers/${d.lineage}/lineage`);
      $("#lineage").innerHTML = renderLineage(info);
      $("#lineage").scrollIntoView({ behavior: "smooth" });
    }
  } catch (error) { say(error.message); }
});

$("#upload").addEventListener("submit", async (event) => {
  event.preventDefault();
  const btn = event.target.querySelector("button");
  btn.disabled = true;
  btn.textContent = "Extracting…";
  say("Extracting documents… large PDFs may take a moment.");
  try {
    const results = await api("/api/documents", { method: "POST", body: new FormData(event.target) });
    say(results.map((r) => {
      if (r.error) return `${r.name}: ${r.error}`;
      if (r.duplicate) return `Duplicate skipped — ${r.name} matches #${r.duplicate_of} (not counted as independent evidence)`;
      if (r.doc_role && r.doc_role !== "company_evidence") return `${r.name}: stored as ${r.doc_role.replace("_", " ")} (excluded from metrics)`;
      return `${r.name}: ${r.facts} facts`;
    }).join(" · "));
    event.target.reset();
    await refreshLists();
    if (runId && tab === "Workflow") await render(true);
  } catch (error) { say(error.message); }
  finally {
    btn.disabled = false;
    btn.textContent = "Upload and extract";
  }
});

$("#start").addEventListener("submit", async (event) => {
  event.preventDefault();
  const btn = event.target.querySelector("button");
  btn.disabled = true;
  btn.textContent = "Starting…";
  try {
    const form = event.target;
    const fd = new FormData(form);
    const fws = [...form.querySelectorAll("input[name=fw]:checked")].map((el) => el.value);
    fd.delete("fw");
    fd.set("frameworks", fws.join(","));
    fd.set("listed_in_india", form.querySelector("input[name=listed_in_india]").checked ? "true" : "false");
    const result = await api("/api/runs", { method: "POST", body: fd });
    runId = result.run_id;
    tab = "Workflow";
    say(`Run ${runId} started with ${result.questions} questions`);
    await refreshLists();
    await render(true);
  } catch (error) { say(error.message); }
  finally {
    btn.disabled = false;
    btn.textContent = "Start run";
  }
});

function showHealth(health) {
  const llmPart = health.llm ? `LLM: ${health.llm_model}` : "LLM: rules-only (no key)";
  const searchPart = health.search ? `Search: ${health.search_provider}` : "Search: URL-only (no key)";
  $("#health").textContent = `${llmPart} · ${searchPart}`;
}

const PRESETS = {
  openai: ["https://api.openai.com/v1", "gpt-4o-mini"],
  gemini: ["https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash"],
  groq: ["https://api.groq.com/openai/v1", "llama-3.3-70b-versatile"],
  openrouter: ["https://openrouter.ai/api/v1", "openai/gpt-4o-mini"],
  ollama: ["http://127.0.0.1:11434/v1", "llama3.2"],
};

$("#open-settings").addEventListener("click", async () => {
  try {
    const cur = await api("/api/settings");
    $("#cfg-base").value = cur.llm_base_url || "https://api.openai.com/v1";
    $("#cfg-model").value = cur.llm_model || "";
    $("#cfg-llm-key").value = "";
    $("#cfg-tavily").value = "";
    $("#cfg-brave").value = "";
    $("#cfg-llm-key").placeholder = cur.llm_configured ? "Configured (leave blank to keep)" : "Paste API key";
    $("#cfg-tavily").placeholder = cur.tavily_configured ? "Configured (leave blank to keep)" : "Optional Tavily key";
    $("#cfg-brave").placeholder = cur.brave_configured ? "Configured (leave blank to keep)" : "Optional Brave key";
    $("#settings-modal").showModal();
  } catch (error) { say(error.message); }
});

$("#cfg-preset").addEventListener("change", (e) => {
  const p = PRESETS[e.target.value];
  if (p) { $("#cfg-base").value = p[0]; $("#cfg-model").value = p[1]; }
});

$("#cfg-cancel").addEventListener("click", () => $("#settings-modal").close());

$("#settings-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const h = await postJson("/api/settings", {
      llm_base_url: $("#cfg-base").value,
      llm_model: $("#cfg-model").value,
      llm_api_key: $("#cfg-llm-key").value,
      tavily_api_key: $("#cfg-tavily").value,
      brave_api_key: $("#cfg-brave").value,
    });
    showHealth(h);
    $("#settings-modal").close();
    say("API configuration saved");
  } catch (error) { say(error.message); }
});

(async () => {
  const [health, agents] = await Promise.all([api("/api/health"), api("/api/agents")]);
  showHealth(health);
  $("#start select[name=inject_failure]").innerHTML += agents.map((a) => `<option>${esc(a.name)}</option>`).join("");
  await refreshLists();
  await render(true);
  setInterval(async () => {
    if (runId && tab !== "Evidence Search" && tab !== "Document" && data?.run.status !== "completed") {
      await render(false);
      await refreshLists();
    }
  }, 1500);
})();
