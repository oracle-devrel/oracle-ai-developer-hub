/* Three agents, one desk. One question goes to three agents that differ only in memory. Everything on the page
   is read from the server: the runs, the traces, the windows and the numbers come from the run tables. */
const $ = (selector, root = document) => root.querySelector(selector);
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]
  );
const api = async (path, body) => {
  const response = await fetch(
    path,
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok)
    throw Object.assign(
      new Error(
        typeof data.detail === "string" ? data.detail : `The server answered ${response.status}.`
      ),
      { status: response.status }
    );
  return data;
};
const toast = (title, text = "", tone = "") => {
  const node = Object.assign(document.createElement("div"), {
    className: `toast ${tone}`,
    innerHTML: `<strong>${esc(title)}</strong>${esc(text)}`,
  });
  $("#toasts").appendChild(node);
  setTimeout(() => node.remove(), 6500);
};
const money = (value) => `$${Number(value || 0).toFixed(value >= 1 ? 2 : 4)}`;
const count = (value) => Number(value || 0).toLocaleString();

const S = {
  state: null,
  cols: {},
  probe: null,
  tab: "numbers",
  console: [],
  job: null,
  numbers: null,
  flash: null,
  day: "",
  scope: null,
  wide: null,
  traces: {},
};
const TABS = [
  ["numbers", "Tokenomics"],
  ["refine", "Refine Cycle"],
  ["memory", "What was learned"],
  ["changelog", "Changelog"],
  ["exam", "Exam"],
];
const busy = () =>
  (S.job && S.job.state === "running") ||
  Object.values(S.cols).some((c) => ["assembling", "paused", "running"].includes(c.status));

/* ------------------------------------------------------------------ top bar: the desk's calendar */
function renderClock() {
  const s = S.state;
  if (!s) return;
  const stages = s.stages
    .map(
      (stage) =>
        `<button aria-pressed="${stage.n === s.session}" data-session="${stage.n}" ${stage.n < s.session || busy() ? "disabled" : ""}>${esc(stage.label)}<small>${esc(stage.date)}</small></button>`
    )
    .join("");
  $("#clock").innerHTML = `<div class="seg" role="group" aria-label="Session">${stages}</div>
    <button class="primary small step ${s.flags.day ? "done" : ""}" id="run-day" ${s.flags.day || busy() ? "disabled" : ""}>${s.flags.day ? "Day worked and retained" : "1 · Work the day and retain"}</button>
    <button class="primary small step" id="run-refine" ${!s.flags.day || busy() ? "disabled" : ""}>2 · Run the Refine Cycle${s.flags.refined ? " again" : ""}</button>
    <button class="secondary small" id="reset" ${busy() ? "disabled" : ""}>Reset the desk</button>`;
  $("#clock")
    .querySelectorAll("[data-session]")
    .forEach(
      (button) =>
        (button.onclick = () =>
          act(() => api("/api/arena/session", { session: Number(button.dataset.session) })))
    );
  $("#run-day").onclick = () => act(() => api("/api/arena/day", {}));
  $("#run-refine").onclick = () => {
    S.tab = "refine";
    renderTabs();
    act(() => api("/api/arena/refine", {}));
  };
  $("#reset").onclick = () => {
    if (confirm("Empty the desk and start again from the morning of session 1?")) {
      S.cols = {};
      renderColumns();
      act(() => api("/api/arena/reset", {}));
    }
  };
}
async function act(call) {
  try {
    S.console = [];
    S.job = await call();
    renderJob();
    renderClock();
  } catch (error) {
    toast("Not now", error.message, "warn");
  }
}

function renderJob() {
  const node = $("#job"),
    job = S.job;
  if (!job) {
    node.hidden = true;
    return;
  }
  node.hidden = false;
  node.className = `job ${job.state === "failed" ? "failed" : ""}`;
  const cost = job.tokens !== undefined ? ` · ${count(job.tokens)} tokens · ${job.seconds}s` : "";
  node.innerHTML = `<strong class="${job.state === "running" ? "loading" : ""}">${job.state === "running" ? "Running" : job.state === "done" ? "Done" : "Failed"}: ${esc(job.title)}</strong>
    <span class="nums"> ${esc(job.result || "")}${cost}</span>${S.console.length ? `<pre>${esc(S.console.slice(-60).join("\n"))}</pre>` : ""}`;
  const pre = $("pre", node);
  if (pre) pre.scrollTop = pre.scrollHeight;
}

/* ------------------------------------------------------------------ the question */
function renderAsk() {
  const s = S.state;
  if (!s) return;
  const kinds = [...new Set(s.questions.map((q) => q.kind))];
  $("#ask").innerHTML = `<div class="ask-row">
      <select id="handler" aria-label="Who is asking">${s.handlers.map((h) => `<option>${esc(h)}</option>`).join("")}</select>
      <input type="text" id="question" placeholder="Ask all three agents the same question" aria-label="The question" />
      <button class="primary" id="go">Ask all three</button>
      <button class="secondary small" id="recorded" title="Show the last recorded answers to this question">Show recorded</button>
    </div>
    <div class="ask-row">
      <label><input type="checkbox" id="pause" /> Pause before the model is called</label>
      <label><input type="checkbox" id="budget" /> Agent 1 with the same token budget as agent 3</label>
      <button class="secondary small" id="resume-all" hidden>Resume all</button>
    </div>
    <div class="chips">${kinds
      .map(
        (kind) =>
          `<span class="kind">${esc(kind)}</span>` +
          s.questions
            .filter((q) => q.kind === kind)
            .map(
              (q) =>
                `<button data-ask="${esc(q.ask)}" data-handler="${esc(q.handler)}" title="${esc(q.handler)}: ${esc(q.ask)}">${esc(q.task)}</button>`
            )
            .join("")
      )
      .join("")}</div>`;
  $("#ask")
    .querySelectorAll("[data-ask]")
    .forEach(
      (chip) =>
        (chip.onclick = () => {
          $("#question").value = chip.dataset.ask;
          $("#handler").value = chip.dataset.handler;
          askAll();
        })
    );
  $("#go").onclick = askAll;
  $("#question").onkeydown = (event) => {
    if (event.key === "Enter") askAll();
  };
  $("#recorded").onclick = showRecorded;
  $("#resume-all").onclick = () => api("/api/arena/resume", { probe: S.probe, agent: "all" });
}
async function askAll() {
  const ask = $("#question").value.trim();
  if (!ask) return;
  try {
    S.cols = Object.fromEntries(
      S.state.agents.map((a) => [a.id, { status: "assembling", calls: [] }])
    );
    renderColumns();
    const started = await api("/api/arena/ask", {
      handler: $("#handler").value,
      ask,
      pause: $("#pause").checked,
      same_budget: $("#budget").checked,
    });
    S.probe = started.probe;
    S.graded = started.graded;
  } catch (error) {
    S.cols = {};
    renderColumns();
    if (error.status === 409) return toast("Not now", error.message, "warn");
    toast(
      "The live run did not start",
      `${error.message} Showing the last recorded run if there is one.`,
      "warn"
    );
    showRecorded();
  }
}
async function showRecorded() {
  const ask = $("#question").value.trim();
  if (!ask) return toast("Type or pick a question first");
  try {
    const found = await api(`/api/arena/recorded?ask=${encodeURIComponent(ask)}`);
    S.cols = Object.fromEntries(
      found.runs.map((run) => [
        run.arm,
        { status: "recorded", calls: run.calls, run, window: run.window, items: run.items },
      ])
    );
    renderColumns();
  } catch (error) {
    toast("Nothing recorded", error.message, "warn");
  }
}

/* ------------------------------------------------------------------ three columns */
function renderColumns() {
  const s = S.state;
  if (!s) return;
  $("#columns").innerHTML = s.agents
    .map(
      (
        a
      ) => `<article class="agent" data-agent="${a.id}"><header><h2><i></i>Agent ${a.n} · ${esc(a.name)}</h2>
    <p class="has"><b>Has</b> ${esc(a.has)}.<br><b>Does not have</b> ${esc(a.lacks)}.</p></header><div class="body" id="col-${a.id}"></div></article>`
    )
    .join("");
  s.agents.forEach((a) => renderColumn(a.id));
  const resume = $("#resume-all");
  if (resume) resume.hidden = !Object.values(S.cols).some((c) => c.status === "paused");
}
const callLine = (call, n, notes) =>
  `<li class="${call.ok ? "" : "refused"}"><span class="n">${n}</span><span>${esc(call.tool)}(${esc(Object.values(call.arguments || {}).join(", "))})${call.ok ? "" : ` ✗ ${esc((call.result || {}).error || "refused")}`}</span>${notes.has(call.tool) ? `<span class="tag">tool note applied</span>` : ""}</li>`;
/* Why the grader said what it said. The lines come from the server, worked out from the run's own tool results. */
const whySentence = (checks) => {
  const missed = (checks || []).filter((c) => !c.ok);
  return missed.length
    ? `The run did not ${missed.map((c) => c.check + (c.seen ? ` (${c.seen})` : "")).join("; and it did not ")}.`
    : "";
};
const checksHtml = (checks) =>
  checks && checks.length
    ? `<ul class="checks">${checks.map((c) => `<li class="${c.ok ? "ok" : "no"}"><span aria-hidden="true">${c.ok ? "✓" : "✗"}</span><span>${c.ok ? "" : "<b>Not done:</b> "}${esc(c.check)}${c.seen ? ` <em>${esc(c.seen)}</em>` : ""}</span></li>`).join("")}</ul>`
    : "";
const callsHtml = (calls, notes = new Set()) =>
  calls
    .map(
      (call) =>
        `<div class="call ${call.ok ? "" : "refused"}"><div class="head">${call.seq || ""} ${esc(call.tool)} ${call.ok ? "" : "· refused"}${notes.has(call.tool) ? " · tool note applied" : ""}</div><pre>arguments ${esc(JSON.stringify(call.arguments))}\nresult    ${esc(JSON.stringify(call.result))}</pre></div>`
    )
    .join("") || `<p class="nums">No tool was called.</p>`;
function runDetail(run) {
  const graded = run.outcome != null;
  return `<div class="detail"><div><h4>${graded ? "What the grader required of the run" : "Not graded: this is not an exam question"}</h4>${checksHtml(run.checks) || (graded ? `<p class="nums">The requirements were not recorded for this run.</p>` : "")}
      <h4>The reply</h4><p class="reply">${esc(run.reply || "(no reply)")}</p></div>
    <div><h4>The trace, as recorded: ${run.calls.length} tool call${run.calls.length === 1 ? "" : "s"}</h4>${callsHtml(run.calls)}</div></div>`;
}
function renderColumn(id) {
  const col = S.cols[id],
    node = $(`#col-${id}`);
  if (!node) return;
  if (!col) {
    node.innerHTML = `<div class="empty">Ask a question above. The same request goes to all three.</div>`;
    return;
  }
  const items = col.items || [],
    run = col.run;
  const notes = new Set(
    items.filter((i) => i.kind === "tool note").map((i) => i.text.split(":")[0])
  );
  const skill = items.find((i) => i.kind === "skill"),
    cards = items.filter((i) => i.kind === "entity");
  const fresh = items.filter((i) => i.new && i.learned);
  let html = "";
  if (col.status === "recorded")
    html += `<div class="verdict"><span class="pill warn">recorded ${esc(run.recorded_at)}</span><span class="pill">not a live run</span></div>`;
  if (col.status === "assembling") html += `<p class="nums loading">Assembling the window</p>`;
  if (col.status === "paused")
    html += `<div class="paused"><span>Held: the window is assembled and the model has not been called.</span><button class="secondary small" data-resume="${id}">Resume</button></div>`;
  if (fresh.length)
    html += `<div class="changed"><strong>In the window now, and not the last time this was asked:</strong>${fresh.map((i) => `${esc(i.kind)}: ${esc(i.text.slice(0, 150))}${i.change_id ? ` <button data-change="${i.change_id}">which change</button>` : ""}`).join("<br>")}</div>`;
  const badges = [
    skill ? `<span class="pill strong">following skill: ${esc(skill.text)}</span>` : "",
    cards.length
      ? `<span class="pill good">${new Set(cards.map((c) => c.text.split(" · ")[0])).size} entity card(s)</span>`
      : "",
    col.window && col.window.find((x) => x.name.startsWith("Padding"))
      ? `<span class="pill">padded to agent 3's window</span>`
      : "",
  ].join("");
  if (badges) html += `<div class="verdict">${badges}</div>`;
  if (col.calls.length)
    html += `<ol class="steps">${col.calls.map((call, n) => callLine(call, n + 1, notes)).join("")}</ol>`;
  if (col.status === "running")
    html += `<p class="nums loading">${col.calls.length ? "Working" : "Model called"}</p>`;
  if (col.status === "failed")
    html += `<div class="verdict"><span class="pill bad">failed</span><span class="nums">${esc(col.error)}</span></div>`;
  if (run) {
    const verdict =
      run.outcome === "right"
        ? `<span class="pill good">pass</span>`
        : run.outcome === "wrong"
          ? `<span class="pill bad">fail</span>`
          : `<span class="pill">not graded</span>`;
    html += `<p class="reply">${esc(run.reply || "(no reply)")}</p><div class="verdict">${verdict}</div>
      ${run.checks && run.checks.length ? `<div class="why ${run.outcome === "right" ? "" : "failed"}"><strong>${run.outcome === "right" ? "The grader required the run to:" : "Why it failed. The grader required the run to:"}</strong>${checksHtml(run.checks)}</div>` : ""}
      <div class="nums"><span><b>${run.seconds}</b>s</span><span><b>${run.tool_calls}</b> tool calls${run.refused ? `, <b class="fail">${run.refused} refused</b>` : ""}</span><span><b>${count(run.prompt_tokens)}</b> in</span><span><b>${count(run.completion_tokens)}</b> out</span><span title="${esc(S.state.price.label)}"><b>${money(run.cost)}</b></span></div>
      <details><summary>Trace: ${run.tool_calls} tool call(s)</summary><div>${callsHtml(col.calls, notes)}</div></details>`;
  }
  if (col.window) html += windowHtml(col, col.status === "paused");
  node.innerHTML = html;
  node
    .querySelectorAll("[data-resume]")
    .forEach(
      (b) =>
        (b.onclick = () => api("/api/arena/resume", { probe: S.probe, agent: b.dataset.resume }))
    );
  node
    .querySelectorAll("[data-change]")
    .forEach((b) => (b.onclick = () => openChange(b.dataset.change)));
}
function windowHtml(col, open) {
  const total = col.window.reduce((sum, section) => sum + section.tokens, 0);
  const learnedNames = ["Skill", "Entity cards"];
  const sections = col.window
    .map(
      (section) =>
        `<div class="sec ${learnedNames.includes(section.name) ? "learned" : ""}"><h4>${esc(section.name)}<span>≈ ${count(section.tokens)} tokens</span></h4><pre>${esc(section.text)}</pre></div>`
    )
    .join("");
  const origins = (col.items || [])
    .map(
      (
        item
      ) => `<div class="item ${item.learned ? "learned" : ""}"><b>${esc(item.kind)}</b> ${esc(item.text.slice(0, 220))}
      ${item.source ? `<q>${esc(item.source)}</q>` : ""}${item.why ? `<q>${esc(item.why)}${item.approved_by ? ` · approved by ${esc(item.approved_by)}` : ""}${item.on ? ` · ${esc(item.on)}` : ""}</q>` : ""}
      ${(item.evidence || [])
        .slice(0, 4)
        .map((line) => `<q>${esc(typeof line === "string" ? line : JSON.stringify(line))}</q>`)
        .join("")}
      ${
        item.source_runs
          ? `<q>learned from ${item.source_runs.length} run(s): ${esc(
              item.source_runs
                .slice(0, 3)
                .map((r) => r.request)
                .join(" · ")
            )}</q>`
          : ""
      }
      ${item.change_id ? `<button data-change="${item.change_id}">open in the changelog</button>` : ""}</div>`
    )
    .join("");
  return `<details ${open ? "open" : ""}><summary>Context window: ≈ ${count(total)} tokens, ${col.window.length} sections</summary><div>${sections}
    ${origins ? `<div class="sec"><h4>Where each line of memory came from</h4></div>${origins}` : ""}
    <p class="nums">Section sizes are estimates (characters over four). The provider's count of tokens in also includes the tools' JSON schemas and every later model call of the run.</p></div></details>`;
}
function onArena(event) {
  if (event.kind === "finished") {
    refreshAll();
    return;
  }
  if (event.probe !== S.probe && S.probe) return;
  S.probe = event.probe;
  const col = (S.cols[event.agent] = S.cols[event.agent] || { status: "assembling", calls: [] });
  if (event.kind === "window")
    Object.assign(col, {
      window: event.window,
      items: event.items,
      status: event.paused ? "paused" : "running",
    });
  if (event.kind === "resumed") col.status = "running";
  if (event.kind === "call") col.calls.push(event.call);
  if (event.kind === "done")
    Object.assign(col, {
      status: "done",
      run: event.run,
      calls: event.run.calls,
      window: event.run.window,
      items: col.items || event.run.items,
    });
  if (event.kind === "failed") Object.assign(col, { status: "failed", error: event.error });
  renderColumn(event.agent);
  const resume = $("#resume-all");
  if (resume) resume.hidden = !Object.values(S.cols).some((c) => c.status === "paused");
}

/* ------------------------------------------------------------------ the views below */
function renderTabs() {
  $("#tabs").innerHTML = TABS.map(
    ([id, label]) =>
      `<button class="${S.tab === id ? "active" : ""}" data-tab="${id}">${label}${id === "refine" && S.state && S.state.queue.length ? ` (${S.state.queue.length})` : ""}</button>`
  ).join("");
  $("#tabs")
    .querySelectorAll("button")
    .forEach(
      (b) =>
        (b.onclick = () => {
          S.tab = b.dataset.tab;
          renderTabs();
        })
    );
  ({
    numbers: viewNumbers,
    refine: viewRefine,
    memory: viewMemory,
    changelog: viewChangelog,
    exam: viewExam,
  })
    [S.tab]()
    .catch((error) => {
      $("#view").innerHTML = `<div class="empty">${esc(error.message)}</div>`;
    });
}
const AGENT_COLOUR = {
  none: "var(--a-none)",
  memory: "var(--a-memory)",
  learned: "var(--a-learned)",
};
/* A component of a view that folds to one line and remembers whether it was left open. */
const FOLDS = (() => {
  try {
    return JSON.parse(localStorage.getItem("adv-folds") || "{}");
  } catch (error) {
    return {};
  }
})();
function fold(id, title, closed, body, { open = true, cls = "", extra = "" } = {}) {
  return `<details class="fold ${cls}" data-fold="${id}" ${(id in FOLDS ? FOLDS[id] : open) ? "open" : ""}><summary><span class="fold-title">${esc(title)}</span><span class="sum">${closed}</span>${extra}</summary><div>${body}</div></details>`;
}
function wireFolds(root) {
  root.querySelectorAll("[data-fold]").forEach((node) =>
    node.addEventListener("toggle", () => {
      FOLDS[node.dataset.fold] = node.open;
      try {
        localStorage.setItem("adv-folds", JSON.stringify(FOLDS));
      } catch (error) {
        /* private window */
      }
    })
  );
  root.querySelectorAll("[data-wide]").forEach(
    (button) =>
      (button.onclick = (event) => {
        event.preventDefault(); // the button sits in the summary: do not fold
        S.wide = S.wide === button.dataset.wide ? null : button.dataset.wide;
        root.querySelectorAll("[data-wide]").forEach((other) => {
          const on = other.dataset.wide === S.wide,
            card = other.closest(".fold");
          card.classList.toggle("wide", on);
          other.textContent = on ? "Shrink" : "Enlarge";
          other.setAttribute("aria-pressed", on);
          if (on) card.open = true;
        });
      })
  );
}
function bars(id, title, note, rows, format) {
  const W = 320,
    H = 178,
    left = 10,
    base = 142,
    top = 24,
    max = Math.max(...rows.map((r) => r.value), 1e-9),
    slot = (W - 2 * left) / rows.length,
    width = Math.min(46, slot * 0.5);
  const marks = rows
    .map((row, i) => {
      const h = Math.max((row.value / max) * (base - top), row.value ? 2 : 0),
        x = left + slot * i + (slot - width) / 2,
        y = base - h,
        r = Math.min(4, h);
      const path = h
        ? `M${x},${base} V${y + r} Q${x},${y} ${x + r},${y} H${x + width - r} Q${x + width},${y} ${x + width},${y + r} V${base} Z`
        : "";
      return `<g><title>${esc(row.label)}: ${esc(format(row))}</title><path d="${path}" fill="${row.colour}" ${row.outline ? `fill-opacity=".35" stroke="${row.colour}" stroke-dasharray="4 3"` : ""}></path>
      <text class="value" x="${x + width / 2}" y="${y - 6}" text-anchor="middle">${esc(format(row))}</text><text x="${x + width / 2}" y="${base + 16}" text-anchor="middle">${esc(row.short)}</text></g>`;
    })
    .join("");
  const closed = rows
    .map(
      (row) =>
        `<span title="${esc(row.label)}"><i class="swatch" style="background:${row.colour}${row.outline ? ";opacity:.45" : ""}"></i>${esc(format(row))}</span>`
    )
    .join("");
  const wide = S.wide === id;
  return fold(
    `chart-${id}`,
    title,
    closed,
    `<p class="note">${esc(note)}</p><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title)}: ${esc(rows.map((row) => `${row.label} ${format(row)}`).join(", "))}"><line class="axis" x1="${left}" x2="${W - left}" y1="${base}" y2="${base}"></line>${marks}</svg>`,
    {
      cls: `chart${wide ? " wide" : ""}`,
      extra: `<button class="grow" data-wide="${id}" aria-pressed="${wide}">${wide ? "Shrink" : "Enlarge"}</button>`,
    }
  );
}
const median = (list) => {
  if (!list.length) return 0;
  const s = [...list].sort((a, b) => a - b),
    m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
};
function tally(rows) {
  const t = {
    questions: rows.length,
    graded: 0,
    passed: 0,
    seconds: 0,
    tool_calls: 0,
    refused: 0,
    prompt_tokens: 0,
    completion_tokens: 0,
    cost: 0,
    failed: 0,
  };
  for (const r of rows) {
    t.graded += r.graded ? 1 : 0;
    t.passed += r.passed ? 1 : 0;
    t.failed += r.graded && !r.passed ? r.cost : 0;
    for (const key of [
      "seconds",
      "tool_calls",
      "refused",
      "prompt_tokens",
      "completion_tokens",
      "cost",
    ])
      t[key] += r[key] || 0;
  }
  t.median = median(rows.map((r) => r.seconds || 0));
  t.each = rows.length ? Math.round((t.prompt_tokens + t.completion_tokens) / rows.length) : 0;
  return t;
}
/* What the numbers are counted over. Questions asked before the desk had learned anything are the same agent
   three times, so the first view leaves them out; the other views are one click away. */
function scopesOf(data, exam) {
  const asked = data.runs.map((r) => ({
    ...r,
    group: r.probe_id,
    title: r.request,
    sub: `${r.handler} · session ${r.session_no} · ${r.at}`,
    graded: r.outcome != null,
    passed: r.outcome === "right",
  }));
  const sat = exam.rows.map((r) => ({
    ...r,
    group: `${r.label}:${r.sitting}:${r.seq}`,
    title: r.task_id,
    sub: `${r.kind} · sitting ${r.sitting}`,
    graded: true,
    passed: !!r.passed,
  }));
  const since = asked.filter((r) => r.stage === "refined"),
    scopes = [];
  if (since.length)
    scopes.push({
      id: "refined",
      label: "Asked since the Refine Cycle",
      rows: since,
      newest: true,
      about: "Questions asked after this desk's first Refine Cycle: the three agents now differ.",
    });
  if (asked.length)
    scopes.push({
      id: "all",
      label: "Every question asked",
      rows: asked,
      newest: true,
      about:
        "Every question asked at this desk. That includes questions asked before there was anything to remember, when the three agents are one agent, and the first calls after a start, which are slow.",
    });
  [...new Set(sat.map((r) => r.label))]
    .reverse()
    .forEach((label) =>
      scopes.push({
        id: `exam:${label}`,
        label: `Exam · ${label}`,
        rows: sat.filter((r) => r.label === label),
        about:
          "The twelve exam tasks, sat by all three agents against the desk as it was. Every sitting counts.",
      })
    );
  return scopes;
}
async function viewNumbers() {
  const [data, exam] = await Promise.all([api("/api/arena/numbers"), api("/api/arena/exam")]),
    agents = S.state.agents,
    scopes = scopesOf(data, exam);
  S.numbers = data;
  if (!scopes.length) {
    $("#view").innerHTML =
      `<div class="empty">No question has been asked at this desk yet. Every number here is read from cl_runs and cl_tool_calls after a run.</div>`;
    return;
  }
  const scope = scopes.find((s) => s.id === S.scope) || scopes[0],
    t = Object.fromEntries(
      agents.map((a) => [a.id, tally(scope.rows.filter((r) => r.arm === a.id))])
    );
  const refine = data.learning.filter((row) => row.what === "refine"),
    sum = (key) => refine.reduce((s, row) => s + (row[key] || 0), 0),
    refineCost = sum("cost");
  const row = (a) => ({
    label: `Agent ${a.n} · ${a.name}`,
    short: `Agent ${a.n}`,
    colour: AGENT_COLOUR[a.id],
  });
  const each = (x, extra = 0) => (x.passed ? (x.cost + extra) / x.passed : 0),
    eachText = (x, extra = 0) => (x.passed ? money(each(x, extra)) : "none passed");
  const charts =
    bars(
      "accuracy",
      "Accuracy",
      "Graded questions passed",
      agents.map((a) => ({
        ...row(a),
        value: t[a.id].graded ? t[a.id].passed / t[a.id].graded : 0,
        text: `${t[a.id].passed} of ${t[a.id].graded}`,
      })),
      (r) => r.text
    ) +
    bars(
      "refused",
      "Refused tool calls",
      "Calls a tool turned down, of the calls made",
      agents.map((a) => ({
        ...row(a),
        value: t[a.id].refused,
        text: `${t[a.id].refused} of ${t[a.id].tool_calls}`,
      })),
      (r) => r.text
    ) +
    bars(
      "latency",
      "Latency",
      "Median seconds per question",
      agents.map((a) => ({ ...row(a), value: t[a.id].median })),
      (r) => `${r.value.toFixed(1)}s`
    ) +
    bars(
      "cost",
      "Cost per passed task",
      `Dollars spent for each answer that passed. ${data.price.label}`,
      [
        ...agents.map((a) => ({
          ...row(a),
          value: each(t[a.id]),
          text: t[a.id].passed ? eachText(t[a.id]) : "none",
        })),
        {
          label: "Agent 3, with every Refine Cycle run at this desk added to its bill",
          short: "3 + Refine",
          colour: AGENT_COLOUR.learned,
          outline: true,
          value: each(t.learned, refineCost),
          text: eachText(t.learned, refineCost),
        },
      ],
      (r) => r.text
    );
  const totals = agents
    .map((a) => {
      const x = t[a.id];
      return `<tr><td><i class="swatch" style="background:${AGENT_COLOUR[a.id]}"></i><strong>Agent ${a.n} · ${esc(a.name)}</strong></td><td class="num">${x.questions}</td><td class="num">${x.passed} of ${x.graded}</td><td class="num">${x.median.toFixed(1)}</td><td class="num nowrap">${x.tool_calls} (${x.refused} refused)</td><td class="num">${count(x.each)}</td><td class="num">${count(x.prompt_tokens)}</td><td class="num">${count(x.completion_tokens)}</td><td class="num">${money(x.cost)}</td><td class="num">${money(x.failed)}</td><td class="num">${eachText(x)}</td></tr>`;
    })
    .join("");
  const learning = `<tr><td><i class="swatch" style="background:${AGENT_COLOUR.learned};opacity:.45"></i>Agent 3 · the Refine Cycle itself (${refine.length} run${refine.length === 1 ? "" : "s"} at this desk, ${sum("seconds").toFixed(1)}s)</td><td class="num"></td><td class="num"></td><td class="num"></td><td class="num"></td><td class="num"></td><td class="num">${count(sum("prompt_tokens"))}</td><td class="num">${count(sum("completion_tokens"))}</td><td class="num">${money(refineCost)}</td><td class="num"></td><td class="num">${t.learned.passed ? `${eachText(t.learned, refineCost)} with learning` : ""}</td></tr>`;
  const groups = [...new Set(scope.rows.map((r) => r.group))];
  if (scope.newest) groups.reverse();
  const who = (r) => {
    const a = agents.find((x) => x.id === r.arm);
    return a
      ? `<i class="swatch" style="background:${AGENT_COLOUR[a.id]}"></i>Agent ${a.n}${r.padded ? ` (padded ${count(r.padded)})` : ""}`
      : `<i class="swatch" style="background:${AGENT_COLOUR.none};opacity:.5"></i>Agent 1, padded`;
  };
  const perQuestion = groups
    .map((group) => {
      const rows = scope.rows.filter((r) => r.group === group);
      return (
        `<tr class="q"><td colspan="8"><strong>${esc(rows[0].title)}</strong><span>${esc(rows[0].sub)}</span></td></tr>` +
        rows
          .map((r) => {
            const why =
              r.graded && !r.passed
                ? r.checks && r.checks.length
                  ? whySentence(r.checks)
                  : r.why
                    ? `The run ${r.why}.`
                    : ""
                : "";
            return `<tr><td>${who(r)}</td><td class="${r.passed ? "pass" : r.graded ? "fail" : ""}">${r.passed ? "pass" : r.graded ? "fail" : "not graded"}</td><td class="num">${r.seconds}</td><td class="num">${r.tool_calls}${r.refused ? ` <span class="fail">(${r.refused} refused)</span>` : ""}</td><td class="num">${count(r.prompt_tokens)}</td><td class="num">${count(r.completion_tokens)}</td><td class="num">${money(r.cost)}</td><td class="num">${r.run_id ? `<button class="grow" data-trace="${r.run_id}" aria-expanded="false">Show the trace</button>` : ""}</td></tr>
        <tr class="why-row" data-why="${r.run_id || ""}" ${why ? "" : "hidden"}><td colspan="8">${why ? `<p class="why-line"><strong>Why it failed.</strong> ${esc(why)}</p>` : ""}<div data-trace-body="${r.run_id || ""}"></div></td></tr>`;
          })
          .join("")
      );
    })
    .join("");
  const line = (name, say) =>
    `<tr><td>${name}</td>${agents.map((a) => `<td class="num">${esc(say(t[a.id]))}</td>`).join("")}</tr>`;
  const short = `<table class="list short"><thead><tr><th></th>${agents.map((a) => `<th class="num"><i class="swatch" style="background:${AGENT_COLOUR[a.id]}"></i>Agent ${a.n}</th>`).join("")}</tr></thead><tbody>
      ${line("Passed", (x) => `${x.passed} of ${x.graded}`)}${line("Refused tool calls", (x) => `${x.refused} of ${x.tool_calls}`)}
      ${line("Tokens a question", (x) => count(x.each))}${line("Spent on answers that failed", (x) => `${money(x.failed)} of ${money(x.cost)}`)}${line("Cost per passed task", (x) => eachText(x))}</tbody></table>
    <p class="note" style="margin:10px 0 0">Memory is paid for in tokens on every call. Read each agent's cost beside what it bought: the answers that passed.</p>`;
  const other = data.learning
    .filter((row) => row.what !== "refine")
    .map(
      (row) =>
        `session ${row.session_no} ${row.what}: ${count((row.prompt_tokens || 0) + (row.completion_tokens || 0))} tokens`
    )
    .join(" · ");
  const passes = `<span>${esc(agents.map((a) => `${t[a.id].passed} of ${t[a.id].graded}`).join(" · "))} passed</span>`;
  $("#view").innerHTML =
    `<div class="block"><div class="scopes" role="group" aria-label="What the numbers are counted over">${scopes.map((s) => `<button class="${s.id === scope.id ? "active" : ""}" data-scope="${esc(s.id)}">${esc(s.label)}</button>`).join("")}</div>
      <p class="note" style="margin:10px 0 0">${esc(scope.about)} ${groups.length} question${groups.length === 1 ? "" : "s"} in this view.</p></div>
    <div class="grid4">${charts}</div>
    ${fold("short", "In short", passes, short)}
    ${fold(
      "totals",
      "Totals for this view",
      `<span>${esc(data.price.label)}</span>`,
      `<p class="note">Read from the run tables. ${esc(data.price.label)}: $${data.price.input.toFixed(2)} per million input tokens and $${data.price.output.toFixed(2)} per million output tokens (PRICE_PER_M_INPUT, PRICE_PER_M_OUTPUT and PRICE_LABEL in .env).</p>
      <table class="list"><thead><tr><th>Agent</th><th class="num">Questions</th><th class="num">Passed</th><th class="num">Median seconds</th><th class="num">Tool calls</th><th class="num">Tokens a question</th><th class="num">Tokens in</th><th class="num">Tokens out</th><th class="num">Cost</th><th class="num">On failed answers</th><th class="num">Cost per passed task</th></tr></thead><tbody>${totals}${learning}</tbody></table>
      <p class="note" style="margin-top:10px">Also metered at this desk: ${esc(other || "nothing yet")}. Extraction during retain runs inside Oracle Agent Memory and is not metered here.</p>`
    )}
    ${fold(
      "perq",
      "Per question",
      `<span>${groups.length} question${groups.length === 1 ? "" : "s"}, each agent's run</span>`,
      `<p class="note">Under each failed run: what the grader required and the run did not do. The trace is the run's own tool calls, read back from cl_tool_calls${scope.id.startsWith("exam:") ? ". Exam sittings keep the reason and not the trace: ask the question above to see one" : ""}.</p>
      <table class="list perq"><thead><tr><th>Agent</th><th>Grader</th><th class="num">Seconds</th><th class="num">Tool calls</th><th class="num">Tokens in</th><th class="num">Tokens out</th><th class="num">Cost</th><th></th></tr></thead><tbody>${perQuestion}</tbody></table>`
    )}`;
  $("#view")
    .querySelectorAll("[data-scope]")
    .forEach(
      (b) =>
        (b.onclick = () => {
          S.scope = b.dataset.scope;
          renderTabs();
        })
    );
  wireFolds($("#view"));
  $("#view")
    .querySelectorAll("[data-trace]")
    .forEach(
      (button) =>
        (button.onclick = async () => {
          const id = button.dataset.trace,
            row = $(`[data-why="${id}"]`),
            body = $(`[data-trace-body="${id}"]`),
            open = !body.innerHTML;
          try {
            body.innerHTML = open
              ? runDetail(S.traces[id] || (S.traces[id] = await api(`/api/arena/run/${id}`)))
              : "";
          } catch (error) {
            return toast("The run could not be read", error.message, "warn");
          }
          row.hidden = !open && !$(".why-line", row);
          button.textContent = open ? "Hide the trace" : "Show the trace";
          button.setAttribute("aria-expanded", open);
        })
    );
}
const approverSelect = (id) =>
  `<select data-by="${id}" aria-label="Who decides">${S.state.approvers.map((name) => `<option>${esc(name)}</option>`).join("")}</select>`;
const evidence = (list) =>
  (list || [])
    .map((line) => `<q>${esc(typeof line === "string" ? line : JSON.stringify(line))}</q>`)
    .join("");
async function viewRefine() {
  const s = (S.state = await api("/api/arena/state"));
  const queue = s.queue
    .map(
      (
        item
      ) => `<div class="proposal"><div><span class="pill warn">${esc(item.op)}</span> <strong>${esc(item.record)}</strong></div><div class="nums">${esc(item.why)}</div>${evidence(item.evidence)}
    <div class="actions">${approverSelect(item.change_id)}<button class="primary small" data-approve="${item.change_id}">Approve</button><button class="secondary small" data-reject="${item.change_id}">Reject</button>${item.op === "persona rule" ? `<span class="nums">A house rule needs a Desk Lead: ${esc(s.desk_leads.join(" or "))}.</span>` : ""}</div></div>`
    )
    .join("");
  $("#view").innerHTML =
    `<div class="block"><h3>The Refine Cycle</h3><p class="note">One ordered pass between sessions: monitor, entities, toolbox, promotion, persona, decay. What only removes or settles applies at once. What would instruct the agent waits here for a named person.</p>
      <button class="primary" id="refine-go" ${!s.flags.day || busy() ? "disabled" : ""}>Run the Refine Cycle</button>
      ${S.console.length && S.job && S.job.title === "The Refine Cycle" ? `<pre class="json" style="margin-top:10px;max-height:340px">${esc(S.console.join("\n"))}</pre>` : ""}</div>
    <div class="block"><h3>Review queue (${s.queue.length})</h3><div class="queue">${queue || `<div class="empty">Nothing is waiting for a person.</div>`}</div></div>`;
  $("#refine-go").onclick = () => act(() => api("/api/arena/refine", {}));
  const decide = (kind) => (button) =>
    (button.onclick = async () => {
      const id = button.dataset[kind],
        by = $(`[data-by="${id}"]`).value;
      try {
        const done = await api(
          kind === "approve" ? `/api/queue/${id}/approve` : `/api/arena/queue/${id}/reject`,
          { by }
        );
        toast(kind === "approve" ? "Approved" : "Rejected", done.done);
        renderTabs();
      } catch (error) {
        toast("Refused", error.message, "bad");
      }
    });
  $("#view").querySelectorAll("[data-approve]").forEach(decide("approve"));
  $("#view").querySelectorAll("[data-reject]").forEach(decide("reject"));
}
async function viewMemory() {
  const data = await api(`/api/arena/entities${S.day ? `?day=${S.day}` : ""}`);
  const cards = data.cards
    .filter((card) => card.attributes.length || card.history.length)
    .map(
      (
        card
      ) => `<div class="card"><h4>${esc(card.entity)} <small>${esc(card.type)}${card.aliases.length ? ` · also called ${esc(card.aliases.join(", "))}` : ""}</small></h4><table>
      ${card.attributes.map((row) => `<tr><td>${esc(row.attribute)}</td><td>${esc(row.value || row.memory)}</td><td>${esc(row.source)}, level ${row.level}, since ${esc(row.valid_from)}</td></tr>`).join("")}
      ${card.history.map((row) => `<tr class="earlier"><td>${esc(row.attribute)}</td><td>${esc(row.value || row.memory)}</td><td>${esc(row.valid_from)} to ${esc(row.valid_to)}, ${esc(row.status)}</td></tr>`).join("")}</table></div>`
    )
    .join("");
  const skills = data.skills
    .map(
      (skill) =>
        `<tr><td><strong>${esc(skill.name)}</strong></td><td><span class="pill ${skill.status === "active" ? "good" : skill.status === "demoted" ? "bad" : "warn"}">${esc(skill.status)}</span></td><td>${esc(skill.reason || "")}</td></tr>`
    )
    .join("");
  const rules = data.persona.length ? data.persona[data.persona.length - 1] : null;
  $("#view").innerHTML =
    `<div class="block"><h3>Entities</h3><p class="note">One card per entity: what is true of it on the day, and struck through, the values that were closed. Nothing is deleted, so any date can be asked for.</p>
      <div class="ask-row" style="margin-bottom:10px"><label>As of <input type="date" id="asof" value="${esc(S.day || data.day)}" /></label><button class="secondary small" id="today">Today at the desk</button></div>
      <div class="cards">${cards || `<div class="empty">No entity yet. Work the day and retain it.</div>`}</div></div>
    <div class="grid3"><div class="block"><h3>Skills</h3><table class="list"><tbody>${skills || `<tr><td>None promoted yet.</td></tr>`}</tbody></table></div>
      <div class="block"><h3>Persona, version ${rules ? rules.version : 1}</h3>${rules && rules.rules.length ? rules.rules.map((rule) => `<p class="note">Standing rule: ${esc(rule)}</p>`).join("") : `<p class="note">No learned rule yet.</p>`}</div>
      <div class="block"><h3>Toolbox notes</h3>${data.notes.map((note) => `<p class="note"><span class="pill ${note.status === "active" ? "good" : ""}">${esc(note.status)}</span> ${esc(note.tool)}: ${esc(note.note)}</p>`).join("") || `<p class="note">No note yet.</p>`}</div></div>`;
  $("#asof").onchange = (event) => {
    S.day = event.target.value;
    renderTabs();
  };
  $("#today").onclick = () => {
    S.day = "";
    renderTabs();
  };
}
async function viewChangelog() {
  const data = await api("/api/changelog");
  const rows = [...data.changes]
    .reverse()
    .map(
      (
        c
      ) => `<tr id="chg-${c.change_id}" class="${S.flash === c.change_id ? "flash" : ""}"><td>${esc(c.desk_date)}<br>session ${c.session_no}</td><td><span class="pill">${esc(c.job)}</span> ${esc(c.op)}</td><td><strong>${esc(c.record)}</strong><br>${esc(c.why)}${evidence(c.evidence)}</td>
    <td><span class="pill ${c.status === "applied" ? "good" : c.status === "proposed" ? "warn" : ""}">${esc(c.status)}</span><br>${esc(c.approved_by || "")}</td>
    <td>${c.status === "applied" && c.job !== "handbook" ? `<button class="secondary small" data-undo="${c.change_id}">Undo</button>` : ""}</td></tr>`
    )
    .join("");
  $("#view").innerHTML =
    `<div class="block"><h3>The memory changelog</h3><p class="note">Every change to memory at this desk, newest first, read from cl_changelog: what changed, why, on what evidence, and who said yes.</p>
    <div class="ask-row" style="margin-bottom:8px"><label>Undo as ${approverSelect("undo")}</label></div>
    <table class="list"><thead><tr><th>When</th><th>Change</th><th>What, why and the evidence</th><th>Status</th><th></th></tr></thead><tbody>${rows || `<tr><td colspan="5">Nothing has changed yet.</td></tr>`}</tbody></table></div>`;
  $("#view")
    .querySelectorAll("[data-undo]")
    .forEach(
      (b) =>
        (b.onclick = async () => {
          try {
            const done = await api(`/api/changes/${b.dataset.undo}/undo`, {
              by: $(`[data-by="undo"]`).value,
            });
            toast("Undone", done.done);
            renderTabs();
          } catch (error) {
            toast("Not undone", error.message, "warn");
          }
        })
    );
  if (S.flash) {
    const row = $(`#chg-${S.flash}`);
    if (row) row.scrollIntoView({ block: "center", behavior: "smooth" });
    S.flash = null;
  }
}
function openChange(id) {
  S.tab = "changelog";
  S.flash = id;
  renderTabs();
}
async function viewExam() {
  const data = await api("/api/arena/exam"),
    labels = [...new Set(data.rows.map((r) => r.label))];
  const arms = [S.state.agents[0], data.control, ...S.state.agents.slice(1)],
    colour = (a) => AGENT_COLOUR[a.id] || AGENT_COLOUR.none;
  const name = (a) => (a.id === "padded" ? "Agent 1, padded" : `Agent ${a.n}`),
    mean = (list) => list.reduce((x, y) => x + y, 0) / list.length;
  const tables = labels
    .reverse()
    .map((label, index) => {
      const rows = data.rows.filter((r) => r.label === label),
        tasks = [...new Set(rows.map((r) => r.task_id))],
        shown = arms.filter((a) => rows.some((r) => r.arm === a.id));
      const n = Math.max(...rows.map((r) => r.sitting)),
        of = (a, task) => rows.filter((r) => r.arm === a.id && (!task || r.task_id === task)),
        sum = (a, key) => of(a).reduce((x, r) => x + (r[key] || 0), 0);
      const cell = (task, a) => {
        const got = of(a, task),
          k = got.filter((r) => r.passed).length;
        return `<td class="${k === got.length ? "pass" : k ? "mixed" : "fail"}">${n === 1 ? (k ? "pass" : "fail") : `${k} of ${got.length}`}</td>`;
      };
      const scores = (a) =>
          Array.from(
            { length: n },
            (_, i) => of(a).filter((r) => r.sitting === i + 1 && r.passed).length
          ),
        passed = (a) => of(a).filter((r) => r.passed).length;
      const whys = shown
        .flatMap((a) =>
          tasks.map((task) => {
            const failed = of(a, task).filter((r) => !r.passed),
              reasons = [...new Set(failed.map((r) => r.why).filter(Boolean))];
            return failed.length
              ? `<li><strong>${name(a)} · ${esc(task)}</strong>${n === 1 ? "" : ` failed ${failed.length} of ${of(a, task).length} sittings`}. ${reasons.length ? `The run ${esc(reasons.join(". In another sitting it "))}.` : ""}</li>`
              : "";
          })
        )
        .filter(Boolean);
      const line = (title, say) =>
        `<tr><td>${title}</td>${shown.map((a) => `<td>${say(a)}</td>`).join("")}</tr>`;
      return `<div class="block"><h3>${esc(label)}: ${n} sitting${n === 1 ? "" : "s"}</h3><table class="list examgrid"><thead><tr><th>Task</th>${shown.map((a) => `<th><i class="swatch" style="background:${colour(a)}${a.id === "padded" ? ";opacity:.5" : ""}"></i>${name(a)}</th>`).join("")}</tr></thead>
      <tbody>${tasks.map((task) => `<tr><td>${esc(task)}</td>${shown.map((a) => cell(task, a)).join("")}</tr>`).join("")}
      ${line(`<strong>Passed of ${tasks.length}${n === 1 ? "" : ": mean, lowest to highest"}</strong>`, (a) => `<strong>${n === 1 ? scores(a)[0] : `${mean(scores(a)).toFixed(1)} (${Math.min(...scores(a))} to ${Math.max(...scores(a))})`}</strong>`)}
      ${line("Refused tool calls", (a) => `${sum(a, "refused")} of ${sum(a, "tool_calls")}`)}${line("Tokens a task", (a) => count(Math.round((sum(a, "prompt_tokens") + sum(a, "completion_tokens")) / of(a).length)))}
      ${line("Cost per passed task", (a) => (passed(a) ? money(sum(a, "cost") / passed(a)) : "none passed"))}</tbody></table>
      ${whys.length ? fold(`examwhy-${index}`, "Why each failure", `<span>${whys.length} task${whys.length === 1 ? "" : "s"} failed at least once</span>`, `<ul class="whys">${whys.join("")}</ul>`, { open: false }) : ""}</div>`;
    })
    .join("");
  $("#view").innerHTML =
    `<div class="block"><h3>The frozen exam: three agents and a control</h3><p class="note">The notebook's twelve tasks, sat against the desk as it is now. The control is agent 1 with its prompt padded to the length of agent 3's, so a gain cannot be put down to a longer prompt. One sitting says little, because the model does not answer the same way twice: five sittings give a mean and a range, and take about seven minutes. An exam measures and retains nothing.</p>
      <div class="ask-row"><button class="primary" data-sit="1" ${busy() ? "disabled" : ""}>Sit the exam once</button><button class="secondary" data-sit="5" ${busy() ? "disabled" : ""}>Sit it five times</button></div>
      ${data.notebook.length ? `<p class="note" style="margin-top:10px">The notebook's saved run, for comparison (its agent is agent 3): ${data.notebook.map((r) => `${esc(r.label)} <strong>${r.passed}</strong>`).join(" · ")}</p>` : ""}</div>${tables}`;
  $("#view")
    .querySelectorAll("[data-sit]")
    .forEach(
      (button) =>
        (button.onclick = () =>
          act(() => api("/api/arena/exam", { repeats: Number(button.dataset.sit) })))
    );
  wireFolds($("#view"));
}

/* ------------------------------------------------------------------ start, events, refresh */
async function refreshAll() {
  try {
    S.state = await api("/api/arena/state");
    S.job = S.job && S.job.state === "running" ? S.job : S.state.job || S.job;
    renderClock();
    renderJob();
    renderTabs();
  } catch (error) {
    /* shown by the status chip */
  }
}
async function status() {
  try {
    const s = await api("/api/status"),
      chip = $("#status");
    chip.className = `status-chip ${s.ready ? "ready" : s.error ? "failed" : ""}`;
    $("span", chip).textContent = s.ready
      ? `${s.model} · Oracle ${String(s.database.version || "")
          .split(".")
          .slice(0, 2)
          .join(".")} · live`
      : s.error || "Starting: database and model";
    if (s.ready && !S.state) {
      S.state = await api("/api/arena/state");
      S.job = S.state.job;
      renderClock();
      renderAsk();
      renderColumns();
      renderTabs();
      renderJob();
    }
  } catch (error) {
    $("#status").className = "status-chip failed";
    $("#status span").textContent = "The server is not answering";
  }
}
function connect() {
  const source = new EventSource("/api/events");
  source.addEventListener("arena", (e) => onArena(JSON.parse(e.data)));
  source.addEventListener("console", (e) => {
    S.console.push(JSON.parse(e.data).line);
    renderJob();
    if (S.tab === "refine" && S.job && S.job.title === "The Refine Cycle") {
      const pre = $("#view pre");
      if (pre) pre.textContent = S.console.join("\n");
    }
  });
  source.addEventListener("job", (e) => {
    S.job = JSON.parse(e.data);
    renderJob();
    if (S.job.state !== "running") {
      if (S.job.state === "failed") toast("Failed", S.job.result, "bad");
      refreshAll();
    } else renderClock();
  });
}
$("#theme").onclick = () => {
  const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  document.documentElement.dataset.theme = next;
  try {
    localStorage.setItem("adv-theme", next);
  } catch (e) {
    /* private window */
  }
};
connect();
status();
setInterval(status, 5000);
