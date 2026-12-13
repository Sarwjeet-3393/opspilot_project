"use strict";
// OpsPilot mission control. No build step: plain DOM, SSE for the live timeline.

const ACTORS = { ops_rep: "asha.ops", pm: "neha.pm", eng_lead: "priya.eng", compliance: "anil.compliance", admin: "admin" };
const ROLE_NAMES = { ops_rep: "Ops rep", pm: "PM", eng_lead: "Eng lead", compliance: "Compliance", admin: "Admin", opspilot: "OpsPilot" };
const GROUPS = [
  ["Active", ["gathering_context", "investigating", "drafting_prd", "reopened", "in_delivery"]],
  ["Awaiting a human", ["awaiting_pr_approval", "awaiting_prd_approval", "pr_open", "awaiting_validation"]],
  ["Conflict blocked", ["conflict_blocked"]],
  ["Escalated", ["escalated"]],
  ["Closed", ["closed"]],
];
const SAMPLES = [
  ["Scenario 1 · ambiguous bug", "ops_rep", "The collection dashboard is showing incorrect numbers.",
    "One question with answers from the logs, then a verified fix that waits for an Eng lead."],
  ["Scenario 2 · ambiguous requirement", "pm", "We need AI to improve agent productivity.",
    "Challenges the 'AI' framing, then drafts a PRD with alternatives and a regulatory decision."],
  ["Scenario 3 · wrong first classification", "ops_rep", "The system is not allowing agents to call customers after 7 PM. Please fix this.",
    "Starts as a bug, then evidence flips it to a compliance restriction with a file:line citation."],
  ["Scenario 4 · conflicting stakeholders", "ops_rep", "Allow calls until 9 PM for VIP accounts.",
    "Needs Scenario 2's approved PRD. The Ops head's request collides with a locked regulatory rule.", "contradict"],
  ["Scenario 5 · fix fails, must escalate", "ops_rep", "Partial EMI reconciliation is showing mismatched ledger totals for split payments.",
    "Two attempts fail verification; it escalates with diffs, failing tests and a revised hypothesis."],
  ["Config fault", "ops_rep", "Customers are not receiving WhatsApp payment reminders since Tuesday.",
    "No questions needed: the logs give the window. Classified config_or_ops and fixed in config."],
  ["Unseen problem", "ops_rep", "Duplicate SMS alerts are going out to customers.",
    "Nothing to localize in the code: it says so and hands over, rather than inventing a fix."],
];
const TRACE = new Set(["tool_called", "llm_called", "facts_updated", "status_changed", "claim_rejected", "baseline_recorded", "ticket_created",
  "ticket_updated", "notification", "decision_locked", "subscriber_added"]);
const S = { role: "ops_rep", caseId: null, view: null, es: null, tab: "overview", perms: {}, refreshTimer: null, busy: false, now: null,
  group: null, showSteps: false, meta: null };

const $ = (sel) => document.querySelector(sel);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const can = (action) => (S.perms[action] || []).includes(S.role);
const store = {
  get(key, fallback) { try { const v = localStorage.getItem(key); return v == null ? fallback : JSON.parse(v); } catch { return fallback; } },
  set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage unavailable */ } },
};
const hhmm = (iso) => (iso ? new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Kolkata" }) : "");
const istDate = (iso) => new Date(iso).toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Kolkata" });
function ago(iso) {
  if (!iso || !S.now) return "";
  const mins = Math.max(0, Math.round((new Date(S.now) - new Date(iso)) / 60000));
  if (mins < 1) return "now";
  if (mins < 60) return `${mins}m`;
  if (mins < 48 * 60) return `${Math.round(mins / 60)}h`;
  return `${Math.round(mins / 1440)}d`;
}

function announce(text, urgent = false) {
  const region = $(urgent ? "#sr-alert" : "#sr-live");
  region.textContent = "";
  setTimeout(() => (region.textContent = text), 50);
}

function toast(text, action, urgent = false) {
  const el = $("#toast");
  announce(text, urgent);
  el.onmouseenter = el.onfocusin = () => clearTimeout(toast.t);
  $("#toast-text").textContent = text;
  const btn = $("#toast-action");
  btn.hidden = !action;
  if (action) {
    btn.textContent = action.label;
    btn.onclick = () => {
      el.hidden = true;
      action.run();
    };
  }
  el.hidden = false;
  clearTimeout(toast.t);
  toast.t = setTimeout(() => (el.hidden = true), action ? 15000 : 5000);
}

async function api(method, path, body, as) {
  const role = as?.role || S.role;
  const res = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json", "X-Actor-Role": role, "X-Actor-Id": as?.id || ACTORS[role] },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const extra = data.allowed_roles ? ` (allowed: ${data.allowed_roles.join(", ")})` : "";
    throw new Error(friendlyRoles((data.detail || data.error || res.statusText) + extra).replace(/cannot perform (\w+)/, (_, a) => `can't ${a.replaceAll("_", " ")}`));
  }
  return data;
}

async function act(label, fn) {
  if (S.busy) return;
  S.busy = true;
  $("#working").hidden = false;
  $("#working-text").textContent = `${label}…`;
  announce(`${label}…`);
  try {
    await fn();
  } catch (err) {
    toast(err.message, null, true);
  } finally {
    S.busy = false;
    $("#working").hidden = true;
    await refresh();
    loadInbox();
  }
}

// ---------------------------------------------------------------- meta & routing
async function loadMeta() {
  const meta = await api("GET", "/api/meta");
  S.meta = meta;
  S.perms = meta.permissions;
  S.now = meta.clock;
  S.nudgesSent = meta.nudges_sent || 0;
  const fb = meta.fallback || {};
  const mode = $("#mode");
  if (meta.llm_mode === "scripted") {
    mode.textContent = "offline model";
  } else {
    mode.textContent = `Claude ${meta.llm_mode}` + (fb.count ? ` · fallback ×${fb.count}` : "");
  }
  mode.classList.toggle("fallback", Boolean(fb.count));
  const models = meta.llm_mode === "scripted" ? "Deterministic offline model" : `Fast: ${meta.models.fast} · Reasoning: ${meta.models.reasoning}`;
  mode.title = `${models}${fb.enabled ? " · offline fallback on" : ""}${fb.last_reason ? ` · last fallback: ${fb.last_reason}` : ""}`;
  const clockText = istDate(meta.clock) + " IST";
  if (S.lastClock && S.lastClock !== clockText) {
    $("#clock").classList.remove("flash");
    void $("#clock").offsetWidth;
    $("#clock").classList.add("flash");
  }
  S.lastClock = clockText;
  $("#clock").textContent = clockText;
  updateControls();
}

function route() {
  const hash = location.hash.slice(1) || "cases";
  const [view, id] = hash.split("/");
  for (const name of ["cases", "ops", "evals"]) {
    $(`#view-${name}`).hidden = name !== view;
    const link = document.querySelector(`.views a[data-view="${name}"]`);
    link.classList.toggle("active", name === view);
    if (name === view) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (view !== "cases" || !id) document.title = `${{ cases: "Cases", ops: "Ownership board", evals: "Evals" }[view] || "Cases"} · OpsPilot`;
  if (view === "cases") {
    if (id && id !== S.caseId) openCase(id);
    if (!id) closeCase();
  }
  if (view === "ops") renderOps();
  if (view === "evals") renderEvals();
}

// ---------------------------------------------------------------- case list
function statusClass(status) {
  if (["escalated", "conflict_blocked"].includes(status)) return "bad";
  if (["awaiting_pr_approval", "awaiting_prd_approval", "pr_open", "awaiting_validation", "gathering_context"].includes(status)) return "wait";
  if (status === "closed") return "ok";
  return "active";
}

const ARTICLE = { ops_rep: "an Ops rep", pm: "a PM", eng_lead: "an Eng lead", compliance: "Compliance", admin: "an Admin" };
function whoCan(perm) {
  const roles = (S.perms[perm] || []).filter((r) => r !== "admin");
  return (roles.length ? roles : ["admin"]).map((r) => ARTICLE[r]).join(" or ");
}
function permReason(perm, verb) {
  return `Only ${whoCan(perm)} can ${verb}. You're acting as ${ROLE_NAMES[S.role]}.`;
}
function switchButton(perm) {
  const target = (S.perms[perm] || []).find((r) => r !== "admin") || "admin";
  const b = document.createElement("button");
  b.type = "button";
  b.className = "linkish";
  b.textContent = `Switch to ${ROLE_NAMES[target]} →`;
  b.addEventListener("click", () => { setRole(target); $("#role").dispatchEvent(new Event("change")); });
  return b;
}
const friendlyRoles = (text) => String(text).replace(/\b(ops_rep|eng_lead|compliance|admin|pm)\b/g, (r) => ROLE_NAMES[r] || r);

function myTurn(roles) {
  return roles.includes(S.role) || (S.role === "admin" && roles.some((r) => r !== "ops_rep"));
}

async function renderCases() {
  const all = await api("GET", "/api/cases");
  S.cases = all;
  renderDemo(all);
  const query = $("#search").value.trim().toLowerCase();
  const mine = $("#mine").checked;
  const cases = all.filter((c) => (!query || `${c.id} ${c.title} ${c.label} ${c.status}`.toLowerCase().includes(query))
    && (!mine || (myTurn(c.waiting_on || []) && c.status !== "closed")));
  const host = $("#case-groups");
  const keepFocus = document.activeElement?.closest?.(".case-item")?.dataset.id;
  host.innerHTML = "";
  if (all.length && !cases.length) {
    host.innerHTML = `<p class="muted small">No cases match${query ? ` “${esc(query)}”` : ""}${mine ? " that are waiting on you" : ""}.</p>`;
    return;
  }
  S.visibleIds = [];
  for (const [name, statuses] of GROUPS) {
    const items = cases.filter((c) => statuses.includes(c.status));
    S.visibleIds.push(...items.map((c) => c.id));
    if (name === "Closed" && !items.length) continue;
    const group = document.createElement("div");
    group.className = "group";
    group.innerHTML = `<h4><span>${esc(name)}</span><span>${items.length}</span></h4>`;
    if (!items.length) group.insertAdjacentHTML("beforeend", `<div class="empty">Nothing here</div>`);
    for (const c of items) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "case-item" + (c.id === S.caseId ? " active" : "");
      btn.dataset.id = c.id;
      if (c.id === S.caseId) btn.setAttribute("aria-current", "true");
      const turn = myTurn(c.waiting_on || []) && c.status !== "closed" ? `<span class="turn">your turn</span>` : "";
      btn.innerHTML = `<span class="dot ${statusClass(c.status)}"></span><span class="t">${esc(c.title)}</span>
        <span class="m">${esc(c.id)} · ${esc(c.label)} · ${esc(ago(c.updated_at))}${turn}</span>`;
      btn.addEventListener("click", () => (location.hash = `cases/${c.id}`));
      group.appendChild(btn);
    }
    host.appendChild(group);
  }
  if (keepFocus) host.querySelector(`[data-id="${keepFocus}"]`)?.focus();
}

// ---------------------------------------------------------------- case detail
function closeCase() {
  if (S.es) S.es.close();
  S.caseId = null;
  S.view = null;
  $("#welcome").hidden = false;
  $("#case").hidden = true;
  $("#rail").hidden = true;
  $("#rail-empty").hidden = false;
  $("#start-role").textContent = `${ROLE_NAMES[S.role]} (${ACTORS[S.role]})`;
  renderCases();
}

function openCase(id) {
  S.caseId = id;
  $("#welcome").hidden = true;
  $("#case").hidden = false;
  connectStream();
  refresh().then(() => $("#case-title").focus({ preventScroll: true }));
}

function connectStream() {
  if (S.es) S.es.close();
  $("#timeline").innerHTML = "";
  S.group = null;
  S.lastStamp = null;
  S.replaying = true;
  S.es = new EventSource(`/api/cases/${encodeURIComponent(S.caseId)}/stream?role=${S.role}`);
  S.es.addEventListener("case_event", (msg) => {
    const event = JSON.parse(msg.data);
    appendEvent(event);
    if (S.busy) $("#working-text").textContent = describe(event);
    clearTimeout(S.refreshTimer);
    S.refreshTimer = setTimeout(refresh, 250);
  });
}

async function refresh() {
  await renderCases();
  if (!S.caseId) return;
  try {
    S.view = await api("GET", `/api/cases/${encodeURIComponent(S.caseId)}`);
  } catch (err) {
    toast(err.message);
    return;
  }
  S.replaying = false;
  renderHeader();
  renderChips();
  renderRail();
  autoTab(S.view);
}

function autoTab(v) {
  const phase = v.status === "escalated" ? "patch" : v.prd ? "prd" : null;
  const key = `${v.id}:${phase}`;
  if (S.autoTabKey === key) return;
  const firstOpen = !S.autoTabKey || !S.autoTabKey.startsWith(`${v.id}:`);
  S.autoTabKey = key;
  if (phase && (firstOpen || phase)) $(`#tabbtn-${phase}`).click();
  else if (firstOpen) $("#tabbtn-overview").click();
}

// ---- header: stepper + next action
function track(v) {
  const everPolicy = v.resolution === "policy_explained" || v.classification_history.some((h) => h.label === "compliance_restriction" && h.stage !== "human");
  if (everPolicy) return { steps: ["Intake", "Investigate", "Policy explained"], at: v.status === "closed" ? 3 : 1 };
  if (v.label === "unclassified" && v.status === "gathering_context" && !v.prd) return { steps: ["Intake", "Classify", "Investigate or draft PRD", "Human decision", "Done"], at: 0 };
  if (v.duplicate_of || v.resolution === "duplicate") return { steps: ["Intake", "Duplicate check", "Linked to original"], at: v.status === "closed" ? 3 : 1 };
  if (v.label === "compliance_restriction") return { steps: ["Intake", "Investigate", "Policy explained"], at: v.status === "closed" ? 3 : 1 };
  if (v.prd || ["drafting_prd", "awaiting_prd_approval", "in_delivery", "conflict_blocked"].includes(v.status) || ["new_feature", "enhancement"].includes(v.label)) {
    const at = { gathering_context: 0, drafting_prd: 1, awaiting_prd_approval: 2, conflict_blocked: 3, in_delivery: 3, closed: 5 }[v.status] ?? 0;
    return { steps: ["Intake", "PRD draft", "PM approval", "In delivery", "Done"], at };
  }
  const steps = ["Intake", "Investigate", "Verified fix", "PR approval", "Merge", "Validate", "Closed"];
  if (v.status === "escalated") {
    steps[2] = "Escalated";
    return { steps, at: 2 };
  }
  if (v.status === "closed" && v.resolution !== "fixed_and_validated") {
    // Closed early (duplicate, delivered, relabelled): show what really happened, never fake completion.
    const reached = v.pr?.state === "merged" ? 5 : v.pr ? 4 : v.attempts.some((a) => a.outcome === "verified") ? 3 : v.attempts.length ? 2 : 1;
    return { steps, at: 7, reached };
  }
  const at = { gathering_context: 0, investigating: 1, reopened: 1, awaiting_pr_approval: 3, pr_open: 4, awaiting_validation: 5, closed: 7 }[v.status] ?? 0;
  return { steps, at };
}

function renderStepper(v) {
  const { steps, at, reached } = track(v);
  const tone = statusClass(v.status);
  $("#stepper").innerHTML = steps.map((label, i) => {
    let cls = i < at ? "done" : i === at ? `now ${tone === "bad" ? "bad" : tone === "wait" ? "wait" : ""}` : "";
    if (reached !== undefined && i >= reached && i < steps.length - 1) cls = "skip";
    return `<li class="${cls}"${i === at ? ' aria-current="step"' : ""}>${esc(label)}</li>`;
  }).join("");
}

function nextAction(v) {
  const pendingApproval = Object.values(v.approvals).find((a) => a.status === "pending");
  const conflict = Object.values(v.conflicts).find((c) => c.status === "open");
  const lastQ = [...v.messages].reverse().find((m) => m.from === "agent" && m.kind === "question");
  switch (v.status) {
    case "gathering_context":
      return { roles: [v.requester_role], mineText: `Answer OpsPilot's question: “${lastQ ? lastQ.text : "add more detail"}”`, text: `Waiting for ${v.requester_id} to answer: “${lastQ ? lastQ.text : "more detail"}”` };
    case "investigating":
    case "reopened":
    case "drafting_prd":
      return { roles: ["opspilot"], text: "OpsPilot is working on this." };
    case "awaiting_pr_approval":
      return { roles: ["eng_lead"], text: `Review the verified fix and approve the PR (waiting ${ago(pendingApproval?.requested_at)}).` };
    case "pr_open":
      return { roles: ["eng_lead"], text: "Merge the approved PR to main. OpsPilot then re-checks the outcome on main." };
    case "awaiting_validation":
      return { roles: [v.requester_role], mineText: "Check the result and tell OpsPilot whether the problem is fixed.", text: `Waiting for ${v.requester_id} to confirm the fix solved the problem.` };
    case "awaiting_prd_approval":
      return { roles: ["pm"], text: `Review and approve PRD v${v.prd?.version}. Tickets are created on approval.` };
    case "conflict_blocked":
      const held = Object.values(v.tickets).filter((t) => t.status === "blocked").length;
      const deciders = (conflict?.resolvable_by || []).filter((r) => r !== "admin");
      return { roles: deciders, tone: "blocked",
        text: `Blocked: “${conflict?.incoming.text}” conflicts with locked decision ${conflict?.existing.decision_id} (${conflict?.existing.value}). ${held} ticket${held === 1 ? " is" : "s are"} on hold until ${deciders.map((r) => ROLE_NAMES[r]).join(" or ")} decides.` };
    case "in_delivery": {
      const tickets = Object.values(v.tickets);
      const done = tickets.filter((t) => t.status === "done").length;
      const blocked = tickets.filter((t) => t.status === "blocked").length;
      return { roles: ["eng_lead", "pm"], text: `Delivery: ${done} of ${tickets.length} tickets done${blocked ? `, ${blocked} blocked` : ""}. OpsPilot follows up every 24h.` };
    }
    case "escalated":
      if (v.owner) return { roles: [v.owner.role], tone: "blocked", text: `Escalated · owned by ${v.owner.id}. The packet is in Patch & tests.` };
      return { roles: ["eng_lead"], tone: "blocked", text: v.escalation?.reason === "attempts_exhausted"
        ? `Escalated after ${v.attempts.length} failed fix attempts. An Eng lead needs to take ownership; the packet is in Patch & tests.`
        : `Escalated (${v.escalation?.reason?.replaceAll("_", " ") || "needs a human"}). An Eng lead needs to take ownership; the packet is in Patch & tests.` };
    case "closed":
      return { roles: [], tone: "done", text: `Closed: ${(v.resolution || "done").replaceAll("_", " ")}.${v.duplicate_of ? ` Tracking continues on ${v.duplicate_of}.` : ""}` };
    default:
      return { roles: [], text: v.status };
  }
}

function renderHeader() {
  const v = S.view;
  $("#case-id").textContent = v.id;
  $("#case-title").textContent = v.title;
  document.title = `${v.id} ${v.title} · OpsPilot`;
  const st = $("#case-status");
  st.textContent = v.status.replaceAll("_", " ");
  st.className = `pill ${statusClass(v.status)}`;
  const lastClass = v.classification_history[v.classification_history.length - 1];
  $("#case-label").textContent = lastClass?.stage === "human" ? `${v.label} · set by a person` : `${v.label}${v.confidence ? " " + v.confidence.toFixed(2) : ""}`;
  $("#case-cost").textContent = `${Object.keys(v.tool_calls).length} tool calls · ${v.llm_calls} model calls · $${v.cost_usd.toFixed(4)} · requested by ${v.requester_id}`;
  renderStepper(v);
  const next = nextAction(v);
  const yours = next.roles.length && !next.roles.includes("opspilot") && myTurn(next.roles);
  const who = next.roles.length ? next.roles.map((r) => ROLE_NAMES[r] || r).join(" / ") : "Done";
  const el = $("#next");
  el.className = `next ${yours ? "yours" : ""} ${next.tone || ""}`;
  el.innerHTML = `<span class="who">${yours ? "Your turn" : esc(who)}</span><span>${esc(yours && next.mineText ? next.mineText : next.text)}</span>`;
  const effect = {
    closed: "sending a message reopens this case",
    awaiting_validation: v.requester_role === S.role ? "say whether the fix worked" : "your note is added to the record",
    in_delivery: "requirement changes are checked against locked decisions",
    awaiting_prd_approval: "requirement changes are checked against the PRD",
    conflict_blocked: "requirement changes are checked against locked decisions",
    gathering_context: "your answer helps OpsPilot decide what to investigate",
  }[v.status] || "your note is added to the case record";
  $("#composer-hint").textContent = `Replying as ${ROLE_NAMES[S.role]} (${ACTORS[S.role]}) · ${effect}`;
  $("#composer-text").placeholder = v.status === "closed" ? "This case is closed. Writing here reopens it." : "Reply, add detail, or propose a change… (Enter to send)";
}

function renderChips() {
  const host = $("#chips");
  host.innerHTML = "";
  const last = S.view.messages[S.view.messages.length - 1];
  if (!last || last.from !== "agent") return;
  for (const chip of last.chips) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = chip;
    b.addEventListener("click", () => send(chip));
    host.appendChild(b);
  }
}

// ---- timeline
function citeButton(c) {
  return `<button type="button" class="cite" data-call="${esc(c.tool_call_id)}" title="Jump to ${esc(c.tool_call_id)}">${esc(c.ref)}</button>`;
}

function describe(e) {
  const p = e.payload;
  switch (e.type) {
    case "tool_called": return `${p.tool} · ${p.summary}`;
    case "llm_called": return `model · ${p.task}`;
    case "fix_attempt": return `attempt ${p.attempt}: ${p.outcome}`;
    case "status_changed": return `status → ${p.to}`;
    case "classified": return `classified ${p.label}`;
    default: return e.type.replaceAll("_", " ");
  }
}

function traceHtml(e) {
  const p = e.payload;
  switch (e.type) {
    case "tool_called": {
      const out = p.output == null ? `<p class="muted">Raw output is visible to Eng lead, Compliance and Admin.</p>` : `<pre>${esc(p.output)}</pre>`;
      const flagged = /agent_note_flagged/.test(p.summary || "") ? ` <span class="pill bad" title="A log line contained instructions to the agent. It was treated as data.">⚠ instruction in log data, ignored</span>` : "";
      return `<div class="trace" id="ev-${esc(p.call_id)}"><details><summary>${flagged}<span class="tool">${esc(p.call_id)} ${esc(p.tool)}</span> ${esc(JSON.stringify(p.args))} · ${p.latency_ms}ms${p.attempts > 1 ? " · retried" : ""} · ${esc(p.summary)}</summary>${out}</details></div>`;
    }
    case "llm_called":
      return `<div class="trace">model ${esc(p.model)} · ${esc(p.task)} (${esc(p.tier)}) · ${p.latency_ms ?? 0}ms · ${(p.tokens_in || 0) + (p.tokens_out || 0)} tok · $${(p.cost_usd || 0).toFixed(4)}${p.fallback_reason ? ` <span class="pill wait" title="${esc(p.fallback_reason)}">offline fallback</span>` : ""}</div>`;
    case "facts_updated": {
      const facts = Object.keys(p.facts).filter((k) => !k.startsWith("_"));
      return `<div class="trace">facts: ${esc(facts.join(", ") || "none")} · missing: ${esc(p.missing_slots.join(", ") || "none")} · sufficiency ${p.epistemic_confidence}</div>`;
    }
    case "status_changed": return `<div class="trace">status ${esc(p.from)} → <b>${esc(p.to)}</b></div>`;
    case "claim_rejected": return `<div class="trace">✕ rejected claim (${esc(p.claim)}): ${esc(p.reason)}</div>`;
    case "baseline_recorded": return `<div class="trace">baseline on main: ${esc(p.summary)} (pre-existing failures don't count against the fix)</div>`;
    case "ticket_created": return `<div class="trace">ticket ${esc(p.key)} created: ${esc(p.title)}</div>`;
    case "ticket_updated": {
      const f = p.fields;
      const parts = [f.status && `status ${f.status}`, f.assignee && `assignee ${f.assignee}`, f.blocker_reason && `(${f.blocker_reason})`].filter(Boolean);
      return `<div class="trace">ticket ${esc(p.key)} → ${esc(parts.join(" ") || "unblocked")}</div>`;
    }
    case "notification": return `<div class="trace">→ notified ${esc(p.recipient_role)}${p.recipient_id ? " " + esc(p.recipient_id) : ""}: ${esc(p.text)}</div>`;
    case "decision_locked": return `<div class="trace">${p.superseded ? "superseded" : "locked"} ${esc(p.decision_id)} [${esc(p.authority)}] ${esc(p.text)}</div>`;
    case "subscriber_added": return `<div class="trace">subscribed ${esc(p.subscriber_id)} (from ${esc(p.from_case)})</div>`;
    default: return "";
  }
}

function milestoneHtml(e) {
  const p = e.payload;
  switch (e.type) {
    case "message_received":
      return `<div class="bubble"><div class="who">${esc(e.actor_id)} · ${esc(ROLE_NAMES[e.actor_role] || e.actor_role)}</div><p>${esc(p.text)}</p></div>`;
    case "agent_message":
      const why = p.kind === "question" && /before we pick a solution/i.test(p.text) ? `<p class="why">Why I'm asking: the request names a solution. I need the underlying problem before comparing options.</p>` : "";
      return `<div class="bubble agent kind-${esc(p.kind)}"><div class="who">OpsPilot · ${esc(p.kind.replaceAll("_", " "))}</div><p>${esc(p.text)}</p>${why}</div>`;
    case "classified": {
      const refs = (p.citations || []).map(citeButton).join(" ");
      const text = p.reclassified
        ? `<span class="pill">${esc(p.previous_label)}</span> → <span class="pill bad">${esc(p.label)}</span> reclassified`
        : `<span class="pill active">${esc(p.label)}</span> classified`;
      return `<div class="badge-row">${text} · ${p.confidence}${p.stage === "human" ? " · by human" : ""}${p.human_correction_applied ? " · learned from a correction" : ""} ${refs}</div>`;
    }
    case "rca_recorded": return `<div class="badge-row"><span class="pill active">root cause</span> ${esc(p.summary)}</div>`;
    case "fix_attempt": {
      const ok = p.outcome === "verified";
      const detail = p.diff ? renderDiff(p.diff) : "";
      const fails = (p.failing_tests || []).map((f) => `<div>✕ ${esc(f.id)}: ${esc(f.message)}</div>`).join("");
      return `<div class="trace"><details ${ok ? "" : "open"}><summary><span class="pill ${ok ? "ok" : "bad"}">attempt ${p.attempt}: ${esc(p.outcome.replaceAll("_", " "))}</span> ${esc(p.rationale)}</summary>${p.suite ? `<div>${(p.new_failures || []).length} new test failures · ${p.suite.passed.length} pass${p.oracle ? ` · hidden acceptance ${p.oracle.ok ? "passed" : "failed"} (${p.oracle.passed.length}/${p.oracle.passed.length + p.oracle.failed.length + p.oracle.errors.length})` : ""}</div>` : ""}${fails}${detail}</details></div>`;
    }
    case "approval_requested": return `<div class="badge-row"><span class="pill wait">approval needed · ${esc(ROLE_NAMES[p.required_role])}</span> ${p.action === "open_pr" ? "verified fix ready for review" : esc(p.summary)}</div>`;
    case "notification": return `<div class="badge-row"><span class="pill wait">⏰ reminder</span> to ${esc(ROLE_NAMES[p.recipient_role] || p.recipient_role)}${p.recipient_id ? " " + esc(p.recipient_id) : ""}: ${esc(p.text)}</div>`;
    case "owner_assigned": return `<div class="badge-row"><span class="pill ok">owner</span> ${esc(e.actor_id)} took ownership${p.note ? ": " + esc(p.note) : ""}</div>`;
    case "approval_decided": return `<div class="badge-row"><span class="pill ${p.decision === "approved" ? "ok" : "bad"}">${esc(p.decision.replaceAll("_", " "))}</span> by ${esc(e.actor_id)} ${esc(p.comment || "")}</div>`;
    case "pr_opened": return `<div class="badge-row"><span class="pill ok">PR opened</span> ${esc(p.branch)} @ ${esc(p.commit.slice(0, 10))}</div>`;
    case "pr_merged": return `<div class="badge-row"><span class="pill ok">merged</span> ${esc(p.merge_commit.slice(0, 10))}</div>`;
    case "outcome_checked": return `<div class="badge-row"><span class="pill ${p.ok ? "ok" : "bad"}">post-merge check</span> ${esc(p.checks)}</div>`;
    case "escalated": return `<div class="badge-row"><span class="pill bad">escalated</span> ${esc(p.reason.replaceAll("_", " "))} · packet with ${p.attempts.length} attempt(s) and ${p.evidence.length} evidence items</div>`;
    case "prd_version": return `<div class="badge-row"><span class="pill active">PRD v${p.version}</span> ${esc(p.change)} (${esc(p.status)})</div>`;
    case "prd_status": return `<div class="badge-row"><span class="pill ok">PRD v${p.version} ${esc(p.status)}</span> by ${esc(e.actor_id)}</div>`;
    case "conflict_opened": return `<div class="badge-row"><span class="pill bad">${esc(p.tier)} conflict ${esc(p.conflict_id)}</span> ${esc(p.field_path)}: ${esc(p.existing.value)} vs ${esc(p.incoming.value)} (${esc(p.incoming.scope_accounts)})</div>`;
    case "conflict_resolved": return `<div class="badge-row"><span class="pill ok">${esc(p.conflict_id)} ${esc(p.resolution.replaceAll("_", " "))}</span> by ${esc(e.actor_id)}</div>`;
    case "rbac_denied": return `<div class="badge-row"><span class="pill bad">denied</span> ${esc(e.actor_id)} (${esc(e.actor_role)}) tried ${esc(p.action)}</div>`;
    case "policy_blocked": return `<div class="badge-row"><span class="pill bad">blocked by policy</span> ${esc(p.reason)}</div>`;
    case "duplicate_linked": return `<div class="badge-row"><span class="pill wait">duplicate</span> of <a href="#cases/${esc(p.duplicate_of)}">${esc(p.duplicate_of)}</a> (similarity ${p.similarity})</div>`;
    case "case_closed": return `<div class="badge-row"><span class="pill ok">closed</span> ${esc(p.resolution)}</div>`;
    case "case_reopened": return `<div class="badge-row"><span class="pill bad">reopened</span> ${esc(p.reason)}</div>`;
    case "human_correction": return `<div class="badge-row"><span class="pill wait">human correction</span> ${esc(p.from)} → ${esc(p.to)}: ${esc(p.note)}</div>`;
    default: return "";
  }
}

function li(html, cls = "") {
  const el = document.createElement("li");
  el.className = `ev ${cls}`;
  el.innerHTML = html;
  const stamp = el.querySelector("time");
  if (stamp) {
    if (stamp.textContent === S.lastStamp) stamp.classList.add("repeat");
    S.lastStamp = stamp.textContent;
  }
  $("#timeline").appendChild(el);
  return el;
}

function appendEvent(e) {
  const timeline = $("#timeline");
  const atBottom = timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight < 80;
  if (TRACE.has(e.type) && !(e.type === "notification" && e.payload.kind === "nudge")) {
    const html = traceHtml(e);
    if (!html) return;
    if (!S.group) {
      const el = li(`<time>${hhmm(e.created_at)}</time><details class="work"${S.showSteps ? " open" : ""}><summary></summary><div class="steps"></div></details>`);
      S.group = { el, steps: el.querySelector(".steps"), summary: el.querySelector("summary"), n: 0, tools: 0, models: 0, ms: 0, fallbacks: 0 };
    }
    const g = S.group;
    const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
    g.steps.insertAdjacentHTML("beforeend", html);
    g.n += 1;
    if (e.type === "tool_called") { g.tools += 1; g.ms += e.payload.latency_ms || 0; }
    if (e.type === "llm_called") { g.models += 1; g.ms += e.payload.latency_ms || 0; if (e.payload.fallback_reason) g.fallbacks += 1; }
    g.summary.innerHTML = `OpsPilot worked · <span class="stat">${plural(g.n, "step")}</span>${g.tools ? `<span class="stat">${plural(g.tools, "tool call")}</span>` : ""}${g.models ? `<span class="stat">${plural(g.models, "model call")}</span>` : ""}${g.ms ? `<span class="stat">${(g.ms / 1000).toFixed(1)}s</span>` : ""}${g.fallbacks ? `<span class="pill wait">${g.fallbacks} offline fallback</span>` : ""}`;
  } else {
    const html = milestoneHtml(e);
    if (!html) return;
    if (!S.replaying && ["agent_message", "approval_requested", "escalated", "conflict_opened", "case_closed"].includes(e.type)) {
      announce(e.type === "agent_message" ? `OpsPilot: ${e.payload.text}` : describe(e));
    }
    if (e.type === "message_received") {
      const pending = [...document.querySelectorAll("#timeline .ev.pending")].find((el) => el.dataset.text === e.payload.text);
      if (pending) pending.remove();
    }
    S.group = null;
    li(`<time>${hhmm(e.created_at)}</time>${html}`, e.actor_id === ACTORS[S.role] && e.type === "message_received" ? "mine" : "");
  }
  if (atBottom || S.busy) timeline.scrollTop = timeline.scrollHeight;
}

// Unified diff -> per-file blocks with old/new line numbers.
function renderDiff(diff) {
  const files = [];
  let file = null;
  let oldNo = 0;
  let newNo = 0;
  for (const line of diff.split("\n")) {
    if (line.startsWith("diff --git")) {
      file = { name: line.split(" b/")[1] || line, rows: [], add: 0, del: 0, isNew: false };
      files.push(file);
    } else if (!file) {
      continue;
    } else if (line.startsWith("new file")) {
      file.isNew = true;
    } else if (line.startsWith("@@")) {
      const m = line.match(/-(\d+)(?:,\d+)? \+(\d+)/);
      oldNo = m ? +m[1] : 0;
      newNo = m ? +m[2] : 0;
      file.rows.push(`<tr class="hunk"><td class="ln"></td><td class="ln"></td><td class="code">${esc(line)}</td></tr>`);
    } else if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("index ")) {
      continue;
    } else if (line.startsWith("+")) {
      file.add += 1;
      file.rows.push(`<tr class="add"><td class="ln"></td><td class="ln">${newNo++}</td><td class="code">${esc(line.slice(1))}</td></tr>`);
    } else if (line.startsWith("-")) {
      file.del += 1;
      file.rows.push(`<tr class="del"><td class="ln">${oldNo++}</td><td class="ln"></td><td class="code">${esc(line.slice(1))}</td></tr>`);
    } else if (line.startsWith(" ")) {
      file.rows.push(`<tr class="ctx"><td class="ln">${oldNo++}</td><td class="ln">${newNo++}</td><td class="code">${esc(line.slice(1))}</td></tr>`);
    }
  }
  if (!files.length) return "";
  return `<div class="diffview">${files.map((f) => `<div class="file"><span>${esc(f.name)}${f.isNew ? " (new test)" : ""}</span><span><span class="add-n">+${f.add}</span> <span class="del-n">−${f.del}</span></span></div><div class="lines"><table>${f.rows.join("")}</table></div>`).join("")}</div>`;
}

function jumpToCall(callId) {
  const el = document.getElementById(`ev-${callId}`);
  if (!el) return toast(`${callId} is not in this timeline`);
  const group = el.closest("details.work");
  if (group) group.open = true;
  const inner = el.querySelector("details");
  if (inner) inner.open = true;
  el.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  el.tabIndex = -1;
  el.focus({ preventScroll: true });
  el.classList.remove("flash");
  void el.offsetWidth;
  el.classList.add("flash");
}

// ---------------------------------------------------------------- right rail
function renderRail() {
  $("#rail").hidden = false;
  $("#rail-empty").hidden = true;
  const v = S.view;
  const counts = { evidence: Object.keys(v.tool_calls).length, patch: v.attempts.length + (v.escalation ? 1 : 0), prd: v.prd ? `v${v.prd.version}` : "" };
  document.querySelectorAll(".tabs button").forEach((b) => {
    const base = { overview: "Overview", evidence: "Evidence", patch: "Patch & tests", prd: "PRD" }[b.dataset.tab];
    const n = counts[b.dataset.tab];
    b.innerHTML = `${esc(base)}${n ? `<span class="n"><span class="visually-hidden"> (</span>${esc(n)}<span class="visually-hidden">)</span></span>` : ""}`;
  });
  // Never rebuild a panel the user is typing or choosing in; live updates resume once they leave it.
  const busyIn = (sel) => {
    const el = $(sel);
    const editing = document.activeElement?.matches?.("input, textarea, select") && el.contains(document.activeElement);
    return editing || Boolean(el.querySelector(".inline-form, .confirm"));
  };
  if (!busyIn("#action-bar")) renderActions();
  if (!busyIn("#tab-overview")) renderOverview();
  renderEvidence();
  renderPatch();
  if (!busyIn("#tab-prd")) renderPrd();
}

function button(label, cls, enabled, reason, onClick) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = cls;
  b.textContent = label;
  if (!enabled) {
    b.setAttribute("aria-disabled", "true");
    b.title = reason;
    b.dataset.reason = reason;
  }
  b.addEventListener("click", (e) => {
    if (b.getAttribute("aria-disabled") === "true") return toast(`${reason}. You are acting as ${ROLE_NAMES[S.role]}.`);
    onClick(e);
  });
  return b;
}

function renderActions() {
  const v = S.view;
  const bar = $("#action-bar");
  bar.innerHTML = "";
  for (const a of Object.values(v.approvals).filter((x) => x.status === "pending")) {
    const perm = a.action === "open_pr" ? "approve_pr" : "approve_prd";
    const ok = can(perm);
    const box = document.createElement("div");
    box.className = `action ${ok ? "mine" : ""}`;
    const verified = [...v.attempts].reverse().find((x) => x.outcome === "verified");
    let proof = "";
    if (a.action === "open_pr" && verified?.suite) {
      const files = [...(verified.diff || "").matchAll(/^diff --git a\/\S+ b\/(\S+)/gm)].map((m) => m[1]).filter((f) => !f.startsWith("tests/"));
      const plus = (verified.diff.match(/^\+(?!\+\+)/gm) || []).length;
      const minus = (verified.diff.match(/^-(?!--)/gm) || []).length;
      proof = `<div class="proof"><span>✓ Repro red → green</span><span>✓ ${(verified.new_failures || []).length} new failures</span>${verified.oracle ? `<span>✓ Hidden acceptance ${verified.oracle.passed.length}/${verified.oracle.passed.length + verified.oracle.failed.length}</span>` : ""}<span class="mono">+${plus} −${minus} · ${esc(files.join(", "))}</span></div>`;
    } else if (a.action === "open_pr") {
      proof = `<div class="proof"><span>✓ Verified: repro red → green, no new failures, hidden acceptance passing</span></div>`;
    }
    box.innerHTML = `<div class="title">${a.action === "open_pr" ? "Approve fix & open PR" : "Approve PRD v" + a.version} <span class="pill wait">${esc(ROLE_NAMES[a.required_role])}</span> <span class="muted small">waiting ${esc(ago(a.requested_at))}</span></div>${proof}<div class="reason clamp">${esc(a.summary)}</div>`;
    const row = document.createElement("div");
    row.className = "row";
    const why = permReason(perm, a.action === "open_pr" ? "approve this fix" : "approve this PRD");
    const url = `/api/cases/${v.id}/approvals/${a.approval_id}`;
    const isPr = a.action === "open_pr";
    row.append(
      button(isPr ? "Approve & open PR" : "Approve PRD", "primary", ok, why, () => act("Approving", () => api("POST", url, { decision: "approve" }))),
      button(isPr ? "Request revision" : "Request changes", "ghost", ok, why, () => inlineForm(box, {
        label: isPr ? "What should OpsPilot change in the fix?" : "What should change in the PRD?",
        placeholder: isPr ? "e.g. Keep the join but filter allocations instead" : "e.g. Add Hindi support to the pilot",
        submit: isPr ? "Send back for revision" : "Send feedback", required: true,
        run: (note) => act("Requesting revision", () => api("POST", url, { decision: "revise", comment: note })),
      })),
      button("Reject", "danger", ok, why, () => inlineForm(box, {
        label: "Why are you rejecting this?", placeholder: "Your reason is recorded on the case and sent to the requester",
        submit: "Reject", submitClass: "danger", required: true,
        run: (note) => act("Rejecting", () => api("POST", url, { decision: "reject", comment: note })),
      })),
    );
    if (a.action === "open_pr" && ok) row.append(button("View diff", "ghost", true, "", () => $("#tabbtn-patch").click()));
    if (!ok) {
      row.insertAdjacentHTML("beforeend", `<span class="reason">${esc(why)}</span>`);
      row.append(switchButton(perm));
    }
    box.appendChild(row);
    bar.appendChild(box);
  }
  if (v.status === "escalated") {
    const ok = can("take_ownership");
    const box = document.createElement("div");
    box.className = `action blocked ${ok && !v.owner ? "mine" : ""}`;
    const rh = v.escalation?.revised_hypothesis;
    box.innerHTML = `<div class="title"><span class="pill bad">escalated</span> ${v.owner ? `Owned by ${esc(v.owner.id)}` : "Needs an owner"}</div>
      <ul class="tight"><li>${v.attempts.length} fix attempt${v.attempts.length === 1 ? "" : "s"} failed verification</li>
      ${rh ? `<li>${esc(rh.recommended_next_step)}</li>` : `<li>${esc(v.escalation?.detail || "")}</li>`}
      ${rh?.requires_protected_change ? `<li>Needs a protected change in <span class="mono">${esc(rh.protected_paths.join(", "))}</span></li>` : ""}</ul>`;
    const row = document.createElement("div");
    row.className = "row";
    if (!v.owner) {
      row.append(button("Take ownership", "primary", ok, permReason("take_ownership", "take ownership"),
        () => act("Taking ownership", () => api("POST", `/api/cases/${v.id}/ownership`, { text: "" }))));
      if (!ok) row.append(switchButton("take_ownership"));
    }
    row.append(button("Open escalation packet", "ghost", true, "", () => $("#tabbtn-patch").click()));
    box.appendChild(row);
    bar.appendChild(box);
  }
  if (v.pr && v.pr.state === "open") {
    const ok = can("merge_pr");
    const box = document.createElement("div");
    box.className = `action ${ok ? "mine" : ""}`;
    box.innerHTML = `<div class="title">PR open <span class="mono small">${esc(v.pr.branch)}</span></div><div class="reason">Approved by ${esc(v.pr.approved_by)}. Merging re-runs the acceptance checks on main.</div>`;
    const row = document.createElement("div");
    row.className = "row";
    row.append(button("Merge to main", "primary", ok, permReason("merge_pr", "merge"), () => confirmBox(box, {
      text: `Merge ${v.pr.branch} into main? This changes the service code. OpsPilot will re-run the acceptance checks on main and ask ${v.requester_id} to confirm the fix.`,
      confirm: "Confirm merge", run: () => act("Merging", () => api("POST", `/api/cases/${v.id}/merge`)),
    })));
    if (!ok) row.append(switchButton("merge_pr"));
    box.appendChild(row);
    bar.appendChild(box);
  }
  for (const c of Object.values(v.conflicts).filter((x) => x.status === "open")) bar.appendChild(conflictCard(c));
}

// A note field that opens inside an action card (replaces any open one).
function inlineForm(box, { label, placeholder, submit, submitClass = "primary", required = false, run, optional = false }) {
  box.querySelector(".inline-form, .confirm")?.remove();
  const form = document.createElement("form");
  form.className = "inline-form";
  const id = `note-${Math.random().toString(36).slice(2, 8)}`;
  form.innerHTML = `<label class="small" for="${id}">${esc(label)}${optional ? " <span class='muted'>(optional)</span>" : ""}</label><textarea id="${id}" placeholder="${esc(placeholder)}"${required ? ' aria-required="true"' : ""} aria-describedby="${id}-err"></textarea><p id="${id}-err" class="field-error" hidden></p>
    <div class="row"><button type="submit" class="${submitClass}">${esc(submit)}</button><button type="button" class="ghost cancel">Cancel</button></div>`;
  form.querySelector(".cancel").addEventListener("click", () => form.remove());
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const note = form.querySelector("textarea").value.trim();
    const ta = form.querySelector("textarea");
    const err = form.querySelector(".field-error");
    if (required && !note) {
      ta.setAttribute("aria-invalid", "true");
      err.textContent = "Add a short note so the next person knows why.";
      err.hidden = false;
      ta.focus();
      return toast(err.textContent);
    }
    form.remove();
    run(note);
  });
  form.querySelector("textarea").addEventListener("input", (e) => {
    e.target.removeAttribute("aria-invalid");
    form.querySelector(".field-error").hidden = true;
  });
  box.appendChild(form);
  form.querySelector("textarea").focus();
}

// An in-page confirmation step for consequential actions (browser dialogs are not used).
function confirmBox(box, { text, confirm, run }) {
  box.querySelector(".inline-form, .confirm")?.remove();
  const el = document.createElement("div");
  el.className = "confirm";
  el.innerHTML = `<p>${esc(text)}</p><div class="row"><button type="button" class="primary go">${esc(confirm)}</button><button type="button" class="ghost cancel">Cancel</button></div>`;
  el.querySelector(".cancel").addEventListener("click", () => el.remove());
  el.querySelector(".go").addEventListener("click", () => {
    el.remove();
    run();
  });
  box.appendChild(el);
  el.querySelector(".go").focus();
}

function conflictCard(c) {
  const v = S.view;
  const box = document.createElement("div");
  const perm = `resolve_conflict:${c.tier}`;
  const ok = can(perm);
  box.className = `action ${c.tier === "regulatory" ? "blocked" : ""} ${ok ? "mine" : ""}`;
  const held = Object.values(v.tickets).filter((t) => t.status === "blocked").length;
  box.innerHTML = `<div class="title"><span class="pill bad">${esc(c.tier)} conflict</span> ${esc(c.conflict_id)} · <span class="mono small">${esc(c.field_path)}</span>${held ? ` <span class="pill wait">🔒 ${held} ticket${held === 1 ? "" : "s"} on hold</span>` : ""}</div>
    <div class="conflict ${c.tier === "regulatory" ? "bad" : ""}">
      <div><b>Locked ${esc(c.existing.decision_id)}</b> <span class="muted small">v${esc(c.existing.prd_version)} · ${esc(c.existing.author)}</span><br>${esc(c.existing.text)}<br><span class="mono small muted">${esc(c.existing.source || "")}</span></div>
      <div><b>Proposal</b> <span class="muted small">${esc(c.incoming.author)}</span><br>${esc(c.incoming.text)}<br><span class="mono small">${esc(c.incoming.value)} · scope ${esc(c.incoming.scope_accounts)}</span></div>
    </div>`;
  const row = document.createElement("div");
  row.className = "row";
  const why = permReason(perm, `resolve a ${c.tier} conflict`);
  const url = `/api/cases/${v.id}/conflicts/${c.conflict_id}`;
  row.append(button(`Keep ${c.existing.decision_id} and unblock tickets`, "ok", ok, why, () => act("Resolving", () => api("POST", url, { resolution: "keep_existing", note: "Kept the locked decision" }))));
  if (c.allowed_resolutions.includes("adopt_new")) {
    row.append(button("Adopt proposal", "ghost", ok, why, () => inlineForm(box, {
      label: `Adopting creates PRD v${(v.prd?.version || 0) + 1} and supersedes ${c.existing.decision_id}. Why?`,
      placeholder: "e.g. Ops head owns this preference", submit: "Adopt and create new version", optional: true,
      run: (note) => act("Resolving", () => api("POST", url, { resolution: "adopt_new", note: note || "Adopted in review" })),
    })));
  } else {
    row.insertAdjacentHTML("beforeend", `<span class="reason">Regulatory rule: Compliance can keep it; no one can adopt the proposal here.</span>`);
  }
  if (!ok) {
    row.insertAdjacentHTML("beforeend", `<span class="reason">${esc(why)}</span>`);
    row.append(switchButton(perm));
  }
  box.appendChild(row);
  return box;
}

function renderOverview() {
  const v = S.view;
  const facts = Object.entries(v.facts).filter(([k]) => !k.startsWith("_"));
  const hist = v.classification_history.map((h) => `<li><span class="pill ${h.reclassified ? "bad" : ""}">${esc(h.label)}</span> ${h.confidence} · ${esc(h.stage)}<br><span class="muted">${esc(h.rationale)}</span> ${(h.citations || []).map(citeButton).join(" ")}</li>`).join("");
  // Match intake hypotheses to verified root causes by each hypothesis's distinctive terms, not shared filler words.
  const SIGNALS = {
    ist_day_boundary: ["utc", "ist", "midnight"], reversed_included: ["reversed", "status filter"],
    split_double_count: ["split", "allocation", "double"], template_config: ["template"], gateway_outage: ["outage", "rate limit"],
    rounding: ["round", "float", "paise"], retry_duplicates: ["retr", "batch", "twice"], policy_window: ["window", "compliance"],
  };
  const FILLER = new Set(["report", "reports", "payment", "payments", "counted", "service", "dashboard", "branch", "because", "query", "which", "their", "every", "being", "with"]);
  const distinct = (t) => new Set((String(t).toLowerCase().match(/[a-z]{4,}/g) || []).filter((w) => !FILLER.has(w)));
  const verifiedRca = (v.rca?.hypotheses || []).filter((h) => h.verified);
  const verdict = (h) => {
    if (!v.rca) return null;
    const signals = SIGNALS[h.label];
    const match = signals
      ? verifiedRca.find((r) => signals.some((sig) => r.statement.toLowerCase().includes(sig)))
      : verifiedRca.find((r) => { const a = distinct(h.statement); return [...distinct(r.statement)].filter((w) => a.has(w)).length >= 3; });
    return match ? { cls: "ok", text: "confirmed", cite: match.citations[0] } : { cls: "", text: "not supported" };
  };
  const hyps = v.hypotheses.map((h) => {
    const vd = verdict(h);
    return `<div class="hyp ${vd && !vd.cite ? "ruled-out" : ""}"><div>${vd ? `<span class="pill ${vd.cls}">${vd.text}</span> ` : ""}${esc(h.statement)} ${vd?.cite ? citeButton(vd.cite) : ""}<div class="bar"><span style="width:${Math.round(h.probability * 100)}%"></span></div></div><span class="mono small">${vd ? "prior " : ""}${Math.round(h.probability * 100)}%</span></div>`;
  }).join("");
  const correction = can("correct_agent")
    ? `<div class="card"><h3>Correct the agent</h3><div class="row"><select id="corr-label" aria-label="Correct label">${["bug", "config_or_ops", "compliance_restriction", "new_feature", "enhancement", "duplicate"].map((l) => `<option ${l === v.label ? "selected" : ""}>${l}</option>`).join("")}</select>
       <button type="button" id="corr-btn">Record correction</button></div><input id="corr-note" class="note-input" type="text" placeholder="Why? e.g. this list was never built" aria-label="Correction note"><p class="muted small">Saved to the knowledge base and as a regression eval case.</p></div>`
    : "";
  $("#tab-overview").innerHTML = `
    <div class="card"><h3>Classification</h3><div><span class="pill active">${esc(v.label)}</span> confidence ${v.confidence}</div>
      <div class="meter"><span style="width:${Math.round(v.confidence * 100)}%"></span></div><ol class="history">${hist || "<li class='muted'>Not classified yet</li>"}</ol></div>
    <div class="card"><h3>Context sufficiency</h3><div>${Math.round(v.epistemic_confidence * 100)}% · ${v.questions.length} question(s) asked</div>
      <div class="meter"><span style="width:${Math.round(v.epistemic_confidence * 100)}%"></span></div>
      <div class="facts">${facts.map(([k, f]) => `<span class="fact ${f.source.startsWith("requester") ? "" : "tools"}" title="source: ${esc(f.source)}">${f.source.startsWith("requester") ? "" : "⚙ "}${esc(k)}: ${esc(String(f.value).slice(0, 60))}<span class="visually-hidden"> (${f.source.startsWith("requester") ? "from requester" : "filled by tools"})</span></span>`).join("")}
      ${v.missing_slots.map((s) => `<span class="fact missing">${esc(s)}?</span>`).join("")}</div>
      <div class="legend"><span><i style="background:var(--ok)"></i>from requester</span><span><i style="background:var(--accent)"></i>filled by tools / KB</span><span><i style="background:var(--warn)"></i>still unknown</span></div></div>
    <div class="card"><h3>${v.rca ? "Hypotheses: at intake → after evidence" : "Competing hypotheses"}</h3>${hyps || "<p class='muted'>None yet</p>"}${v.rca ? `<button type="button" class="linkish" id="to-evidence">See the evidence →</button>` : ""}</div>
    ${v.duplicate_of ? `<div class="card"><h3>Duplicate of</h3><a href="#cases/${esc(v.duplicate_of)}">${esc(v.duplicate_of)}</a></div>` : ""}
    ${v.subscribers.length ? `<div class="card"><h3>Subscribers</h3>${esc(v.subscribers.join(", "))}</div>` : ""}
    ${correction}`;
  $("#to-evidence")?.addEventListener("click", () => $("#tabbtn-evidence").click());
  const sel = $("#corr-label");
  const btn = $("#corr-btn");
  const syncCorr = () => {
    if (!btn) return;
    const same = sel.value === v.label;
    btn.setAttribute("aria-disabled", String(same));
    btn.title = same ? `Already labelled ${v.label}.` : "";
  };
  sel?.addEventListener("change", syncCorr);
  syncCorr();
  if (btn) btn.addEventListener("click", () => {
    if (btn.getAttribute("aria-disabled") === "true") return toast(`Already labelled ${v.label}. Pick a different label.`);
    const record = () => act("Recording correction", () => api("POST", `/api/cases/${v.id}/corrections`, { label: $("#corr-label").value, note: $("#corr-note").value.trim() || "Corrected in review" }));
    if (v.label === "compliance_restriction") {
      return confirmBox(btn.closest(".card"), { text: "This case was closed because of a compliance rule. Relabelling it doesn't change the rule or reopen any fix. Record the correction anyway?", confirm: "Record correction", run: record });
    }
    record();
  });
}

function renderEvidence() {
  const v = S.view;
  const rca = v.rca;
  const rcaHtml = rca
    ? `<div class="card"><h3>Root cause</h3><p>${esc(rca.summary)}</p><p><b>Expected:</b> ${esc(rca.expected)}<br><b>Actual:</b> ${esc(rca.actual)}</p>
       <ol>${rca.hypotheses.map((h) => `<li>${h.verified ? "" : "<span class='pill bad'>unverified</span> "}${esc(h.statement)} <span class="mono small">${h.confidence}</span>
       ${h.citations.map((c) => `<div>${citeButton(c)}<span class="quote">${esc(c.quote)}</span></div>`).join("")}</li>`).join("")}</ol></div>`
    : v.label === "compliance_restriction" || v.resolution === "policy_explained"
      ? (() => {
        const h = [...v.classification_history].reverse().find((x) => x.label === "compliance_restriction") || {};
        return `<div class="card"><h3>Policy finding</h3><p>${esc(h.rationale || "This behaviour comes from a compliance rule.")}</p>
          ${(h.citations || []).map((c) => `<div>${citeButton(c)}<span class="quote">${esc(c.quote)}</span></div>`).join("")}
          <p><span class="pill ok">not a defect</span> No fix was attempted.</p></div>`;
      })()
      : `<div class="card"><h3>Root cause</h3><p class="muted">No root cause recorded yet.</p></div>`;
  const rejected = v.rejected_claims.length ? `<div class="card"><h3>Rejected claims (${v.rejected_claims.length})</h3><ul>${v.rejected_claims.map((r) => `<li>${esc(r.claim)}: ${esc(r.reason)}</li>`).join("")}</ul></div>` : "";
  const calls = Object.values(v.tool_calls).map((c) => `<tr><td><button type="button" class="cite" data-call="${esc(c.call_id)}">${esc(c.call_id)}</button></td><td>${esc(c.tool)}</td><td>${esc(c.summary)}${/agent_note_flagged/.test(c.summary) ? ` <span class="pill bad">⚠ instruction in log data, ignored</span>` : ""}</td><td class="num">${c.latency_ms}ms</td></tr>`).join("");
  $("#tab-evidence").innerHTML = `${rcaHtml}${rejected}<div class="card"><h3>Tool calls</h3>${calls ? `<div class="tablewrap"><table><tr><th>id</th><th>tool</th><th>result</th><th>time</th></tr>${calls}</table></div>` : "<p class='muted'>No tool calls yet.</p>"}
    ${v.redacted ? "<p class='muted small'>Raw outputs are visible to Eng lead, Compliance and Admin.</p>" : ""}</div>`;
}

function check(pass, text) {
  return `<div class="check ${pass ? "pass" : "fail"}"><span class="mark">${pass ? "✓" : "✕"}</span><span>${esc(text)}</span></div>`;
}

function renderPatch() {
  const v = S.view;
  const attempts = v.attempts.map((a) => {
    const checks = [];
    const baseline = (v.baseline_failures || []).length;
    if (a.repro_before_patch) checks.push(check(!a.repro_before_patch.ok, !a.repro_before_patch.ok ? "Repro test fails before the patch (expected: it captures the bug)" : "Repro test passed before the patch, so it doesn't capture the bug"));
    if (a.policy) checks.push(check(a.policy.allowed, a.policy.allowed ? "Diff policy guard: allowed" : `Policy: ${a.policy.violations.map((x) => x.reason).join("; ")}`));
    if (a.suite) {
      const fresh = (a.new_failures || []).length;
      checks.push(check(!fresh, fresh ? `${fresh} new test failure${fresh === 1 ? "" : "s"} introduced by the patch` : `0 new test failures · ${a.suite.passed.length} pass${baseline ? ` · ${baseline} already failing on main, unchanged (baseline)` : ""}`));
      checks.push(check(a.outcome !== "tests_failed", a.outcome !== "tests_failed" ? "Repro and component tests pass after the patch" : "Repro or component tests still fail after the patch"));
    }
    if (a.oracle) checks.push(check(a.oracle.ok, `Hidden acceptance tests ${a.oracle.ok ? "pass" : "fail"} (${a.oracle.passed.length} of ${a.oracle.passed.length + a.oracle.failed.length + a.oracle.errors.length})`));
    const ok = a.outcome === "verified";
    return `<div class="card"><h3>Attempt ${a.attempt} · <span class="pill ${ok ? "ok" : "bad"}">${esc(a.outcome.replaceAll("_", " "))}</span></h3><p>${esc(a.rationale)}</p>
     ${checks.length ? `<div class="checks">${checks.join("")}</div>` : v.redacted ? "<p class='muted small'>Verification detail is visible to Eng lead, Compliance and Admin.</p>" : ""}
     ${(a.failing_tests || []).map((f) => `<div class="small">✕ ${esc(f.id)}: ${esc(f.message)}</div>`).join("")}
     ${a.diff ? renderDiff(a.diff) : ""}</div>`;
  }).join("");
  const e = v.escalation;
  const packet = e ? `<div class="card"><h3>Escalation packet</h3><p><span class="pill bad">${esc(e.reason.replaceAll("_", " "))}</span> ${esc(e.detail)}</p>
     ${e.revised_hypothesis ? `<p><b>Revised hypothesis.</b> ${esc(e.revised_hypothesis.revised_hypothesis)}</p><p><b>Disproven assumptions</b></p><ul>${e.revised_hypothesis.disproven_assumptions.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
     <p><b>Recommended next step.</b> ${esc(e.revised_hypothesis.recommended_next_step)}</p>${e.revised_hypothesis.requires_protected_change ? `<p><span class="pill wait">needs a protected change</span> ${esc(e.revised_hypothesis.protected_paths.join(", "))}</p>` : ""}` : ""}
     <p class="small muted">${e.evidence.length} evidence items · ${e.attempts.length} attempts · worktrees cleaned</p><pre>${esc(e.reproduction)}</pre></div>` : "";
  $("#tab-patch").innerHTML = packet + (attempts || "<p class='muted'>No fix attempts on this case.</p>");
}

function renderPrd() {
  const v = S.view;
  const prd = v.prd;
  if (!prd) {
    $("#tab-prd").innerHTML = "<p class='muted'>No PRD on this case.</p>";
    return;
  }
  const c = prd.content;
  const list = (xs) => `<ul>${xs.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
  const decisions = prd.decisions.map((d) => {
    const locked = v.decisions.some((x) => x.decision_id === d.decision_id && !x.superseded);
    return `<tr><td class="mono">${esc(d.decision_id)}</td><td><span class="pill ${d.authority === "regulatory" ? "bad" : ""}">${esc(d.authority)}</span></td><td>${esc(d.text)}<div class="mono small muted">${esc(d.subject)}.${esc(d.attribute)} ${esc(d.op)} ${esc(d.value)} · ${esc(d.scope_accounts)}${d.supersedes ? ` · supersedes ${esc(d.supersedes)}` : ""}</div></td><td>${locked ? "locked" : "draft"}</td></tr>`;
  }).join("");
  const ticketRows = Object.values(v.tickets).map((t) => {
    const select = can("update_ticket")
      ? `<select data-ticket="${esc(t.key)}" aria-label="Status of ${esc(t.key)}">${["open", "in_progress", "blocked", "done"].map((s) => `<option ${s === t.status ? "selected" : ""}>${s}</option>`).join("")}</select>`
      : `<span class="pill ${t.status === "blocked" ? "bad" : t.status === "done" ? "ok" : ""}">${esc(t.status)}</span>`;
    return `<tr><td class="mono">${esc(t.key)}</td><td>${esc(t.title)}${t.blocker_reason ? `<div class="small muted">${esc(t.blocker_reason)}</div>` : ""}${t.depends_on?.length ? `<div class="small muted">after ${esc(t.depends_on.join(", "))}</div>` : ""}</td><td>${select}</td></tr>`;
  }).join("");
  const versions = v.prd_versions.map((x) => `v${x.version} ${x.status}${x.change ? ` (${x.change})` : ""}`).join(" · ");
  $("#tab-prd").innerHTML = `
    <div class="card"><h3>PRD v${prd.version} · ${esc(prd.status)}</h3><p><b>${esc(c.title)}</b></p><p class="small muted">${esc(versions)}</p>
      <p><b>Problem.</b> ${esc(c.problem)}</p><p><b>Impact.</b> ${esc(c.business_impact)}</p></div>
    <div class="card"><h3>Alternatives</h3>${c.alternatives.map((a) => `<p><b>${esc(a.name)}</b> <span class="pill">${esc(a.effort)}</span><br>${esc(a.summary)}</p><div class="small">Pros: ${esc(a.pros.join("; "))}<br>Cons: ${esc(a.cons.join("; "))}<br>Risks: ${esc(a.risks.join("; "))}</div><hr>`).join("")}
      <p><b>Recommendation.</b> ${esc(c.recommendation)}</p></div>
    <div class="card"><h3>Requirements</h3><ul>${c.requirements.map((r) => `<li><b>${esc(r.id)}</b> ${esc(r.text)}</li>`).join("")}</ul></div>
    <div class="card"><h3>Decision ledger</h3><div class="tablewrap" role="region" tabindex="0" aria-label="Decision ledger"><table><thead><tr><th scope="col">id</th><th scope="col">authority</th><th scope="col">decision</th><th scope="col">state</th></tr></thead>${decisions || "<tr><td colspan=4 class='muted'>No binding decisions</td></tr>"}</table></div></div>
    <div class="card"><h3>Acceptance criteria & metrics</h3>${list(c.acceptance_criteria)}${list(c.success_metrics)}</div>
    <div class="card"><h3>Edge cases & open questions</h3>${list(c.edge_cases)}${list(c.open_questions)}</div>
    <div class="card"><h3>Tickets</h3>${ticketRows ? `<div class="tablewrap" role="region" tabindex="0" aria-label="Tickets"><table><thead><tr><th scope="col">Key</th><th scope="col">Ticket</th><th scope="col">Status</th></tr></thead><tbody>${ticketRows}</tbody></table></div>` : "<p class='muted'>Created after PRD approval.</p>"}</div>`;
  document.querySelectorAll("select[data-ticket]").forEach((sel) =>
    sel.addEventListener("change", () => act("Updating ticket", () => api("PATCH", `/api/cases/${v.id}/tickets/${sel.dataset.ticket}`, { status: sel.value }))),
  );
}

// ---------------------------------------------------------------- composer
async function send(text) {
  if (!text.trim() || !S.caseId || S.busy) return;
  $("#composer-text").value = "";
  // Optimistic bubble; removed when the server echoes the message over SSE.
  S.group = null;
  const pending = li(`<time>${hhmm(S.now)}</time><div class="bubble"><div class="who">${esc(ACTORS[S.role])} · ${esc(ROLE_NAMES[S.role])}</div><p>${esc(text)}</p></div>`, "pending mine");
  pending.dataset.text = text;
  $("#timeline").scrollTop = $("#timeline").scrollHeight;
  $("#chips").innerHTML = "";
  await act("Thinking", () => api("POST", `/api/cases/${encodeURIComponent(S.caseId)}/messages`, { text }));
  if (pending.isConnected) pending.remove();
}

async function startCase(text, role) {
  if (role && role !== S.role) setRole(role);
  await act("Starting", async () => {
    const view = await api("POST", "/api/cases", { text });
    location.hash = `cases/${view.id}`;
  });
}

function updateControls() {
  const adv = $("#advance");
  if (!S.perms.advance_clock) return;
  const ok = can("advance_clock");
  adv.setAttribute("aria-disabled", String(!ok));
  adv.title = ok ? "Advance the scenario clock by 24 hours" : permReason("advance_clock", "move the scenario clock");
}

function setRole(role) {
  S.role = role;
  $("#role").value = role;
  $("#start-role").textContent = `${ROLE_NAMES[role]} (${ACTORS[role]})`;
  store.set("opspilot.role", role);
  updateControls();
}

// ---------------------------------------------------------------- inbox
async function loadInbox() {
  let notes;
  try {
    notes = await api("GET", `/api/notifications?role=${S.role}&limit=40`);
  } catch {
    return;
  }
  notes = notes.filter((n) => n.recipient_role === S.role || (n.recipient_role === "requester" && n.recipient_id === ACTORS[S.role]) || S.role === "admin");
  const seen = store.get(`opspilot.seen.${S.role}`, 0);
  const unread = notes.filter((n) => n.rowid > seen).length;
  const count = $("#inbox-count");
  count.hidden = !unread;
  count.textContent = unread;
  $("#inbox-role").textContent = `${ROLE_NAMES[S.role]} · ${ACTORS[S.role]}`;
  $("#inbox-list").innerHTML = notes.length
    ? notes.map((n) => `<a class="note ${n.rowid > seen ? "unread" : ""}" href="#cases/${esc(n.case_id)}"><span class="meta">${esc(n.case_id)} · ${esc(n.kind.replaceAll("_", " "))} · ${esc(istDate(n.at))}</span><span>${esc(n.text)}</span></a>`).join("")
    : "<p class='muted small'>Nothing for this role yet.</p>";
  S.inboxMax = notes.reduce((m, n) => Math.max(m, n.rowid), seen);
  // Live toast for items that arrived since the last check (not on first load or after a role switch).
  const key = `toast.${S.role}`;
  const newest = notes[0];
  if (S[key] !== undefined && newest && newest.rowid > S[key] && newest.case_id !== S.caseId) {
    toast(`${ROLE_NAMES[S.role]} inbox: ${newest.text}`, { label: "Open", run: () => (location.hash = `cases/${newest.case_id}`) });
  }
  S[key] = notes.reduce((m, n) => Math.max(m, n.rowid), S[key] || 0);
}

// ---------------------------------------------------------------- demo checklist
const DEMO = [
  { name: "Ambiguous bug fixed and verified", done: (c) => c.some((x) => x.label === "bug" && ["awaiting_pr_approval", "pr_open", "awaiting_validation", "closed"].includes(x.status) && x.resolution !== "duplicate"),
    hint: "As Ops rep, start Scenario 1 and answer the date question.", start: 0 },
  { name: "Human approves, merges, requester validates", done: (c) => c.some((x) => x.resolution === "fixed_and_validated"),
    hint: "Switch to Eng lead: Approve & open PR, then Merge. Switch back to Ops rep and confirm." },
  { name: "Ambiguous requirement becomes a PRD", done: (c) => c.some((x) => ["new_feature", "enhancement"].includes(x.label) && x.prd_status),
    hint: "As PM, start Scenario 2 and answer where agents lose time.", start: 1 },
  { name: "Wrong first classification is corrected by evidence", done: (c) => c.some((x) => x.reclassified && x.label === "compliance_restriction"),
    hint: "As Ops rep, start Scenario 3. Point at the bug → compliance badge and its file:line.", start: 2 },
  { name: "Conflicting stakeholder is caught", done: (c) => c.some((x) => x.conflicts_total > 0),
    hint: "Approve the PRD as PM, then start Scenario 4. Resolve it as Compliance.", start: 3 },
  { name: "Failed fix escalates safely", done: (c) => c.some((x) => x.escalation_reason === "attempts_exhausted"),
    hint: "As Eng lead, start Scenario 5 and open Patch & tests to show the escalation packet.", start: 4 },
  { name: "Ownership: stale work gets chased", done: () => S.nudgesSent > 0,
    hint: "Leave an approval pending, click +24h, then Run watchdog. Show the Ops board." },
  { name: "The agent learns from a correction", done: (c) => c.some((x) => x.corrections > 0),
    hint: "As PM, open any case → Overview → Correct the agent." },
];

function renderDemo(cases) {
  const results = DEMO.map((item) => item.done(cases));
  const done = results.filter(Boolean).length;
  $("#demo-progress").textContent = `${done}/${DEMO.length}`;
  $("#demo-count").textContent = `${done} of ${DEMO.length} shown`;
  $("#demo-meter").style.width = `${Math.round((done / DEMO.length) * 100)}%`;
  const nextIndex = results.indexOf(false);
  $("#demo-list").innerHTML = DEMO.map((item, i) => `<li class="demo-item ${results[i] ? "done" : ""} ${i === nextIndex ? "next-up" : ""}">
      <span class="tick" aria-hidden="true">${results[i] ? "✓" : i + 1}</span><span class="name">${esc(item.name)}<span class="visually-hidden">${results[i] ? " (done)" : ""}</span></span>
      ${results[i] ? "" : `<span class="hint">${esc(item.hint)}</span>`}
      ${!results[i] && item.start !== undefined ? `<button type="button" class="go" data-sample="${item.start}">Start this scenario</button>` : ""}</li>`).join("");
}

// ---------------------------------------------------------------- ops & evals
function table(rows, cols, rowClass) {
  if (!rows.length) return "<p class='muted small'>Nothing here.</p>";
  return `<div class="tablewrap" role="region" tabindex="0" aria-label="${esc(cols.map(([h]) => h).join(", "))} table"><table><thead><tr>${cols.map(([h]) => `<th scope="col">${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr class="${rowClass ? rowClass(r) : ""}">${cols.map(([, f, cls]) => `<td class="${cls || ""}">${f(r)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}

function kpi(value, label, tone = "") {
  return `<div class="metric ${tone}"><div class="v">${esc(value)}</div><div class="k">${esc(label)}</div></div>`;
}

async function renderOps() {
  const [ops, notes] = await Promise.all([api("GET", "/api/ops"), api("GET", "/api/notifications")]);
  $("#ops-meta").textContent = `Scenario time ${istDate(ops.now)} IST · SLA ${ops.sla_hours}h`;
  const overdue = ops.approvals.filter((a) => a.age_hours >= ops.sla_hours).length;
  const blocked = ops.tickets.filter((t) => t.status === "blocked").length;
  const openConflicts = ops.conflicts.filter((c) => c.status === "open").length;
  $("#ops-kpis").innerHTML = kpi(ops.approvals.length, "Pending approvals", ops.approvals.length ? "warn" : "") + kpi(overdue, `Past the ${ops.sla_hours}h SLA`, overdue ? "alert" : "pass")
    + kpi(blocked, "Blocked tickets", blocked ? "alert" : "") + kpi(openConflicts, "Open conflicts", openConflicts ? "alert" : "")
    + kpi(ops.escalations.length, "Escalations", ops.escalations.length ? "warn" : "") + kpi(notes.filter((n) => n.kind === "nudge").length, "Nudges sent");
  const link = (id) => `<a href="#cases/${esc(id)}">${esc(id)}</a>`;
  $("#ops-approvals").innerHTML = table(ops.approvals, [["case", (r) => link(r.case_id)], ["needs", (r) => esc(ROLE_NAMES[r.required_role])], ["what", (r) => esc(r.summary)], ["waiting", (r) => `${r.age_hours}h${r.age_hours >= ops.sla_hours ? ' <span class="pill bad">overdue</span>' : ""}`, "num"], ["reminders", (r) => r.nudges, "num"]],
    (r) => (r.age_hours >= ops.sla_hours ? "overdue" : ""));
  $("#ops-escalations").innerHTML = table(ops.escalations, [["case", (r) => link(r.case_id)], ["reason", (r) => esc((r.reason || "").replaceAll("_", " "))], ["owner", (r) => (r.owner ? esc(r.owner) : '<span class="pill wait">unassigned</span>')], ["since", (r) => esc(istDate(r.since))]]);
  $("#ops-tickets").innerHTML = table(ops.tickets, [["key", (r) => esc(r.key), "num"], ["case", (r) => link(r.case_id)], ["title", (r) => esc(r.title)], ["status", (r) => `<span class="pill ${r.status === "blocked" ? "bad" : r.status === "done" ? "ok" : ""}">${esc(r.status)}</span>`], ["nudges", (r) => r.nudges, "num"]]);
  $("#ops-conflicts").innerHTML = table(ops.conflicts, [["id", (r) => esc(r.conflict_id), "num"], ["case", (r) => link(r.case_id)], ["tier", (r) => `<span class="pill ${r.tier === "regulatory" ? "bad" : ""}">${esc(r.tier)}</span>`], ["field", (r) => esc(r.field_path)], ["status", (r) => esc(r.status.replaceAll("_", " "))]]);
  $("#ops-notifications").innerHTML = table(notes, [["when", (r) => esc(istDate(r.at))], ["case", (r) => link(r.case_id)], ["to", (r) => esc(r.recipient_role + (r.recipient_id ? " " + r.recipient_id : ""))], ["kind", (r) => `<span class="pill ${r.kind === "nudge" ? "wait" : ""}">${esc(r.kind.replaceAll("_", " "))}</span>`], ["message", (r) => esc(r.text)]]);
}

async function renderEvals() {
  const data = await api("GET", "/api/evals/latest");
  $("#eval-run").disabled = data.running || !can("run_evals");
  $("#eval-why").hidden = can("run_evals");
  $("#eval-why").textContent = can("run_evals") ? "" : `Running evals requires ${S.perms.run_evals.join(" or ")}.`;
  const r = data.report;
  if (!r) {
    $("#eval-meta").textContent = data.running ? "Running…" : "No eval report yet. Run the suite.";
    return;
  }
  $("#eval-meta").textContent = `${data.running ? "Running a new suite… " : ""}Run ${r.run_id} · ${r.llm_mode === "scripted" ? "offline model" : `Claude ${r.llm_mode}`} · ${r.passed}/${r.total} cases passed · ${r.duration_s}s`;
  $("#eval-metrics").innerHTML = Object.values(r.metrics).map((m) => {
    const label = m.label;
    const value = m.value == null ? "n/a" : label.includes("latency") ? `${m.value}s` : label.includes("cost") ? `$${m.value}` : `${Math.round(m.value * 100)}%`;
    const tone = m.target == null || m.value == null ? "" : m.value >= m.target ? "pass" : "fail";
    return `<div class="metric ${tone}"><div class="v">${esc(value)}</div><div class="k">${esc(label)}${m.target != null ? ` · target ${Math.round(m.target * 100)}%` : ""} · n=${m.n}</div></div>`;
  }).join("");
  const cats = {};
  for (const c of r.cases) {
    cats[c.category] = cats[c.category] || { pass: 0, total: 0 };
    cats[c.category].total += 1;
    cats[c.category].pass += c.passed ? 1 : 0;
  }
  $("#eval-categories").innerHTML = Object.entries(cats).map(([k, c]) => `<div class="cat"><span>${esc(k.replaceAll("_", " "))}</span><span class="mono ${c.pass === c.total ? "" : "muted"}">${c.pass}/${c.total}</span></div>`).join("");
  $("#eval-cases").innerHTML = table(r.cases, [["case", (c) => esc(c.id), "num"], ["category", (c) => esc(c.category.replaceAll("_", " "))], ["result", (c) => `<span class="pill ${c.passed ? "ok" : "bad"}">${c.passed ? "pass" : "fail"}</span>`], ["checks", (c) => esc(c.failures.join("; ") || "all checks passed")], ["s", (c) => c.duration_s, "num"]]);
}

// ---------------------------------------------------------------- wiring
function toggleDrawer(id, button) {
  for (const other of ["chaos", "inbox", "demo"]) {
    if (other !== id) {
      $(`#${other}`).hidden = true;
      $(`#${other}-toggle`).setAttribute("aria-expanded", "false");
    }
  }
  const d = $(`#${id}`);
  const closing = !d.hidden;
  if (closing && d.contains(document.activeElement)) button.focus();
  d.hidden = closing;
  button.setAttribute("aria-expanded", String(!closing));
  if (!closing) setTimeout(() => d.querySelector("button, input, select, a[href]")?.focus(), 0);
  return !closing;
}

function wire() {
  $("#role").addEventListener("change", (e) => {
    setRole(e.target.value);
    if (S.caseId) connectStream();
    refresh();
    loadInbox();
    route();
  });
  $("#new-case").addEventListener("click", () => (location.hash = "cases"));
  $("#start-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = $("#start-text").value.trim();
    if (text) startCase(text);
    $("#start-text").value = "";
  });
  $("#composer").addEventListener("submit", (e) => {
    e.preventDefault();
    send($("#composer-text").value);
  });
  $("#composer-text").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send($("#composer-text").value);
    }
  });
  const samples = $("#samples");
  for (const [label, role, text, watch, special] of SAMPLES) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "sample";
    b.innerHTML = `<span class="head"><b>${esc(label)}</b><span class="rolechip">${esc(ROLE_NAMES[role])}</span></span><span class="q">“${esc(text)}”</span><span class="watch">${esc(watch)}</span>`;
    b.addEventListener("click", () => (special === "contradict" ? $("#chaos-contradict").click() : startCase(text, role)));
    samples.appendChild(b);
  }
  document.querySelectorAll(".tabs button").forEach((b) =>
    b.addEventListener("click", () => {
      S.tab = b.dataset.tab;
      document.querySelectorAll(".tabs button").forEach((x) => { x.setAttribute("aria-selected", String(x === b)); x.tabIndex = x === b ? 0 : -1; });
      document.querySelectorAll(".tab").forEach((t) => (t.hidden = t.id !== `tab-${S.tab}`));
    }),
  );
  $(".tabs").addEventListener("keydown", (e) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
    e.preventDefault();
    const tabs = [...document.querySelectorAll(".tabs button")];
    let i = tabs.indexOf(document.activeElement);
    i = e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : (i + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
    tabs[i].focus();
    tabs[i].click();
  });
  S.showSteps = store.get("opspilot.showSteps", false);
  $("#show-steps").checked = S.showSteps;
  $("#show-steps").addEventListener("change", (e) => {
    S.showSteps = e.target.checked;
    store.set("opspilot.showSteps", S.showSteps);
    document.querySelectorAll("details.work").forEach((d) => (d.open = S.showSteps));
  });
  document.addEventListener("click", (e) => {
    const cite = e.target.closest(".cite[data-call]");
    if (cite) {
      e.preventDefault();
      jumpToCall(cite.dataset.call);
    }
  });
  $("#advance").addEventListener("click", () => {
    if ($("#advance").getAttribute("aria-disabled") === "true") return toast($("#advance").title);
    advanceClock();
  });
  const advanceClock = () => act("Advancing clock", async () => {
    await api("POST", "/api/clock/advance", { hours: 24 });
    await loadMeta();
    toast("Clock moved forward 24h. Run the watchdog to send follow-ups.");
  });
  $("#watchdog").addEventListener("click", () => act("Running watchdog", async () => {
    const r = await api("POST", "/api/watchdog/run");
    toast(r.actions.length ? `Watchdog sent ${r.actions.length} follow-up${r.actions.length === 1 ? "" : "s"}. See who was reminded on the Ops board.` : "Watchdog ran: nothing is overdue.",
      r.actions.length ? { label: "Ops board", run: () => (location.hash = "ops") } : null);
    if (!$("#view-ops").hidden) renderOps();
  }));
  $("#chaos-toggle").addEventListener("click", (e) => toggleDrawer("chaos", e.currentTarget));
  $("#inbox-toggle").addEventListener("click", async (e) => {
    const open = toggleDrawer("inbox", e.currentTarget);
    await loadInbox();
    if (open && S.inboxMax) {
      store.set(`opspilot.seen.${S.role}`, S.inboxMax);
      $("#inbox-count").hidden = true;
    }
  });
  $("#inbox-list").addEventListener("click", (e) => {
    if (e.target.closest("a")) toggleDrawer("inbox", $("#inbox-toggle"));
  });
  $("#chaos-apply").addEventListener("click", async () => {
    try {
      const r = await api("POST", "/api/chaos", { pytest_failure: $("#chaos-pytest").checked, tool_timeout: $("#chaos-timeout").checked ? "search_logs" : null });
      $("#chaos-status").textContent = Object.keys(r.chaos).length ? `Active faults: ${Object.keys(r.chaos).join(", ")}` : "No faults active.";
    } catch (err) {
      $("#chaos-status").textContent = err.message;
    }
  });
  $("#chaos-contradict").addEventListener("click", async () => {
    const cases = await api("GET", "/api/cases");
    const target = cases.find((c) => ["in_delivery", "awaiting_prd_approval"].includes(c.status));
    if (!target) return toast("No active PRD to contradict. Run scenario 2 and approve the PRD first.");
    if (!$("#chaos").hidden) toggleDrawer("chaos", $("#chaos-toggle"));
    location.hash = `cases/${target.id}`;
    await act("Sending contradiction", () => api("POST", `/api/cases/${target.id}/messages`, { text: "Allow calls until 9 PM for VIP accounts." }, { role: "ops_rep", id: "raj.opshead" }));
  });
  $("#eval-run").addEventListener("click", async () => {
    try {
      await api("POST", "/api/evals/run");
      toast("Running the eval suite (24 cases, about 15 s)…");
      $("#view-evals").classList.add("stale");
      const poll = setInterval(async () => {
        const d = await api("GET", "/api/evals/latest");
        if (!d.running) {
          clearInterval(poll);
          $("#view-evals").classList.remove("stale");
          renderEvals();
        }
      }, 2000);
      renderEvals();
    } catch (err) {
      toast(err.message);
    }
  });
  // Theme
  const applyTheme = (t) => {
    if (t === "system") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", t);
    store.set("opspilot.theme", t);
  };
  $("#theme").value = store.get("opspilot.theme", "system");
  applyTheme($("#theme").value);
  $("#theme").addEventListener("change", (e) => applyTheme(e.target.value));
  // Search & filter
  let searchTimer;
  $("#search").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(renderCases, 120); });
  $("#mine").addEventListener("change", renderCases);
  // Demo checklist
  $("#demo-toggle").addEventListener("click", (e) => { toggleDrawer("demo", e.currentTarget); renderCases(); });
  $("#demo-list").addEventListener("click", (e) => {
    const go = e.target.closest("button[data-sample]");
    if (!go) return;
    const [, role, text, , special] = SAMPLES[+go.dataset.sample];
    toggleDrawer("demo", $("#demo-toggle"));
    if (special === "contradict") $("#chaos-contradict").click();
    else startCase(text, role);
  });
  // Help overlay
  const help = (open) => {
    $("#help").hidden = !open;
    document.querySelectorAll("body > :not(#help):not(script)").forEach((n) => (n.inert = open));
    if (open) {
      help.opener = document.activeElement;
      $("#help-close").focus();
    } else {
      help.opener?.focus?.();
    }
  };
  $("#kbd-toggle").checked = store.get("opspilot.shortcuts", true);
  $("#kbd-toggle").addEventListener("change", (e) => store.set("opspilot.shortcuts", e.target.checked));
  $("#help-toggle").addEventListener("click", () => help(true));
  $("#help-close").addEventListener("click", () => help(false));
  $("#help").addEventListener("click", (e) => { if (e.target.id === "help") help(false); });
  // Start form: Enter submits
  $("#start-text").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#start-form").requestSubmit(); }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (!$("#help").hidden) return help(false);
      for (const id of ["chaos", "inbox", "demo"]) if (!$(`#${id}`).hidden) toggleDrawer(id, $(`#${id}-toggle`));
      return;
    }
    const typing = e.target.closest("input, textarea, select, [contenteditable]");
    if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
    if (!store.get("opspilot.shortcuts", true) && e.key !== "?") return;
    const roles = ["ops_rep", "pm", "eng_lead", "compliance", "admin"];
    const shifted = { "!": 0, "@": 1, "#": 2, "$": 3, "%": 4 };
    if (e.shiftKey && e.key in shifted) {
      e.preventDefault();
      setRole(roles[shifted[e.key]]);
      $("#role").dispatchEvent(new Event("change"));
      return toast(`Acting as ${ROLE_NAMES[S.role]}`);
    }
    const key = e.key.toLowerCase();
    if (key === "?") return help(true);
    if (key === "/") { e.preventDefault(); location.hash = location.hash.startsWith("#cases") ? location.hash : "#cases"; return $("#search").focus(); }
    if (key === "n") { e.preventDefault(); location.hash = "cases"; return setTimeout(() => $("#start-text").focus(), 50); }
    if (key === "r" && S.caseId) { e.preventDefault(); return $("#composer-text").focus(); }
    if (key === "d") return $("#demo-toggle").click();
    if (key === "i") return $("#inbox-toggle").click();
    if ((key === "j" || key === "k") && S.visibleIds?.length) {
      const i = S.visibleIds.indexOf(S.caseId);
      const next = key === "j" ? Math.min(S.visibleIds.length - 1, i + 1) : Math.max(0, i === -1 ? 0 : i - 1);
      location.hash = `cases/${S.visibleIds[next]}`;
      return;
    }
    if (["1", "2", "3", "4"].includes(key) && S.caseId) document.querySelectorAll(".tabs button")[+key - 1].click();
  });
  window.addEventListener("hashchange", route);
}

(async function init() {
  wire();
  setRole(store.get("opspilot.role", "ops_rep"));
  await loadMeta();
  await renderCases();
  route();
  loadInbox();
  setInterval(() => { loadMeta(); loadInbox(); }, 15000);
})();
