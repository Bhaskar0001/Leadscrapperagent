/* Lead Engine — 4-Agent Dashboard Frontend Logic */

// Works whether served at http://127.0.0.1:8765 OR double-clicked directly via file://
const API_BASE = window.location.protocol === "file:" ? "http://127.0.0.1:8765" : "";

const state = {
  config: null,
  activeTab: "overview",
  selectedStates: new Set(["UP", "UK", "HP", "HR", "PB"]),
  selectedCities: new Set(),
  selectedCategories: new Set(["school", "coaching"]),
  pagers: { schools: 0, business: 0, trash: 0 },
  pageSize: 30,
  pollTimer: null,
  currentDrawerLead: null,
  debounceTimers: {},
};

const TAB_META = {
  overview: ["Overview", "Real-time 4-agent lead discovery, validation & pitch dashboard"],
  schools: ["Schools — Labs, Robotics & ERP", "Always separated track with Board, Computer/Science/Robotics Lab, Curriculum & ERP signals"],
  business: ["Coaching & Small Businesses", "Offline coaching, gyms, clinics, factories, offices, salons, retail & hotels needing attendance/management software"],
  pipeline: ["Run 5 Agents", "Additive runs in UP, UK, HP, Haryana & Punjab (never deletes old data) + Daily Auto-Hunt"],
  import: ["Import CSV / Add Lead", "Upload raw CSVs from any source or add a single lead — Agents 2–5 clean & pitch it"],
  trash: ["Trash & Duplicates", "Leads killed by Agent 2 (dummy names/phones, duplicates, no valid contact)"],
  compliance: ["Outcomes, Calibration & Compliance", "Track real replies/deals, fit calibrated scoring (30+ outcomes/track) & manage NCPR/DND suppression list"],
  backups: ["Backups & Data-Only Exports", "Safe additive storage, auto-snapshots before every scrape, JSON/DB/CSV download & restore"],
  settings: ["Settings & Optional API Keys", "100% free open-source by default — add optional free-tier AI/search keys or phone-access password"],
};

function esc(val) {
  return String(val ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function toast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { el.hidden = true; }, 3200);
}

async function api(url, opts = {}) {
  const fullUrl = url.startsWith("http") ? url : `${API_BASE}${url}`;
  const res = await fetch(fullUrl, opts);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      detail = data.detail || detail;
    } catch {}
    throw new Error(detail);
  }
  return res.json();
}

function switchTab(tab) {
  state.activeTab = tab;
  document.querySelectorAll(".nav-item").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.tab === tab);
  });
  document.querySelectorAll(".tab-panel").forEach(p => {
    p.classList.toggle("active", p.id === `tab-${tab}`);
  });
  const [title, sub] = TAB_META[tab] || [tab, ""];
  document.getElementById("pageTitle").textContent = title;
  document.getElementById("pageSubtitle").textContent = sub;

  if (tab === "schools") loadLeads("schools", state.pagers.schools);
  if (tab === "business") loadLeads("business", state.pagers.business);
  if (tab === "trash") loadLeads("trash", state.pagers.trash);
  if (tab === "pipeline") { loadRuns(); loadLogs(); loadSchedule(); }
  if (tab === "compliance") loadCompliance();
  if (tab === "backups") loadBackups();
  if (tab === "settings") loadSettings();
  if (tab === "overview") loadOverview();
}

document.querySelectorAll(".nav-item").forEach(btn => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

/* ── Config & Pipeline Chip Selectors ───────────────────────────── */

async function loadConfig() {
  state.config = await api("/api/config");
  renderRunSelectors();
  document.getElementById("keyHintGoogle").textContent = state.config.has_google_places_key ? "(connected ✓)" : "(not set)";
  document.getElementById("keyHintSerper").textContent = state.config.has_serper_key ? "(connected ✓)" : "(not set)";
  const engEl = document.getElementById("v2EngineStrip");
  if (engEl && state.config.engines) {
    const labels = [
      ["ddgs", "ddgs"],
      ["phonenumbers", "libphonenumber"],
      ["email_validator", "email-validator"],
      ["disposable_domains", "disposable-list"],
      ["rapidfuzz", "RapidFuzz"],
      ["jellyfish", "jellyfish"],
      ["scrapy", "Scrapy"],
      ["trafilatura", "trafilatura"],
      ["extruct", "extruct"],
      ["pdfplumber", "pdfplumber"],
      ["python_whois", "whois"],
      ["scikit_learn", "scikit-learn"],
      ["ollama", "Ollama"],
      ["reportlab", "ReportLab"],
      ["datasette", "Datasette"],
      ["playwright", "Playwright"],
    ];
    engEl.innerHTML = labels.map(([k, lbl]) =>
      `<span class="${state.config.engines[k] ? "done" : ""}">${state.config.engines[k] ? "✓" : "○"} ${lbl}</span>`
    ).join("");
  }
}

function renderRunSelectors() {
  if (!state.config) return;
  const stEl = document.getElementById("runStateChips");
  stEl.innerHTML = Object.entries(state.config.states).map(([code, info]) => {
    const sel = state.selectedStates.has(code) ? "selected" : "";
    return `<span class="chip ${sel}" onclick="toggleStateChip('${code}')">${code} · ${esc(info.name)}</span>`;
  }).join("");

  const cityEl = document.getElementById("runCityChips");
  const cityChips = [];
  for (const code of state.selectedStates) {
    const info = state.config.states[code];
    if (!info) continue;
    for (const city of Object.keys(info.cities)) {
      const sel = state.selectedCities.has(city) ? "selected" : "";
      cityChips.push(`<span class="chip ${sel}" onclick="toggleCityChip('${esc(city)}')">${esc(city)} <small>(${code})</small></span>`);
    }
  }
  cityEl.innerHTML = cityChips.join("") || `<span class="muted small">Select at least one state above.</span>`;

  const catEl = document.getElementById("runCategoryChips");
  catEl.innerHTML = Object.entries(state.config.categories).map(([key, info]) => {
    const sel = state.selectedCategories.has(key) ? "selected" : "";
    return `<span class="chip ${sel}" onclick="toggleCatChip('${key}')">${esc(info.label)}</span>`;
  }).join("");
}

function toggleStateChip(code) {
  if (state.selectedStates.has(code)) {
    state.selectedStates.delete(code);
    // Clear cities belonging to removed state
    const removed = Object.keys(state.config.states[code]?.cities || {});
    removed.forEach(c => state.selectedCities.delete(c));
  } else {
    state.selectedStates.add(code);
  }
  renderRunSelectors();
}

function toggleCityChip(city) {
  if (state.selectedCities.has(city)) state.selectedCities.delete(city);
  else state.selectedCities.add(city);
  renderRunSelectors();
}

function toggleCatChip(cat) {
  if (state.selectedCategories.has(cat)) state.selectedCategories.delete(cat);
  else state.selectedCategories.add(cat);
  renderRunSelectors();
}

/* ── Overview ───────────────────────────────────────────────────── */

async function loadOverview() {
  const data = await api("/api/overview");
  document.getElementById("kpiClean").textContent = data.clean;
  document.getElementById("kpiHot").textContent = data.hot;
  document.getElementById("kpiValid").textContent = data.valid;
  document.getElementById("kpiPartial").textContent = data.partial;
  document.getElementById("kpiSchools").textContent = data.schools.clean;
  document.getElementById("kpiSchoolsNoRob").textContent = data.schools.no_robotics;
  document.getElementById("kpiSchoolsNoErp").textContent = data.schools.no_erp;
  document.getElementById("kpiBiz").textContent = data.business.clean;
  document.getElementById("kpiOfflineCoach").textContent = data.business.offline_coaching;
  document.getElementById("kpiBizHot").textContent = data.business.hot;
  document.getElementById("kpiMobiles").textContent = data.valid_mobiles;
  document.getElementById("kpiEmails").textContent = data.valid_emails;
  const dmEl = document.getElementById("kpiDm");
  if (dmEl) dmEl.textContent = data.decision_makers || 0;
  document.getElementById("kpiTrash").textContent = data.trash;

  document.getElementById("navSchoolsCount").textContent = data.schools.clean;
  document.getElementById("navBizCount").textContent = data.business.clean;
  document.getElementById("navTrashCount").textContent = data.trash;

  // State coverage bars
  const maxTotal = Math.max(1, ...Object.values(data.by_state).map(v => v.total));
  const barsEl = document.getElementById("stateBars");
  barsEl.innerHTML = Object.entries(data.by_state).map(([st, v]) => {
    const sName = state.config?.states[st]?.name || st;
    const sw = (v.school / maxTotal) * 100;
    const bw = (v.business / maxTotal) * 100;
    return `
      <div class="state-row">
        <div><strong>${st}</strong> <span class="muted small">${esc(sName)}</span></div>
        <div class="bar-bg" title="Schools: ${v.school} | Coaching/Biz: ${v.business}">
          <div class="bar-school" style="width:${sw}%"></div>
          <div class="bar-biz" style="width:${bw}%"></div>
        </div>
        <div style="text-align:right;font-weight:700">${v.total}</div>
      </div>`;
  }).join("") + `
    <div class="muted small" style="display:flex;gap:14px;margin-top:6px">
      <span><span style="display:inline-block;width:9px;height:9px;background:#4f46e5;border-radius:2px"></span> Schools</span>
      <span><span style="display:inline-block;width:9px;height:9px;background:#059669;border-radius:2px"></span> Coaching & Biz</span>
    </div>`;

  // Active run banner
  const active = data.active_run;
  const livePill = document.getElementById("liveRunBanner");
  const navDot = document.getElementById("navRunDot");
  if (active) {
    livePill.hidden = false;
    navDot.hidden = false;
    document.getElementById("liveRunText").textContent = `Running ${active.current_agent} (${active.progress_pct}%)`;
    ensurePolling();
  } else {
    livePill.hidden = true;
    navDot.hidden = true;
  }
}

/* ── Leads Tables (Schools Separate / Business / Trash) ─────────── */

function debouncedLoad(view) {
  clearTimeout(state.debounceTimers[view]);
  state.debounceTimers[view] = setTimeout(() => loadLeads(view, 0), 260);
}

function tierBadge(tier, score) {
  const cls = tier === "HOT" ? "tag-hot" : tier === "WARM" ? "tag-warm" : tier === "TRASH" ? "tag-trash" : "tag-cold";
  return `<span class="tag ${cls}">${tier} · ${score}</span>`;
}

function valBadge(v) {
  const cls = v === "VALID" ? "tag-valid" : v === "PARTIAL" ? "tag-partial" : "tag-trash";
  return `<span class="tag ${cls}">${v}</span>`;
}

function schoolLabBadges(r) {
  if (r.website_status === "none" || r.website_status === "dead") {
    return `<span class="tag tag-unk">No Live Site — Pitch Labs & ERP</span>`;
  }
  const chip = (label, val) => `<span class="tag ${val ? "tag-yes" : "tag-no"}">${val ? "✓" : "✕"} ${label}</span>`;
  return [
    chip("Robotics", r.has_robotics_lab),
    chip("Coding", r.has_curriculum_coding),
    chip("ERP", r.has_erp_software),
    chip("Comp Lab", r.has_computer_lab),
    chip("Sci Lab", r.has_science_lab),
  ].join("");
}

function bizGapBadge(r) {
  if (r.category === "coaching") {
    return r.has_lms_online
      ? `<span class="tag tag-unk">Hybrid/Online</span>`
      : `<span class="tag tag-hot">PURE OFFLINE</span>`;
  }
  return r.has_erp_software
    ? `<span class="tag tag-unk">Some Software</span>`
    : `<span class="tag tag-no">No Software Found</span>`;
}

async function loadLeads(view, offset = 0) {
  state.pagers[view] = offset;
  const params = new URLSearchParams({ limit: String(state.pageSize), offset: String(offset) });

  if (view === "schools") {
    params.set("track", "school");
    const s = document.getElementById("schoolSearch").value.trim();
    const st = document.getElementById("schoolState").value;
    const t = document.getElementById("schoolTier").value;
    const v = document.getElementById("schoolValidation").value;
    if (s) params.set("search", s);
    if (st) params.set("state", st);
    if (t) params.set("tier", t);
    if (v) params.set("validation", v);
  } else if (view === "business") {
    params.set("track", "business");
    const s = document.getElementById("bizSearch").value.trim();
    const st = document.getElementById("bizState").value;
    const c = document.getElementById("bizCategory").value;
    const t = document.getElementById("bizTier").value;
    if (s) params.set("search", s);
    if (st) params.set("state", st);
    if (c) params.set("category", c);
    if (t) params.set("tier", t);
  } else if (view === "trash") {
    params.set("validation", "TRASH");
    params.set("include_trash", "true");
    const s = document.getElementById("trashSearch").value.trim();
    if (s) params.set("search", s);
  }

  const data = await api(`/api/leads?${params.toString()}`);
  const tbody = document.getElementById(`${view}Tbody`);

  if (!data.items.length) {
    const emptyMsg = view === "trash"
      ? "No trash or duplicate leads right now."
      : "No leads yet for this filter. Click '+ Run Agents' or upload a CSV to get started!";
    tbody.innerHTML = `<tr><td colspan="7" class="muted" style="text-align:center;padding:34px">${emptyMsg}</td></tr>`;
  } else if (view === "schools") {
    tbody.innerHTML = data.items.map(r => `
      <tr onclick="openDrawer(${r.id})">
        <td>${tierBadge(r.priority_tier, r.lead_score)}<br/>${valBadge(r.validation_status)}</td>
        <td>
          <div class="cell-title">${esc(r.name)}</div>
          <div class="cell-sub">${esc(r.city)}, ${esc(r.state)} ${r.board_type ? `· <strong>${esc(r.board_type)}</strong>` : ""}</div>
          <div class="cell-sub">${esc((r.address || "").slice(0, 72))}</div>
        </td>
        <td>
          <div>${r.mobile ? esc(r.mobile) : '<span class="muted">No mobile</span>'}</div>
          <div class="cell-sub">${r.email ? esc(r.email) : '<span class="muted">No email</span>'}</div>
        </td>
        <td>${r.website ? `<a class="link" href="${esc(r.website)}" target="_blank" onclick="event.stopPropagation()">${esc(r.website.replace(/^https?:\/\//, "").slice(0, 28))}</a><div class="cell-sub">${esc(r.website_status)}</div>` : '<span class="muted">None</span>'}</td>
        <td>${schoolLabBadges(r)}</td>
        <td class="cell-pitch">${esc((r.pitch_summary || "").slice(0, 150))}${r.pitch_summary && r.pitch_summary.length > 150 ? "…" : ""}</td>
        <td><span class="tag tag-unk">${esc(r.outreach_status)}</span></td>
      </tr>
    `).join("");
  } else if (view === "business") {
    tbody.innerHTML = data.items.map(r => `
      <tr onclick="openDrawer(${r.id})">
        <td>${tierBadge(r.priority_tier, r.lead_score)}<br/>${valBadge(r.validation_status)}</td>
        <td>
          <div class="cell-title">${esc(r.name)}</div>
          <div class="cell-sub">${esc(r.city)}, ${esc(r.state)}</div>
          <div class="cell-sub">${esc((r.address || "").slice(0, 72))}</div>
        </td>
        <td><span class="tag tag-unk">${esc(r.category)}</span></td>
        <td>
          <div>${r.mobile ? esc(r.mobile) : '<span class="muted">No mobile</span>'}</div>
          <div class="cell-sub">${r.email ? esc(r.email) : '<span class="muted">No email</span>'}</div>
        </td>
        <td>${bizGapBadge(r)}<div class="cell-sub">${r.website ? esc(r.website_status) : "No site"}</div></td>
        <td class="cell-pitch">${esc((r.pitch_summary || "").slice(0, 150))}${r.pitch_summary && r.pitch_summary.length > 150 ? "…" : ""}</td>
        <td><span class="tag tag-unk">${esc(r.outreach_status)}</span></td>
      </tr>
    `).join("");
  } else {
    tbody.innerHTML = data.items.map(r => `
      <tr onclick="openDrawer(${r.id})">
        <td class="cell-title">${esc(r.name)}</td>
        <td>${esc(r.city)}, ${esc(r.state)}</td>
        <td>${esc(r.category)}</td>
        <td class="cell-sub">${esc(r.mobile || "—")} / ${esc(r.email || "—")}</td>
        <td><span class="tag tag-trash">${esc(r.trash_reason || (r.is_duplicate ? "duplicate" : "invalid"))}</span></td>
        <td onclick="event.stopPropagation()">
          <button class="btn btn-outline btn-sm" onclick="restoreLead(${r.id})">Restore</button>
          <button class="btn btn-danger btn-sm" onclick="deleteLead(${r.id})">Delete</button>
        </td>
      </tr>
    `).join("");
  }

  // Pager
  const pager = document.getElementById(`${view}Pager`);
  const start = data.total === 0 ? 0 : offset + 1;
  const end = Math.min(offset + data.items.length, data.total);
  const prevDisabled = offset <= 0 ? "disabled" : "";
  const nextDisabled = offset + state.pageSize >= data.total ? "disabled" : "";
  pager.innerHTML = `
    <span>Showing ${start}–${end} of ${data.total}</span>
    <div style="display:flex;gap:8px">
      <button class="btn btn-outline btn-sm" ${prevDisabled} onclick="loadLeads('${view}', ${Math.max(0, offset - state.pageSize)})">← Prev</button>
      <button class="btn btn-outline btn-sm" ${nextDisabled} onclick="loadLeads('${view}', ${offset + state.pageSize})">Next →</button>
    </div>`;

  // Keep rows accessible to drawer
  window._lastItems = window._lastItems || {};
  data.items.forEach(item => { window._lastItems[item.id] = item; });
}

/* ── Lead Detail Drawer ─────────────────────────────────────────── */

function openDrawer(id) {
  const r = window._lastItems?.[id];
  if (!r) return;
  state.currentDrawerLead = r;
  document.getElementById("drTierBadge").textContent = `${r.priority_tier} · SCORE ${r.lead_score} · ${r.validation_status}`;
  document.getElementById("drName").textContent = r.name;
  document.getElementById("drSub").textContent = `${r.city}, ${r.state} · ${r.category} · source: ${r.source}`;

  const cleanMobDigits = (r.mobile || "").replace(/\D/g, "").slice(-10);
  const waMsg = r.whatsapp_opener || `Hello ${r.name} team, ${r.pitch_summary || ""}`;
  const waHref = r.mobile_valid && cleanMobDigits.length === 10
    ? `https://wa.me/91${cleanMobDigits}?text=${encodeURIComponent(waMsg)}`
    : "";

  const schoolChecklist = r.track === "school" ? `
    <div class="detail-box">
      <h4>School Labs, Robotics & ERP Audit</h4>
      <div class="checklist">
        <div>Board: <strong>${esc(r.board_type || "Unknown")}</strong></div>
        <div>Robotics/STEM Lab: <strong>${r.has_robotics_lab ? "✓ Mentioned" : "✕ Not Found"}</strong></div>
        <div>Coding Curriculum: <strong>${r.has_curriculum_coding ? "✓ Mentioned" : "✕ Not Found"}</strong></div>
        <div>Computer Lab: <strong>${r.has_computer_lab ? "✓ Mentioned" : "✕ Not Found"}</strong></div>
        <div>Science Lab: <strong>${r.has_science_lab ? "✓ Mentioned" : "✕ Not Found"}</strong></div>
        <div>School ERP/Portal: <strong>${r.has_erp_software ? "✓ Mentioned" : "✕ Not Found"}</strong></div>
      </div>
    </div>` : "";

  document.getElementById("drawerBody").innerHTML = `
    <div class="detail-box">
      <h4>Contact & Verification</h4>
      <div style="margin-bottom:6px"><strong>Mobile:</strong> ${esc(r.mobile || "Missing")} <span class="muted small">(${esc(r.mobile_reason || "—")})</span></div>
      ${r.alt_phones ? `<div style="margin-bottom:6px"><strong>Alt Phones:</strong> ${esc(r.alt_phones)}</div>` : ""}
      <div style="margin-bottom:6px"><strong>Email:</strong> ${esc(r.email || "Missing")} <span class="muted small">(${esc(r.email_reason || "—")})</span></div>
      <div style="margin-bottom:6px"><strong>Website:</strong> ${r.website ? `<a class="link" href="${esc(r.website)}" target="_blank">${esc(r.website)}</a> (${esc(r.website_status)})` : "None"}</div>
      ${r.directory_url ? `<div style="margin-bottom:6px"><strong>Directory / Social:</strong> <a class="link" href="${esc(r.directory_url)}" target="_blank">${esc(r.directory_url)}</a></div>` : ""}
      <div class="muted small" style="margin-top:8px"><strong>Address:</strong> ${esc(r.address || "—")}</div>
      <div class="muted small" style="margin-top:4px"><strong>Details:</strong> ${esc(r.details || "—")}</div>
      <div class="btn-row" style="margin-top:10px">
        ${waHref ? `<a class="btn btn-emerald btn-sm" href="${waHref}" target="_blank">Open WhatsApp</a>` : ""}
        <a class="btn btn-primary btn-sm" href="${API_BASE}/api/leads/${r.id}/audit-pdf" target="_blank">Branded PDF</a>
        <a class="btn btn-outline btn-sm" href="${API_BASE}/api/leads/${r.id}/audit-report" target="_blank">HTML Audit</a>
        <button class="btn btn-outline btn-sm" onclick="copyPitch()">Copy Pitch</button>
      </div>
      <div class="muted small" style="margin-top:8px">
        <strong>Scores:</strong> phone=${Number(r.phone_score || 0).toFixed(2)} (${esc(r.phone_carrier || r.phone_type || "—")}) · email=${Number(r.email_score || 0).toFixed(2)} (${esc(r.smtp_status || "—")}) · <code>${esc(r.score_mode || "heuristic, not calibrated")}</code><br/>
        <strong>Compliance:</strong> NCPR=${esc(r.ncpr_status || "UNKNOWN")} · Consent=${esc(r.consent_basis || "NONE")} · <strong>${r.outreach_ready ? "OUTREACH_READY" : "REVIEW_REQUIRED"}</strong>
        ${r.ssl_cert_error ? `<br/><span style="color:#dc2626"><strong>SSL Cert Error:</strong> ${esc(r.ssl_cert_error)}</span>` : ""}
        ${r.domain_age_days != null ? `<br/><strong>Domain Age:</strong> ${r.domain_age_days} days` : ""}
      </div>
    </div>

    <div class="detail-box">
      <h4>Log Real Outcome (Conversion Loop)</h4>
      <div class="form-row" style="margin-bottom:8px">
        <select id="outChannel" class="select">
          <option value="whatsapp">WhatsApp</option>
          <option value="call">Phone Call</option>
          <option value="email">Email</option>
          <option value="visit">In-Person Visit</option>
        </select>
        <select id="outDeal" class="select">
          <option value="OPEN">OPEN</option>
          <option value="WON">WON</option>
          <option value="LOST">LOST</option>
        </select>
      </div>
      <div class="inline-checks" style="margin-bottom:8px">
        <label class="checkbox-inline small"><input type="checkbox" id="outReplied" /> Replied</label>
        <label class="checkbox-inline small"><input type="checkbox" id="outMeeting" /> Meeting Booked</label>
      </div>
      <div class="form-row" style="margin-bottom:8px">
        <input id="outValue" type="number" class="input" placeholder="Deal value (INR)" />
        <input id="outSentiment" class="input" placeholder="Sentiment (pos/neu/neg)" />
      </div>
      <div class="btn-row">
        <button class="btn btn-emerald btn-sm" onclick="logOutcome(${r.id})">+ Log Outcome</button>
        <button class="btn btn-outline btn-sm" onclick="quickOptOut(${r.id})">Opt-Out / Suppress</button>
      </div>
    </div>

    ${(r.decision_maker_name || r.disclosure_url || r.disclosure_summary || r.ai_summary) ? `
    <div class="detail-box">
      <h4>Decision Maker & AI Analyst</h4>
      ${r.decision_maker_name ? `<div style="margin-bottom:5px"><strong>Decision Maker:</strong> ${esc(r.decision_maker_name)} <span class="muted small">(${esc(r.decision_maker_role || "Contact")})</span></div>` : ""}
      ${r.disclosure_summary ? `<div style="margin-bottom:5px"><strong>CBSE Disclosure:</strong> ${esc(r.disclosure_summary)}</div>` : ""}
      ${r.disclosure_url ? `<div style="margin-bottom:5px" class="small"><a class="link" href="${esc(r.disclosure_url)}" target="_blank">Open Mandatory Disclosure Page/PDF ↗</a></div>` : ""}
      ${r.ai_summary ? `<div class="small" style="margin-top:6px;padding-top:6px;border-top:1px solid var(--border)"><strong>${esc(r.ai_tier || "Analyst")}</strong> <span class="muted">(${esc(r.ai_provider || "rule_engine")})</span>: ${esc(r.ai_summary)}</div>` : ""}
    </div>` : ""}

    ${schoolChecklist}

    <div class="detail-box">
      <h4>What to Pitch & Build</h4>
      <div style="color:#1e293b;margin-bottom:8px">${esc(r.pitch_summary || "Run Agent 3 (Verifier) to generate tailored pitch.")}</div>
      <div class="muted small">${esc(r.lab_software_summary || "")}</div>
      ${r.tech_stack || r.site_audit_summary ? `
        <div class="muted small" style="margin-top:8px;padding-top:8px;border-top:1px solid var(--border)">
          ${r.tech_stack ? `<div><strong>Tech Stack:</strong> ${esc(r.tech_stack)}</div>` : ""}
          ${r.site_audit_summary ? `<div><strong>Site Audit:</strong> ${esc(r.site_audit_summary)}</div>` : ""}
        </div>` : ""}
    </div>

    ${r.whatsapp_opener ? `
    <div class="detail-box">
      <h4>Ready-to-Send WhatsApp Opener</h4>
      <div class="small" style="white-space:pre-wrap;color:#065f46;background:#ecfdf5;border:1px solid #a7f3d0;padding:10px;border-radius:8px;margin-bottom:8px">${esc(r.whatsapp_opener)}</div>
      <button class="btn btn-emerald btn-sm" onclick="copyText('wa')">Copy WhatsApp Msg</button>
    </div>` : ""}

    ${r.email_draft ? `
    <div class="detail-box">
      <h4>Ready-to-Send Cold Email</h4>
      <div class="small" style="margin-bottom:5px"><strong>Subject:</strong> ${esc(r.email_subject || "")}</div>
      <div class="muted small" style="white-space:pre-wrap;margin-bottom:8px">${esc(r.email_draft)}</div>
      <button class="btn btn-outline btn-sm" onclick="copyText('email')">Copy Email Draft</button>
    </div>` : ""}

    <div class="detail-box">
      <h4>Outreach Tracking</h4>
      <div class="form-group">
        <label class="label">Status</label>
        <select id="drOutreach" class="select" style="width:100%">
          ${["NEW", "CONTACTED", "INTERESTED", "FOLLOW_UP", "WON", "NOT_INTERESTED"]
            .map(s => `<option value="${s}" ${r.outreach_status === s ? "selected" : ""}>${s}</option>`).join("")}
        </select>
      </div>
      <div class="form-group">
        <label class="label">Follow-Up Date</label>
        <input id="drFollowUp" type="date" class="input" style="width:100%" value="${esc(r.follow_up_date || "")}" />
      </div>
      <div class="form-group">
        <label class="label">Manual Notes</label>
        <textarea id="drNotes" class="input" rows="3" style="width:100%" placeholder="Call summary, principal name, follow-up date…">${esc(r.notes || "")}</textarea>
      </div>
      <div class="btn-row">
        <button class="btn btn-primary btn-sm" onclick="saveDrawer()">Save Tracking</button>
        <button class="btn btn-danger btn-sm" onclick="markLeadTrash(${r.id})">Mark Trash</button>
        <button class="btn btn-outline btn-sm" onclick="deleteLead(${r.id})">Delete</button>
      </div>
    </div>
  `;

  document.getElementById("drawerBackdrop").classList.add("open");
  document.getElementById("leadDrawer").classList.add("open");
}

function closeDrawer() {
  document.getElementById("drawerBackdrop").classList.remove("open");
  document.getElementById("leadDrawer").classList.remove("open");
}

function copyPitch() {
  const txt = state.currentDrawerLead?.pitch_summary || "";
  if (!txt) return;
  navigator.clipboard.writeText(txt).then(() => toast("Pitch copied to clipboard!"));
}

function copyText(kind) {
  const r = state.currentDrawerLead;
  if (!r) return;
  const txt = kind === "wa"
    ? (r.whatsapp_opener || "")
    : `Subject: ${r.email_subject || ""}\n\n${r.email_draft || ""}`;
  if (!txt.trim()) return;
  navigator.clipboard.writeText(txt).then(() => toast(kind === "wa" ? "WhatsApp opener copied!" : "Email draft copied!"));
}

async function discoverWebsites(track = "all", limit = 25) {
  const res = await api("/api/runs/discover-websites", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ track, limit }),
  });
  toast(`ddgs website discovery started (Run #${res.run_id})!`);
  switchTab("pipeline");
  ensurePolling();
}

async function saveDrawer() {
  const r = state.currentDrawerLead;
  if (!r) return;
  await api(`/api/leads/${r.id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      outreach_status: document.getElementById("drOutreach").value,
      follow_up_date: document.getElementById("drFollowUp").value,
      notes: document.getElementById("drNotes").value,
    }),
  });
  toast("Lead updated!");
  closeDrawer();
  refreshAll();
}

async function markLeadTrash(id) {
  await api(`/api/leads/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ validation_status: "TRASH" }),
  });
  toast("Moved to Trash");
  closeDrawer();
  refreshAll();
}

async function restoreLead(id) {
  await api(`/api/leads/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ validation_status: "PARTIAL" }),
  });
  toast("Lead restored as PARTIAL");
  refreshAll();
}

async function deleteLead(id) {
  if (!confirm("Permanently delete this lead?")) return;
  await api(`/api/leads/${id}`, { method: "DELETE" });
  toast("Lead deleted");
  closeDrawer();
  refreshAll();
}

async function purgeTrash() {
  if (!confirm("Permanently delete ALL trash & duplicate leads?")) return;
  const res = await api("/api/leads/purge-trash", { method: "POST" });
  toast(`Purged ${res.purged} trash leads.`);
  refreshAll();
}

/* ── Pipeline Runs & Logs ───────────────────────────────────────── */

async function startFullRun() {
  const states = [...state.selectedStates];
  const cities = [...state.selectedCities];
  const categories = [...state.selectedCategories];
  if (!states.length) return toast("Select at least one state (UP, UK, HP, HR, PB).");
  if (!categories.length) return toast("Select at least one category.");

  const res = await api("/api/runs/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      states,
      cities,
      categories,
      max_per_query: Number(document.getElementById("runMaxLeads").value || 35),
      use_google_places: document.getElementById("runUseGoogle").checked,
      use_serper: document.getElementById("runUseSerper").checked,
    }),
  });
  toast(`4-Agent Run #${res.run_id} started!`);
  ensurePolling();
  loadRuns();
  loadLogs();
}

async function runSingleAgent(agentName, force = false) {
  const res = await api(`/api/runs/agent/${agentName}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ force }),
  });
  toast(`Started ${agentName} (Run #${res.run_id})`);
  switchTab("pipeline");
  ensurePolling();
}

async function loadRuns() {
  const runs = await api("/api/runs?limit=10");
  const latest = runs[0];
  if (latest) {
    document.getElementById("runProgressBar").style.width = `${latest.progress_pct}%`;
    document.getElementById("runProgressLabel").textContent =
      `Run #${latest.id} · ${latest.status.toUpperCase()} · ${latest.current_agent} (${latest.progress_pct}%)`;
    const order = ["scout", "validator", "verifier", "compiler", "analyst"];
    const curIdx = latest.current_agent === "done" ? 99 : order.indexOf(latest.current_agent);
    document.querySelectorAll("#stagePills span").forEach(sp => {
      const idx = order.indexOf(sp.dataset.stage);
      sp.className = idx < curIdx ? "done" : idx === curIdx && latest.status === "running" ? "active" : "";
    });
  }

  document.getElementById("recentRunsList").innerHTML = runs.map(r => `
    <div class="run-item">
      <div style="display:flex;justify-content:space-between">
        <strong>#${r.id} · ${esc(r.mode)}</strong>
        <span class="tag ${r.status === "completed" ? "tag-valid" : r.status === "failed" ? "tag-trash" : "tag-partial"}">${esc(r.status)}</span>
      </div>
      <div class="muted small">${r.states?.join(", ") || "All"} · ${r.categories?.join(", ") || "—"}</div>
      ${r.error ? `<div style="color:#dc2626" class="small">${esc(r.error)}</div>` : ""}
    </div>
  `).join("") || `<div class="muted small">No runs yet.</div>`;
}

async function loadLogs() {
  const logs = await api("/api/logs?limit=100");
  const el = document.getElementById("agentLogConsole");
  if (!logs.length) return;
  el.innerHTML = logs.map(l => {
    const t = (l.created_at || "").slice(11, 19);
    const cls = l.level === "error" ? "log-err" : l.level === "warning" ? "log-warn" : "";
    return `<div class="log-line ${cls}">
      <span class="log-time">${t}</span>
      <span class="log-agent">${esc(l.agent_name)}</span>
      <span>${esc(l.message)}</span>
    </div>`;
  }).join("");
  el.scrollTop = el.scrollHeight;
}

function ensurePolling() {
  if (state.pollTimer) return;
  state.pollTimer = setInterval(async () => {
    const ov = await api("/api/overview");
    if (state.activeTab === "pipeline") {
      await loadRuns();
      await loadLogs();
    }
    await loadOverview();
    if (!ov.active_run) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
      if (state.activeTab === "schools") loadLeads("schools", state.pagers.schools);
      if (state.activeTab === "business") loadLeads("business", state.pagers.business);
      if (state.activeTab === "trash") loadLeads("trash", state.pagers.trash);
    }
  }, 2200);
}

/* ── CSV Import & Manual Lead ───────────────────────────────────── */

async function uploadCsv() {
  const fileInput = document.getElementById("importFile");
  if (!fileInput.files.length) return toast("Choose a CSV file first.");
  const fd = new FormData();
  fd.append("file", fileInput.files[0]);
  fd.append("default_state", document.getElementById("importState").value);
  fd.append("default_category", document.getElementById("importCategory").value);
  fd.append("auto_enrich", document.getElementById("importAutoEnrich").checked ? "true" : "false");

  const res = await api("/api/import/csv", { method: "POST", body: fd });
  const box = document.getElementById("importResult");
  box.hidden = false;
  box.innerHTML = `Imported <strong>${res.import_stats.imported}</strong> leads | Skipped empty: ${res.import_stats.skipped_empty} | Out-of-region: ${res.import_stats.skipped_out_of_region}.`
    + (res.enrich_run_id ? ` Agents 2→3→4 running automatically (Run #${res.enrich_run_id})!` : "");
  toast(`Imported ${res.import_stats.imported} leads!`);
  ensurePolling();
  refreshAll();
}

async function addManualLead() {
  const payload = {
    name: document.getElementById("manName").value.trim(),
    state: document.getElementById("manState").value,
    city: document.getElementById("manCity").value.trim(),
    category: document.getElementById("manCategory").value,
    mobile: document.getElementById("manMobile").value.trim(),
    email: document.getElementById("manEmail").value.trim(),
    website: document.getElementById("manWebsite").value.trim(),
    address: document.getElementById("manAddress").value.trim(),
  };
  if (!payload.name || !payload.city) return toast("Name and City are required.");
  await api("/api/leads/manual", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  ["manName", "manCity", "manMobile", "manEmail", "manWebsite", "manAddress"].forEach(id => {
    document.getElementById(id).value = "";
  });
  toast("Lead added & queued for verification!");
  ensurePolling();
}

/* ── CSV Export (Always Separate Schools / Biz / All) ───────────── */

function exportCsv(track, withCurrentFilters = false) {
  const params = new URLSearchParams({ track });
  if (document.getElementById("minimalCsvToggle")?.checked) {
    params.set("minimal", "true");
  }
  if (withCurrentFilters && track === "school") {
    const s = document.getElementById("schoolSearch").value.trim();
    const st = document.getElementById("schoolState").value;
    const t = document.getElementById("schoolTier").value;
    const v = document.getElementById("schoolValidation").value;
    if (s) params.set("search", s);
    if (st) params.set("state", st);
    if (t) params.set("tier", t);
    if (v) params.set("validation", v);
  } else if (withCurrentFilters && track === "business") {
    const s = document.getElementById("bizSearch").value.trim();
    const st = document.getElementById("bizState").value;
    const c = document.getElementById("bizCategory").value;
    const t = document.getElementById("bizTier").value;
    if (s) params.set("search", s);
    if (st) params.set("state", st);
    if (c) params.set("category", c);
    if (t) params.set("tier", t);
  }
  window.location.href = `${API_BASE}/api/export/csv?${params.toString()}`;
  toast(`Downloading ${track === "school" ? "Schools" : track === "business" ? "Coaching & Business" : "All Clean"} CSV…`);
}

/* ── Settings ───────────────────────────────────────────────────── */

async function loadSettings() {
  const s = await api("/api/settings");
  document.getElementById("setGoogleStatus").textContent = s.has_google_places_key ? `· Saved (${s.google_places_api_key_masked})` : "· Not set";
  document.getElementById("setSerperStatus").textContent = s.has_serper_key ? `· Saved (${s.serper_api_key_masked})` : "· Not set";
  document.getElementById("setGeminiStatus").textContent = s.has_gemini_key ? `· Saved (${s.gemini_api_key_masked})` : "· Not set";
  document.getElementById("setGroqStatus").textContent = s.has_groq_key ? `· Saved (${s.groq_api_key_masked})` : "· Not set";
  document.getElementById("setPwStatus").textContent = s.has_ui_password ? "· Protected ✓" : "· Off (localhost open)";
  document.getElementById("setOverpassUrl").value = s.overpass_url || "";
  document.getElementById("setMaxLeads").value = s.max_leads_per_query;
  document.getElementById("setTimeout").value = s.crawl_timeout_sec;
  document.getElementById("setCheckMx").checked = !!s.check_dns_mx;
  document.getElementById("setCrawlSites").checked = !!s.crawl_websites;
  document.getElementById("setDdgs").checked = s.use_ddgs_discovery !== false;
}

async function saveSettings() {
  const body = {
    overpass_url: document.getElementById("setOverpassUrl").value.trim(),
    max_leads_per_query: Number(document.getElementById("setMaxLeads").value || 60),
    crawl_timeout_sec: Number(document.getElementById("setTimeout").value || 8),
    check_dns_mx: document.getElementById("setCheckMx").checked ? "true" : "false",
    crawl_websites: document.getElementById("setCrawlSites").checked ? "true" : "false",
    use_ddgs_discovery: document.getElementById("setDdgs").checked ? "true" : "false",
  };
  const gk = document.getElementById("setGoogleKey").value.trim();
  const sk = document.getElementById("setSerperKey").value.trim();
  const gmk = document.getElementById("setGeminiKey").value.trim();
  const grk = document.getElementById("setGroqKey").value.trim();
  const uipw = document.getElementById("setUiPassword").value.trim();
  if (gk) body.google_places_api_key = gk;
  if (sk) body.serper_api_key = sk;
  if (gmk) body.gemini_api_key = gmk;
  if (grk) body.groq_api_key = grk;
  if (uipw) body.ui_password = uipw;
  await api("/api/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  ["setGoogleKey", "setSerperKey", "setGeminiKey", "setGroqKey", "setUiPassword"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.value = "";
  });
  const msg = document.getElementById("settingsSavedMsg");
  msg.hidden = false;
  setTimeout(() => { msg.hidden = true; }, 2500);
  await loadConfig();
  await loadSettings();
  toast("Settings saved locally!");
}

/* ── Outcomes, Calibration & Compliance ─────────────────────────── */

async function logOutcome(leadId) {
  const replied = document.getElementById("outReplied").checked;
  await api("/api/outcomes", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      lead_id: leadId,
      channel: document.getElementById("outChannel").value,
      deal_status: document.getElementById("outDeal").value,
      replied_at: replied ? new Date().toISOString() : "",
      meeting_booked: document.getElementById("outMeeting").checked,
      deal_value_inr: Number(document.getElementById("outValue").value || 0),
      reply_sentiment: document.getElementById("outSentiment").value.trim(),
    }),
  });
  toast("Outcome logged!");
  closeDrawer();
  refreshAll();
}

async function quickOptOut(leadId) {
  const r = state.currentDrawerLead;
  if (!r) return;
  await api(`/api/leads/${leadId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ opt_out: true }),
  });
  if (r.mobile || r.email) {
    await api("/api/compliance/suppression", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phone: r.mobile || "", email: r.email || "", reason: "opt_out", source: "drawer" }),
    });
  }
  toast("Added to suppression list & opted out.");
  closeDrawer();
  refreshAll();
}

async function loadCompliance() {
  const [ov, outs, supps] = await Promise.all([
    api("/api/overview"),
    api("/api/outcomes?limit=50"),
    api("/api/compliance/suppression"),
  ]);
  document.getElementById("kpiOutcomes").textContent = ov.outcomes_count || 0;
  document.getElementById("kpiOutreachReady").textContent = ov.outreach_ready || 0;
  document.getElementById("kpiSuppressed").textContent = ov.suppressed_count || 0;
  const sm = ov.model_status?.school || {};
  const bm = ov.model_status?.business || {};
  document.getElementById("kpiSchoolModel").textContent = sm.mode || "heuristic, not calibrated";
  document.getElementById("kpiSchoolModelMeta").textContent = sm.active_model
    ? `AUC=${sm.active_model.roc_auc} · Brier=${sm.active_model.brier_score} (n=${sm.active_model.n_samples})`
    : `${sm.outcomes_count || 0} / ${sm.min_required || 30} outcomes`;
  document.getElementById("kpiBizModel").textContent = bm.mode || "heuristic, not calibrated";
  document.getElementById("kpiBizModelMeta").textContent = bm.active_model
    ? `AUC=${bm.active_model.roc_auc} · Brier=${bm.active_model.brier_score} (n=${bm.active_model.n_samples})`
    : `${bm.outcomes_count || 0} / ${bm.min_required || 30} outcomes`;

  document.getElementById("outcomesTbody").innerHTML = outs.map(o => `
    <tr>
      <td class="cell-title">${esc(o.lead_name)}<div class="cell-sub">${esc(o.city)}, ${esc(o.state)}</div></td>
      <td>${esc(o.channel)}</td>
      <td>${o.replied_at ? "✓" : "—"}</td>
      <td>${o.meeting_booked ? "✓" : "—"}</td>
      <td><span class="tag tag-unk">${esc(o.deal_status)}</span></td>
      <td>${o.deal_value_inr ? "₹" + Number(o.deal_value_inr).toLocaleString("en-IN") : "—"}</td>
    </tr>
  `).join("") || `<tr><td colspan="6" class="muted" style="text-align:center;padding:20px">No outcomes logged yet. Open any lead drawer to log real outreach outcomes!</td></tr>`;

  document.getElementById("suppTbody").innerHTML = supps.map(s => `
    <tr>
      <td>${esc(s.phone_e164 || s.email || s.domain)}</td>
      <td><span class="tag tag-trash">${esc(s.reason)}</span></td>
      <td><button class="btn btn-outline btn-sm" onclick="removeSuppression(${s.id})">Remove</button></td>
    </tr>
  `).join("") || `<tr><td colspan="3" class="muted" style="text-align:center;padding:20px">Suppression list is empty.</td></tr>`;
}

async function addSuppressionEntry() {
  const phone = document.getElementById("suppPhone").value.trim();
  const em = document.getElementById("suppEmail").value.trim();
  if (!phone && !em) return toast("Enter a phone, email, or domain.");
  const payload = { phone, reason: "opt_out", source: "manual" };
  if (em.includes("@")) payload.email = em;
  else if (em) payload.domain = em;
  await api("/api/compliance/suppression", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  document.getElementById("suppPhone").value = "";
  document.getElementById("suppEmail").value = "";
  toast("Added to suppression list!");
  loadCompliance();
}

async function removeSuppression(id) {
  await api(`/api/compliance/suppression/${id}`, { method: "DELETE" });
  toast("Removed from suppression list.");
  loadCompliance();
}

async function uploadDndCsv() {
  const inp = document.getElementById("dndCsvFile");
  if (!inp.files.length) return toast("Choose a DND CSV file first.");
  const fd = new FormData();
  fd.append("file", inp.files[0]);
  const res = await api("/api/compliance/import-dnd-csv", { method: "POST", body: fd });
  toast(`Processed ${res.processed}: ${res.marked_dnd} DND, ${res.marked_clear} CLEAR.`);
  loadCompliance();
}

async function fitModel(track) {
  const res = await api(`/api/model/fit/${track}`, { method: "POST" });
  const box = document.getElementById("modelFitResult");
  box.hidden = false;
  box.innerHTML = res.fitted
    ? `<strong>${track} model fitted!</strong> ROC-AUC: <code>${res.roc_auc}</code> · Brier: <code>${res.brier_score}</code> (n=${res.n_samples}).`
    : `<strong>Not fitted yet (${track}):</strong> ${esc(res.reason || res.mode)}`;
  loadCompliance();
}

function exportOutcomesCsv() {
  window.location.href = `${API_BASE}/api/export/outcomes-csv`;
}

/* ── Backups, Data-Only Exports & Daily Scheduler ───────────────── */

async function loadBackups() {
  const items = await api("/api/backups");
  const tb = document.getElementById("backupsTbody");
  if (!items.length) {
    tb.innerHTML = `<tr><td colspan="5" class="muted" style="text-align:center;padding:24px">No snapshots yet. Click "+ Create Snapshot Now" or run any scrape to auto-backup.</td></tr>`;
    return;
  }
  tb.innerHTML = items.map(it => `
    <tr>
      <td class="cell-title">${esc(it.filename)}</td>
      <td><span class="tag ${it.kind === "data_json" ? "tag-valid" : "tag-unk"}">${it.kind === "data_json" ? "Data JSON" : "SQLite DB"}</span></td>
      <td>${it.size_kb} KB</td>
      <td class="cell-sub">${esc(it.modified_at.replace("T", " ").replace("+00:00", ""))}</td>
      <td><a class="btn btn-outline btn-sm" href="${API_BASE}/api/backups/download/${encodeURIComponent(it.filename)}">↓ Download</a></td>
    </tr>
  `).join("");
}

async function createBackupNow() {
  const res = await api("/api/backups/create", { method: "POST" });
  toast(`Backup saved (${res.lead_count} leads)!`);
  loadBackups();
}

function downloadDataJson() {
  window.location.href = `${API_BASE}/api/export/data-only-json`;
  toast("Downloading data-only JSON backup…");
}

function exportAllWithTrashCsv() {
  window.location.href = `${API_BASE}/api/export/csv?track=all&include_trash=true`;
  toast("Downloading full archive CSV…");
}

async function restoreJsonBackup() {
  const inp = document.getElementById("restoreJsonFile");
  if (!inp.files.length) return toast("Choose a .json backup file first.");
  const fd = new FormData();
  fd.append("file", inp.files[0]);
  const res = await api("/api/backups/restore-json", { method: "POST", body: fd });
  const box = document.getElementById("restoreResult");
  box.hidden = false;
  box.innerHTML = `Restored <strong>${res.inserted}</strong> new lead(s) cleanly (${res.skipped_existing} already existed and were kept untouched).`;
  toast(`Merged ${res.inserted} leads from backup!`);
  loadBackups();
  refreshAll();
}

async function loadSchedule() {
  const s = await api("/api/schedule");
  document.getElementById("schedEnabled").checked = !!s.enabled;
  document.getElementById("schedTime").value = s.time || "09:30";
  document.getElementById("schedMax").value = s.max_per_query || 20;
  document.getElementById("schedNextRun").textContent = s.enabled && s.next_run
    ? `Next: ${s.next_run.slice(0, 16).replace("T", " ")}`
    : "Schedule is Off";
}

async function saveSchedule() {
  const body = {
    enabled: document.getElementById("schedEnabled").checked,
    time: document.getElementById("schedTime").value || "09:30",
    states: [...state.selectedStates].length ? [...state.selectedStates] : ["UP", "UK", "HP", "HR", "PB"],
    categories: [...state.selectedCategories].length ? [...state.selectedCategories] : ["school", "coaching"],
    max_per_query: Number(document.getElementById("schedMax").value || 20),
  };
  const s = await api("/api/schedule", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  document.getElementById("schedNextRun").textContent = s.enabled && s.next_run
    ? `Next: ${s.next_run.slice(0, 16).replace("T", " ")}`
    : "Schedule is Off";
  toast(s.enabled ? `Daily auto-hunt ON (${s.time})` : "Daily auto-hunt turned OFF");
}

/* ── Init ───────────────────────────────────────────────────────── */

async function refreshAll() {
  await loadOverview();
  if (state.activeTab === "schools") await loadLeads("schools", state.pagers.schools);
  if (state.activeTab === "business") await loadLeads("business", state.pagers.business);
  if (state.activeTab === "trash") await loadLeads("trash", state.pagers.trash);
  if (state.activeTab === "pipeline") { await loadRuns(); await loadLogs(); }
}

(async function init() {
  try {
    await loadConfig();
    await loadOverview();
  } catch (err) {
    toast("Failed to connect to local API: " + err.message);
  }
})();
