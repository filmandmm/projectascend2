/* Project ASCEND 2 — 4-Item Sidebar Interactive App (Dashboard, Jobs, Applications, Settings) */
(() => {
  const state = {
    view: "dashboard",
    dashMode: "command",
    bucket: "apply_now",
    freshness: "30d",
    includeStale: false,
    track: "all",
    minPay: 0,
    q: "",
    sort: "ev",
    jobs: [],
    allJobs: [],
    selectedId: null,
    compareIds: [],
    prepCache: {},
    whatIfOverrides: {},
    sample: [],
    sampleIndex: 0,
    snapshot: null,
    nextSyncMinutes: 60,
  };

  const TRACK_LABELS = {
    higher_ed_id: "Higher Ed ID & Ed Dev",
    edtech_curriculum_pl: "EdTech Curriculum & PL",
    edtech_partnerships: "EdTech District Partners",
    edtech_solutions: "EdTech Solutions & Analytics",
    workforce_pmo_ops: "Workforce, PMO & Ops",
    gov_sports_compliance_academy: "Gov/Sports & Academy",
    general_aligned: "General Aligned",
  };

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  function esc(str) {
    return String(str ?? "").replace(/[&<>"']/g, (m) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[m]));
  }

  function fmtDate(iso) {
    if (!iso) return "Date unknown";
    try {
      const d = new Date(iso);
      return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
    } catch { return iso; }
  }

  function fmtPay(job) {
    if (job.pay_max == null) return "Pay unlisted";
    const period = job.pay_period === "hourly" ? "/hr" : job.pay_period === "monthly" ? "/mo" : "/yr";
    const f = (n) => "$" + Math.round(n).toLocaleString();
    if (job.pay_min != null && job.pay_min !== job.pay_max) return `${f(job.pay_min)}–${f(job.pay_max)}${period}`;
    return job.pay_min == null ? `Up to ${f(job.pay_max)}${period}` : `${f(job.pay_max)}${period}`;
  }

  function toast(msg, kind = "ok") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    $("#toast-stack").appendChild(el);
    setTimeout(() => el.remove(), 3400);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }
    return res.json();
  }

  function evRingSvg(score, size = 48) {
    const r = (size / 2) - 4;
    const circ = 2 * Math.PI * r;
    const pct = Math.max(0, Math.min(100, Number(score) || 0));
    const offset = circ * (1 - pct / 100);
    const color = pct >= 70 ? "#10b981" : pct >= 52 ? "#f59e0b" : "#38bdf8";
    return `
      <div class="ev-ring" style="width:${size}px;height:${size}px">
        <svg width="${size}" height="${size}">
          <circle cx="${size/2}" cy="${size/2}" r="${r}" stroke="rgba(148,163,184,0.2)" stroke-width="4" fill="none"/>
          <circle cx="${size/2}" cy="${size/2}" r="${r}" stroke="${color}" stroke-width="4" fill="none"
            stroke-dasharray="${circ.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}" stroke-linecap="round"/>
        </svg>
        <span class="ev-ring-val" style="color:${color}">${Math.round(pct)}</span>
      </div>`;
  }

  // ---------------- Sidebar Navigation ----------------
  function switchView(viewName) {
    state.view = viewName;
    $$(".sb-item").forEach((b) => {
      const on = b.dataset.view === viewName;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${viewName}`));
    if (viewName === "dashboard") {
      loadDashboardJobs();
      if (state.dashMode === "calibrate") loadCalibrate();
    }
    if (viewName === "jobs") loadAllJobsChronological();
    if (viewName === "applications") loadApplications();
    if (viewName === "settings") loadSettings();
  }

  function switchDashMode(mode) {
    state.dashMode = mode;
    $$("#dash-mode-tabs .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.dmode === mode));
    $$(".dmode").forEach((s) => s.classList.toggle("active", s.id === `dmode-${mode}`));
    if (mode === "calibrate") loadCalibrate();
  }

  // ---------------- Dashboard Action Queue ----------------
  async function loadDashboardJobs() {
    const qs = new URLSearchParams({
      bucket: state.bucket,
      freshness: state.freshness,
      include_stale: String(state.includeStale),
      track: state.track,
      min_pay: String(state.minPay),
      q: state.q,
      sort: state.sort,
    });
    const data = await api(`/api/jobs?${qs.toString()}`);
    state.jobs = data.items || [];
    $("#stale-hidden-badge").textContent = `(${data.hidden_stale_count || 0} hidden)`;
    const bc = data.bucket_counts || {};
    $("#cnt-apply_now").textContent = bc.apply_now || 0;
    $("#cnt-stretch").textContent = bc.stretch || 0;
    $("#cnt-unverified").textContent = bc.unverified || 0;
    $("#sb-ready-count").textContent = bc.apply_now || 0;
    $("#kpi-apply-now").textContent = bc.apply_now || 0;
    $("#kpi-stretch").textContent = bc.stretch || 0;

    const totalAll = Object.values(bc).reduce((a, b) => a + Number(b || 0), 0);
    $("#sb-all-jobs-count").textContent = totalAll;

    if (state.bucket === "apply_now" && state.track === "all" && !state.q) {
      $("#kpi-fresh7").textContent = state.jobs.filter((j) => j.age_days !== null && j.age_days <= 7).length;
    }

    $("#results-summary").textContent = `${data.count} ${state.bucket.replace("_", " ")} roles`;
    renderJobList();

    if (state.jobs.length > 0) {
      const target = state.jobs.find((j) => j.posting_id === state.selectedId) || state.jobs[0];
      state.selectedId = target.posting_id;
      renderJobList();
      renderInspector(target);
    } else {
      state.selectedId = null;
      $("#inspector-content").classList.add("hidden");
      $("#inspector-empty").classList.remove("hidden");
    }
  }

  function renderJobList() {
    const root = $("#job-list");
    if (!state.jobs.length) {
      root.innerHTML = `<div class="card muted" style="text-align:center;padding:26px">
        No opportunities match these filters.<br/><span class="small">Try switching age to 30d/All, toggling Show Stale, or clicking <strong>Sync Research Now</strong>.</span>
      </div>`;
      return;
    }
    root.innerHTML = state.jobs.map((j) => {
      const sel = j.posting_id === state.selectedId ? "selected" : "";
      const cmp = state.compareIds.includes(j.posting_id);
      const ageClass = j.freshness_tier === "fresh" ? "fresh" : j.freshness_tier === "recent" ? "recent" : "";
      const askTags = (j.ask_at_first_contact || []).slice(0, 2).map((a) => `<span class="tag ask">Ask: ${esc(a.split("—")[0].trim())}</span>`).join("");
      const appTag = j.app_status ? `<span class="tag applied">${esc(j.app_status)}</span>` : "";
      return `
        <div class="job-card ${sel}" data-id="${esc(j.posting_id)}">
          ${evRingSvg(j.ev_score, 46)}
          <div>
            <div class="jc-top">
              <span class="jc-emp">${esc(j.employer)}${j.hiring_unit ? ` &middot; ${esc(j.hiring_unit)}` : ""}</span>
              <input type="checkbox" class="cmp-check" data-cmp="${esc(j.posting_id)}" ${cmp ? "checked" : ""} title="Compare side-by-side" />
            </div>
            <div class="jc-title">${esc(j.title)}</div>
            <div class="jc-meta">
              <span>${esc(j.location)}</span><span>&bull;</span><span>${esc(fmtPay(j))}</span>
            </div>
            <div class="jc-badges">
              <span class="tag ${ageClass}">${esc(j.age_label)}</span>
              <span class="tag">${esc(TRACK_LABELS[j.track_id] || j.track_id)}</span>
              ${askTags}${appTag}
            </div>
          </div>
        </div>`;
    }).join("");

    $$(".job-card", root).forEach((card) => {
      card.addEventListener("click", (e) => {
        if (e.target.classList.contains("cmp-check")) return;
        const job = state.jobs.find((x) => x.posting_id === card.dataset.id);
        if (!job) return;
        state.selectedId = job.posting_id;
        renderJobList();
        renderInspector(job);
        $("#job-inspector").classList.add("mobile-open");
      });
    });

    $$(".cmp-check", root).forEach((chk) => {
      chk.addEventListener("change", (e) => { e.stopPropagation(); toggleCompare(chk.dataset.cmp); });
    });
  }

  function computeSimulatedEv(job) {
    const b = job.ev_breakdown || {};
    const factors = b.uncertainty_factors || {};
    const overrides = state.whatIfOverrides[job.posting_id] || {};
    let mult = 1.0;
    for (const [k, prob] of Object.entries(factors)) {
      mult *= overrides[k] ? 1.0 : Number(prob);
    }
    mult = Math.max(0.35, mult);
    const val = Number(b.fit_score || 0) * Number(b.track_weight || 1) * mult * Number(b.freshness_multiplier || 1) * Number(b.arrangement_multiplier || 1) * Number(b.comp_bonus || 1);
    return Math.min(100, Math.max(0, Math.round(val * 10) / 10));
  }

  function renderInspector(job) {
    $("#inspector-empty").classList.add("hidden");
    const root = $("#inspector-content");
    root.classList.remove("hidden");

    const b = job.ev_breakdown || {};
    const simEv = computeSimulatedEv(job);
    const hasWhatIf = Object.keys(b.uncertainty_factors || {}).length > 0;
    const overrides = state.whatIfOverrides[job.posting_id] || {};
    const inCompare = state.compareIds.includes(job.posting_id);
    const prep = state.prepCache[job.posting_id];

    const whatIfHtml = hasWhatIf ? `
      <div class="whatif-box">
        <div class="whatif-title">Interactive "What-If" Uncertainty Simulator</div>
        ${Object.entries(b.uncertainty_factors).map(([k, p]) => `
          <label class="whatif-toggle">
            <input type="checkbox" data-whatif="${esc(k)}" ${overrides[k] ? "checked" : ""}/>
            <span>Assume <strong>${esc(k.replace(/_/g, " "))}</strong> confirmed (${(Number(p)*100).toFixed(0)}% &rarr; 100%)</span>
          </label>`).join("")}
        <div class="whatif-result">Simulated EV: ${simEv} <span class="muted small">(Baseline ${job.ev_score})</span></div>
      </div>` : "";

    const askBanner = (job.ask_at_first_contact || []).length ? `
      <div style="margin-top:10px;display:flex;flex-wrap:wrap;gap:6px">
        ${job.ask_at_first_contact.map((a) => `<span class="tag ask">&#9888; ${esc(a)}</span>`).join("")}
      </div>` : "";

    const condHtml = (job.conditions || []).map((c, idx) => `
      <div class="cond-item" data-cond-idx="${idx}">
        <div class="cond-head">
          <span class="cond-name">${esc(c.name.replace(/_/g, " "))}</span>
          <span class="state-pill state-${esc(c.state)}">${esc(c.state)}</span>
        </div>
        <div class="cond-reason">${esc(c.reason)}</div>
        ${c.quote ? `<div class="cond-quote hidden" id="quote-${idx}">&ldquo;${esc(c.quote)}&rdquo;</div>` : ""}
      </div>`).join("");

    root.innerHTML = `
      <button class="btn btn-ghost btn-sm mobile-back" id="btn-mobile-back">&larr; Back</button>
      <div class="insp-hero">
        <div class="insp-hero-top">
          <div>
            <div class="insp-employer">${esc(job.employer)}${job.hiring_unit ? ` &bull; ${esc(job.hiring_unit)}` : ""}</div>
            <h2 class="insp-title">${esc(job.title)}</h2>
            <div class="insp-sub">
              <span>${esc(job.location)} (${esc(job.work_arrangement)})</span>
              <span><strong>${esc(fmtPay(job))}</strong></span>
              <span>Posted: <strong>${esc(job.age_label)}</strong> <span class="muted small">(${esc(fmtDate(job.posted_at))})</span></span>
              <span>Track: <strong>${esc(TRACK_LABELS[job.track_id] || job.track_id)}</strong></span>
            </div>
            ${askBanner}
          </div>
          ${evRingSvg(simEv, 64)}
        </div>

        <div class="insp-actions">
          <a class="btn btn-primary" href="${esc(job.apply_url)}" target="_blank" rel="noopener">Open Official Apply &nearr;</a>
          <button class="btn btn-glacier" id="btn-prep-pkg">${prep ? "Refresh Prep Studio" : "Generate ATS-Safe Prep Studio"}</button>
          <button class="btn btn-emerald" id="btn-mark-applied">${job.app_status === "applied" ? "Applied &#10003;" : "Mark Applied"}</button>
          <button class="btn btn-ghost" id="btn-save-interested">&#9733; Interested</button>
          <button class="btn btn-ghost" id="btn-toggle-cmp">${inCompare ? "In Compare &#10003;" : "+ Compare"}</button>
          <button class="btn btn-rose" id="btn-show-dismiss">Not For Me</button>
        </div>

        <div id="dismiss-bar" class="dismiss-bar hidden">
          <span class="small">Hide immediately &amp; record why:</span>
          ${["Wrong domain", "Pay too low", "Not remote", "Not interesting", "Seniority mismatch"].map(
            (r) => `<button class="btn btn-sm btn-rose dismiss-reason" data-reason="${esc(r)}">${esc(r)}</button>`
          ).join("")}
        </div>
      </div>

      <div class="insp-grid">
        <div class="card">
          <div class="card-head"><h3>Expected Value Breakdown</h3><span class="badge-soft amber">3-State EV</span></div>
          ${[
            ["Track & Duty Fit", b.fit_score || 0, 100],
            ["Track Priority Weight", Math.round((b.track_weight || 1) * 100), 100],
            ["Uncertainty Survival", Math.round((b.uncertainty_multiplier || 1) * 100), 100],
            ["Freshness Multiplier", Math.min(100, Math.round((b.freshness_multiplier || 1) * 80)), 100],
          ].map(([lbl, v, max]) => `
            <div class="ev-bar-item">
              <div class="ev-bar-top"><span>${lbl}</span><span>${v}%</span></div>
              <div class="ev-track"><div class="ev-fill" style="width:${Math.min(100, (v/max)*100)}%"></div></div>
            </div>`).join("")}
          <div class="muted small" style="margin-top:8px">${(b.fit_reasons || []).map((r) => `&bull; ${esc(r)}`).join("<br/>")}</div>
          ${whatIfHtml}
        </div>

        <div class="card">
          <div class="card-head"><h3>3-State Evidence Matrix</h3><span class="muted small">Click row for verbatim quote</span></div>
          <div class="cond-list">${condHtml}</div>
        </div>
      </div>

      <div id="prep-studio-slot" class="card mt-16 ${prep ? "" : "hidden"}"></div>
    `;

    $("#btn-mobile-back", root)?.addEventListener("click", () => $("#job-inspector").classList.remove("mobile-open"));
    $$("[data-whatif]", root).forEach((cb) => {
      cb.addEventListener("change", () => {
        state.whatIfOverrides[job.posting_id] = { ...(state.whatIfOverrides[job.posting_id] || {}), [cb.dataset.whatif]: cb.checked };
        renderInspector(job);
      });
    });
    $$(".cond-item", root).forEach((el) => {
      el.addEventListener("click", () => { $(`#quote-${el.dataset.condIdx}`, el)?.classList.toggle("hidden"); });
    });
    $("#btn-prep-pkg", root).addEventListener("click", () => generatePrep(job));
    $("#btn-mark-applied", root).addEventListener("click", async () => {
      await api("/api/applications/outcome", {
        method: "POST",
        body: JSON.stringify({ posting_id: job.posting_id, status: "applied" }),
      });
      toast(`Marked "${job.title}" Applied with auto-generated rationale!`, "ok");
      await loadDashboardJobs();
      await loadGlobalStats();
    });
    $("#btn-save-interested", root).addEventListener("click", async () => {
      await api("/api/jobs/save", {
        method: "POST",
        body: JSON.stringify({ posting_id: job.posting_id, reason: "Interested in Dashboard" }),
      });
      toast(`Saved "${job.title}" & reinforced taste model!`, "ok");
    });
    $("#btn-toggle-cmp", root).addEventListener("click", () => { toggleCompare(job.posting_id); renderInspector(job); });
    $("#btn-show-dismiss", root).addEventListener("click", () => $("#dismiss-bar", root).classList.toggle("hidden"));
    $$(".dismiss-reason", root).forEach((btn) => btn.addEventListener("click", () => dismissJob(job.posting_id, btn.dataset.reason)));
    if (prep) renderPrepStudio(job, prep);
  }

  async function generatePrep(job) {
    const slot = $("#prep-studio-slot");
    slot.classList.remove("hidden");
    slot.innerHTML = `<div class="muted">Generating single-column ATS-safe PDF, DOCX, TXT, cover letter &amp; first-contact email...</div>`;
    try {
      const pkg = await api(`/api/jobs/${encodeURIComponent(job.posting_id)}/prep`, { method: "POST" });
      state.prepCache[job.posting_id] = pkg;
      renderPrepStudio(job, pkg);
      toast("ATS-safe single-column application package ready!", "ok");
    } catch (e) {
      slot.innerHTML = `<div class="tag fail">Error: ${esc(e.message)}</div>`;
    }
  }

  function renderPrepStudio(job, pkg) {
    const slot = $("#prep-studio-slot");
    slot.classList.remove("hidden");
    slot.innerHTML = `
      <div class="card-head">
        <h3>Application Prep Studio (Single-Column ATS-Safe &bull; 100% Verified)</h3>
        <div class="btn-row">
          <a class="btn btn-primary btn-sm" href="/api/jobs/${encodeURIComponent(job.posting_id)}/resume/pdf" download>Download ATS PDF</a>
          <a class="btn btn-glacier btn-sm" href="/api/jobs/${encodeURIComponent(job.posting_id)}/resume/docx" download>DOCX</a>
          <a class="btn btn-ghost btn-sm" href="/api/jobs/${encodeURIComponent(job.posting_id)}/resume/txt" download>TXT</a>
        </div>
      </div>
      <div class="studio-tabs">
        <button class="studio-tab active" data-stab="email">First-Contact Clarifying Email</button>
        <button class="studio-tab" data-stab="cover">Tailored Cover Letter</button>
        <button class="studio-tab" data-stab="resume">Single-Column ATS Resume</button>
      </div>
      <textarea id="studio-text" class="studio-editor">${esc(pkg.clarifying_email)}</textarea>
      <div class="btn-row" style="margin-top:10px;justify-content:space-between">
        <span class="muted small">Zero fabricated credentials &bull; Zero multi-column ATS scrambling</span>
        <button class="btn btn-emerald btn-sm" id="btn-copy-studio">Copy to Clipboard</button>
      </div>`;
    const map = { email: pkg.clarifying_email, cover: pkg.cover_letter, resume: pkg.ats_resume_text };
    $$(".studio-tab", slot).forEach((t) => {
      t.addEventListener("click", () => {
        $$(".studio-tab", slot).forEach((x) => x.classList.remove("active"));
        t.classList.add("active");
        $("#studio-text", slot).value = map[t.dataset.stab];
      });
    });
    $("#btn-copy-studio", slot).addEventListener("click", async () => {
      await navigator.clipboard.writeText($("#studio-text", slot).value);
      toast("Copied to clipboard!", "ok");
    });
  }

  async function dismissJob(postingId, reason) {
    const card = $(`.job-card[data-id="${CSS.escape(postingId)}"]`);
    if (card) card.classList.add("fading");
    await api("/api/jobs/dismiss", { method: "POST", body: JSON.stringify({ posting_id: postingId, reason }) });
    toast(`Hidden immediately ("${reason}") & logged.`, "warn");
    await loadDashboardJobs();
  }

  // ---------------- VIEW 2: JOBS (ALL JOBS CHRONOLOGICAL, MOST RECENT -> OLDEST) ----------------
  async function loadAllJobsChronological() {
    const bucket = $("#all-jobs-bucket-filter").value;
    const q = $("#all-jobs-search").value;
    const qs = new URLSearchParams({ bucket, freshness: "all", include_stale: "true", sort: "newest", q });
    const data = await api(`/api/jobs?${qs.toString()}`);
    state.allJobs = data.items || [];
    const tbody = $("#all-jobs-table tbody");
    tbody.innerHTML = state.allJobs.length ? state.allJobs.map((j) => {
      const bCls = j.bucket === "apply_now" ? "fresh" : j.bucket === "stretch" ? "recent" : j.bucket === "excluded" ? "fail" : "ask";
      return `<tr>
        <td><strong>${esc(fmtDate(j.posted_at))}</strong><div class="muted small">${esc(j.age_label)}</div></td>
        <td><span class="tag ${bCls}">${esc(j.bucket.replace("_", " "))}</span></td>
        <td><strong>${Math.round(j.ev_score)}</strong></td>
        <td><strong class="accent-glacier">${esc(j.employer)}</strong>${j.hiring_unit ? `<div class="muted small">${esc(j.hiring_unit)}</div>` : ""}</td>
        <td><strong>${esc(j.title)}</strong>${j.exclusion_codes.length ? `<div class="muted small">${esc(j.exclusion_codes.join(", "))}</div>` : ""}</td>
        <td>${esc(j.location)} <span class="muted small">(${esc(j.work_arrangement)})</span></td>
        <td>${esc(fmtPay(j))}</td>
        <td>
          <div class="btn-row">
            <button class="btn btn-sm btn-ghost inspect-from-all" data-pid="${esc(j.posting_id)}" data-bkt="${esc(j.bucket)}">Inspect</button>
            <a class="btn btn-sm btn-primary" href="${esc(j.apply_url)}" target="_blank" rel="noopener">Apply</a>
          </div>
        </td>
      </tr>`;
    }).join("") : `<tr><td colspan="8" class="muted">No active jobs found. Click <strong>Run Hourly Sync Now</strong>.</td></tr>`;

    $$(".inspect-from-all", tbody).forEach((btn) => {
      btn.addEventListener("click", async () => {
        const bkt = btn.dataset.bkt;
        if (["apply_now", "stretch", "unverified"].includes(bkt)) {
          state.bucket = bkt;
          state.includeStale = true;
          $("#toggle-stale").checked = true;
          $$("#bucket-tabs .seg-btn").forEach((x) => x.classList.toggle("active", x.dataset.bucket === bkt));
        }
        state.selectedId = btn.dataset.pid;
        switchDashMode("command");
        switchView("dashboard");
      });
    });
  }

  // ---------------- VIEW 3: APPLICATIONS (TIMING, RESPONSE TIME & RATIONALE) ----------------
  async function loadApplications() {
    const data = await api("/api/applications");
    const k = data.kpis;
    $("#sb-apps-count").textContent = k.total_applications || 0;
    $("#kpi-apps-wk").innerHTML = `${k.applications_last_7d} <span class="small muted">/ ${k.target_applications_per_week}</span>`;
    $("#kpi-interviews").textContent = k.interviews_last_30d || 0;

    $("#tracker-kpis").innerHTML = [
      ["Total Applied", k.total_applications, ""],
      ["Apps This Week", `${k.applications_last_7d} / ${k.target_applications_per_week}`, "accent-amber"],
      ["Interviews / Month", k.interviews_last_30d, "accent-emerald"],
      ["Median Post &rarr; Apply", k.median_days_posting_to_apply != null ? `${k.median_days_posting_to_apply}d` : "—", "accent-glacier"],
      ["Median Days to Response", k.median_days_to_response != null ? `${k.median_days_to_response}d` : "—", "accent-emerald"],
    ].map(([l, v, c]) => `<div class="kpi-card"><div class="kpi-lbl">${l}</div><div class="kpi-val ${c}">${v}</div></div>`).join("");

    const stages = ["draft", "applied", "screen", "interview", "offer", "rejected", "no_response"];
    const apps = data.applications || [];
    $("#applications-list").innerHTML = apps.length ? apps.map((a) => `
      <div class="app-row">
        <div class="jc-top">
          <div>
            <div class="jc-emp">${esc(a.employer)}</div>
            <strong>${esc(a.title)}</strong>
          </div>
          <span class="tag applied">${esc(a.status.replace("_", " "))}</span>
        </div>
        <div class="app-timing-strip">
          <span><strong>Applied:</strong> ${esc(fmtDate(a.applied_at))}</span>
          <span>&bull;</span>
          <span><strong>Post &rarr; Apply:</strong> ${a.days_from_posting_to_apply != null ? `${a.days_from_posting_to_apply}d` : "—"}</span>
          <span>&bull;</span>
          <span><strong>Response Time:</strong> ${a.days_to_response != null ? `${a.days_to_response}d (${fmtDate(a.responded_at)})` : "Awaiting response"}</span>
        </div>
        <div class="rationale-box">
          <strong>Rationale for Applying:</strong> ${esc(a.rationale || "Aligned to validated career pivot track.")}
          <button class="btn btn-ghost btn-sm edit-rat-btn" data-pid="${esc(a.posting_id)}" data-st="${esc(a.status)}" data-rat="${esc(a.rationale || "")}" style="margin-left:8px">Edit</button>
        </div>
        <div class="stage-row">
          ${stages.map((st) => `
            <button class="stage-btn ${a.status === st ? "active" : ""}" data-app-pid="${esc(a.posting_id)}" data-stage="${st}">
              ${st.replace("_", " ")}
            </button>`).join("")}
        </div>
      </div>`).join("") : `<div class="muted small">No applications tracked yet. Click <strong>Mark Applied</strong> on Dashboard or <strong>+ Log External Application</strong>.</div>`;

    $$("[data-app-pid]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api("/api/applications/outcome", {
          method: "POST",
          body: JSON.stringify({ posting_id: btn.dataset.appPid, status: btn.dataset.stage }),
        });
        toast(`Updated status to "${btn.dataset.stage}"`, "ok");
        loadApplications();
      });
    });

    $$(".edit-rat-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        openModal("Edit Application Rationale", `
          <form id="edit-rat-form" style="display:flex;flex-direction:column;gap:10px">
            <textarea class="input" name="rationale" rows="4">${esc(btn.dataset.rat)}</textarea>
            <button class="btn btn-primary" type="submit">Save Rationale</button>
          </form>`);
        $("#edit-rat-form").addEventListener("submit", async (e) => {
          e.preventDefault();
          const rat = new FormData(e.target).get("rationale");
          await api("/api/applications/outcome", {
            method: "POST",
            body: JSON.stringify({ posting_id: btn.dataset.pid, status: btn.dataset.st, rationale: rat }),
          });
          closeModal();
          toast("Rationale updated!", "ok");
          loadApplications();
        });
      });
    });

    const rates = data.base_rates || {};
    $("#base-rates-list").innerHTML = Object.entries(rates).map(([kName, prob]) => `
      <div class="ev-bar-item">
        <div class="ev-bar-top"><span>${esc(kName.replace(/_/g, " "))}</span><strong class="accent-glacier">${(Number(prob)*100).toFixed(1)}%</strong></div>
        <div class="ev-track"><div class="ev-fill" style="width:${Math.round(Number(prob)*100)}%"></div></div>
      </div>`).join("");
  }

  // ---------------- VIEW 4: SETTINGS ----------------
  async function loadSettings() {
    const [snap, cfg] = await Promise.all([api("/api/status"), api("/api/settings")]);
    state.snapshot = snap;
    $("#snapshot-timestamp").textContent = `Updated ${snap.generated_at}`;
    $("#settings-kpis").innerHTML = [
      ["Rules Version", `v${cfg.rules_version}`, "accent-glacier"],
      ["Salary Floors", `$${(cfg.private_remote_floor_usd/1000).toFixed(0)}k / $${(cfg.ky_public_floor_usd/1000).toFixed(0)}k KY`, "accent-amber"],
      ["Hourly Research", `Every ${cfg.hourly_refresh_minutes}m`, "accent-emerald"],
      ["SQLite DB Size", `${snap.db_size_mb} MB`, ""],
      ["Tailscale Guard", cfg.tailscale_guard_active ? "Locked" : "Localhost Only", cfg.tailscale_guard_active ? "accent-emerald" : "accent-glacier"],
    ].map(([l, v, c]) => `<div class="kpi-card"><div class="kpi-lbl">${l}</div><div class="kpi-val ${c}">${esc(v)}</div></div>`).join("");

    const tbody = $("#coverage-table tbody");
    const segs = snap.coverage_by_segment || [];
    tbody.innerHTML = segs.length ? segs.map((s) => {
      const pct = s.employers_known ? Math.round((s.boards_readable / s.employers_known) * 100) : 0;
      return `<tr>
        <td><strong>${esc(s.segment)}</strong></td><td>${s.employers_known}</td>
        <td class="accent-emerald">${s.boards_readable}</td>
        <td class="${s.boards_blocked ? "accent-amber" : "muted"}">${s.boards_blocked}</td>
        <td>${s.postings_last_24h}</td><td>${s.total_postings_seen}</td><td>${pct}%</td>
      </tr>`;
    }).join("") : `<tr><td colspan="7" class="muted">No segments synced yet.</td></tr>`;

    $("#snapshot-json").textContent = JSON.stringify(snap, null, 2);
  }

  // ---------------- Calibrate & Policy Shadow Diff (Inside Dashboard) ----------------
  async function loadCalibrate() {
    const data = await api("/api/measure/sample?size=30");
    state.sample = data.sample || [];
    state.sampleIndex = 0;
    renderMeasureMetrics(data.metrics);
    renderLabelStage();
  }

  function renderMeasureMetrics(m) {
    const prec = m.apply_now_precision != null ? `${(m.apply_now_precision * 100).toFixed(1)}%` : "—";
    const fnr = m.false_negative_hide_rate != null ? `${(m.false_negative_hide_rate * 100).toFixed(1)}%` : "—";
    $("#measure-kpis").innerHTML = [
      ["Apply Now Precision", prec, "accent-emerald"],
      ["False-Negative Hide Rate", fnr, "accent-amber"],
      ["Total Labels", m.total_labels || 0, "accent-glacier"],
      ["Hidden Would-Apply", m.hidden_would_apply || 0, ""],
    ].map(([l, v, c]) => `<div class="kpi-card"><div class="kpi-lbl">${l}</div><div class="kpi-val ${c}">${v}</div></div>`).join("");

    const rules = Object.entries(m.hidden_by_rule || {});
    $("#hidden-by-rule-chart").innerHTML = rules.length ? rules.map(([rule, cnt]) => `
      <div class="ev-bar-item">
        <div class="ev-bar-top"><span>${esc(rule)}</span><strong>${cnt}</strong></div>
        <div class="ev-track"><div class="ev-fill" style="width:${Math.min(100, cnt * 20)}%"></div></div>
      </div>`).join("") : `<div class="muted small">Zero hidden would-apply postings recorded yet.</div>`;
  }

  function renderLabelStage() {
    const rem = state.sample.length - state.sampleIndex;
    $("#sample-progress").textContent = `${Math.max(0, rem)} left`;
    const slot = $("#labeling-stage");
    if (rem <= 0) {
      slot.innerHTML = `<div class="label-card muted" style="text-align:center;padding:22px">Weekly stratified sample complete!</div>`;
      return;
    }
    const item = state.sample[state.sampleIndex];
    slot.innerHTML = `
      <div class="label-card">
        <div class="jc-top"><span class="jc-emp">${esc(item.employer || "Unverified")}</span><span class="tag">${esc(item.stratum)}</span></div>
        <h3 style="margin:6px 0">${esc(item.title)}</h3>
        <div class="muted small" style="margin-bottom:10px">${esc(item.location)} &bull; EV ${item.ev_score} &bull; ${esc(item.freshness_tier)}</div>
        ${item.exclusion_codes.length ? `<div style="margin-bottom:10px"><span class="tag fail">Excluded: ${esc(item.exclusion_codes.join(", "))}</span></div>` : ""}
        <input id="label-reason" class="input" placeholder="Optional reason" style="margin-bottom:11px"/>
        <div class="btn-row">
          <button class="btn btn-emerald" id="btn-lbl-yes">1 &bull; Would Apply</button>
          <button class="btn btn-rose" id="btn-lbl-no">2 &bull; Wouldn't Apply</button>
          <a class="btn btn-ghost btn-sm" href="${esc(item.url)}" target="_blank" rel="noopener">Inspect &nearr;</a>
        </div>
      </div>`;
    $("#btn-lbl-yes").addEventListener("click", () => submitLabel(item.posting_id, "would_apply"));
    $("#btn-lbl-no").addEventListener("click", () => submitLabel(item.posting_id, "wouldnt_apply"));
  }

  async function submitLabel(postingId, verdict) {
    const reason = ($("#label-reason")?.value || "").trim();
    const res = await api("/api/measure/label", { method: "POST", body: JSON.stringify({ posting_id: postingId, verdict, reason }) });
    renderMeasureMetrics(res.metrics);
    state.sampleIndex += 1;
    renderLabelStage();
    toast("Ground-truth label saved!", "ok");
  }

  async function runShadowDiff() {
    const res = await api("/api/measure/shadow-diff", {
      method: "POST",
      body: JSON.stringify({
        private_remote_floor_usd: Number($("#sl-priv-floor").value),
        ky_public_floor_usd: Number($("#sl-ky-floor").value),
        apply_now_threshold: Number($("#sl-ev-thresh").value),
        pay_unlisted_prior: Number($("#sl-pay-prior").value),
      }),
    });
    const flipsHtml = (res.flips || []).slice(0, 12).map((f) => `
      <div style="padding:7px 0;border-bottom:1px solid var(--border)">
        <strong>${esc(f.employer)}</strong> — ${esc(f.title)}<br/>
        <span class="tag">${esc(f.old_bucket)} (${f.old_ev}) &rarr; ${esc(f.new_bucket)} (${f.new_ev})</span>
      </div>`).join("");
    $("#shadow-diff-output").innerHTML = `<div class="tag ask" style="margin-bottom:8px">${esc(res.summary)}</div>${flipsHtml || '<div class="muted small">Zero verdicts flipped.</div>'}`;
  }

  // ---------------- Compare, Modals, Live Sync ----------------
  function toggleCompare(id) {
    const idx = state.compareIds.indexOf(id);
    if (idx >= 0) state.compareIds.splice(idx, 1);
    else if (state.compareIds.length < 3) state.compareIds.push(id);
    else toast("Compare tray holds up to 3 roles.", "warn");
    const tray = $("#compare-tray");
    tray.classList.toggle("hidden", state.compareIds.length === 0);
    $("#compare-tray-label").textContent = `${state.compareIds.length} role${state.compareIds.length > 1 ? "s" : ""} selected`;
    renderJobList();
  }

  function openModal(title, html) {
    $("#modal-title").textContent = title;
    $("#modal-body").innerHTML = html;
    $("#modal-backdrop").classList.remove("hidden");
  }
  function closeModal() { $("#modal-backdrop").classList.add("hidden"); }

  function openExternalAppModal() {
    openModal("Log External Application", `
      <form id="ext-app-form" style="display:flex;flex-direction:column;gap:10px">
        <input class="input" name="employer" placeholder="Employer Name" required />
        <input class="input" name="title" placeholder="Role Title" required />
        <input class="input" name="url" placeholder="Official Posting URL" value="https://" />
        <input class="input" name="location" placeholder="Location" value="Remote - US" />
        <textarea class="input" name="notes" rows="3" placeholder="Why did you apply / notes?"></textarea>
        <button class="btn btn-primary" type="submit">Save to Applications</button>
      </form>`);
    $("#ext-app-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      await api("/api/applications/external", { method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(e.target).entries())) });
      closeModal();
      toast("External application tracked!", "ok");
      loadGlobalStats();
      if (state.view === "applications") loadApplications();
    });
  }

  async function triggerFullSync() {
    const btn = $("#btn-sync-now");
    btn.classList.add("syncing"); btn.disabled = true;
    toast("Running hourly research sync (adding new jobs & removing closed ones)...", "warn");
    try {
      const res = await api("/api/ops/sync?max_employers=200", { method: "POST" });
      state.nextSyncMinutes = 60;
      toast(`Synced ${res.discovered} found, ${res.removed_closed || 0} closed removed!`, "ok");
      await loadGlobalStats();
      if (state.view === "dashboard") await loadDashboardJobs();
      if (state.view === "jobs") await loadAllJobsChronological();
      if (state.view === "settings") await loadSettings();
    } catch (err) {
      toast(`Sync error: ${err.message}`, "warn");
    } finally {
      btn.classList.remove("syncing"); btn.disabled = false;
    }
  }

  async function loadGlobalStats() {
    try {
      const [appsData, health] = await Promise.all([api("/api/applications"), api("/api/health")]);
      $("#sb-ready-count").textContent = health.funnel?.apply_now || 0;
      $("#sb-apps-count").textContent = appsData.kpis?.total_applications || 0;
      $("#kpi-apps-wk").innerHTML = `${appsData.kpis?.applications_last_7d || 0} <span class="small muted">/ 5-10</span>`;
      $("#kpi-interviews").textContent = appsData.kpis?.interviews_last_30d || 0;
    } catch (_) {}
  }

  function wire() {
    $$(".sb-item").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.view)));
    $$("#dash-mode-tabs .seg-btn").forEach((b) => b.addEventListener("click", () => switchDashMode(b.dataset.dmode)));

    $$("[data-jump-bucket]").forEach((el) => el.addEventListener("click", () => {
      state.bucket = el.dataset.jumpBucket;
      $$("#bucket-tabs .seg-btn").forEach((x) => x.classList.toggle("active", x.dataset.bucket === state.bucket));
      switchDashMode("command");
      loadDashboardJobs();
    }));
    $$("[data-jump-view]").forEach((el) => el.addEventListener("click", () => switchView(el.dataset.jumpView)));

    $$("#bucket-tabs .seg-btn").forEach((b) => b.addEventListener("click", () => {
      $$("#bucket-tabs .seg-btn").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      state.bucket = b.dataset.bucket;
      loadDashboardJobs();
    }));
    $$("#freshness-pills .pill").forEach((p) => p.addEventListener("click", () => {
      $$("#freshness-pills .pill").forEach((x) => x.classList.remove("active"));
      p.classList.add("active");
      state.freshness = p.dataset.fresh;
      loadDashboardJobs();
    }));
    $$("#track-pills .pill").forEach((p) => p.addEventListener("click", () => {
      $$("#track-pills .pill").forEach((x) => x.classList.remove("active"));
      p.classList.add("active");
      state.track = p.dataset.track;
      loadDashboardJobs();
    }));

    $("#pay-filter").addEventListener("change", (e) => { state.minPay = Number(e.target.value); loadDashboardJobs(); });
    $("#sort-select").addEventListener("change", (e) => { state.sort = e.target.value; loadDashboardJobs(); });
    $("#toggle-stale").addEventListener("change", (e) => { state.includeStale = e.target.checked; loadDashboardJobs(); });

    let stTimer = null;
    $("#search-input").addEventListener("input", (e) => { clearTimeout(stTimer); stTimer = setTimeout(() => { state.q = e.target.value; loadDashboardJobs(); }, 150); });
    $("#all-jobs-search").addEventListener("input", () => { clearTimeout(stTimer); stTimer = setTimeout(loadAllJobsChronological, 150); });
    $("#all-jobs-bucket-filter").addEventListener("change", loadAllJobsChronological);

    $("#btn-sync-now").addEventListener("click", triggerFullSync);
    $("#btn-jobs-refresh").addEventListener("click", triggerFullSync);
    $("#btn-log-ext").addEventListener("click", openExternalAppModal);
    $("#btn-apps-add-ext").addEventListener("click", openExternalAppModal);
    $("#modal-close").addEventListener("click", closeModal);
    $("#modal-backdrop").addEventListener("click", (e) => { if (e.target.id === "modal-backdrop") closeModal(); });
    $("#btn-shortcuts").addEventListener("click", () => openModal("Keyboard Shortcuts", `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;font-size:13px">
        <div><code>j</code> / <code>k</code> — Next / Previous Opportunity</div>
        <div><code>/</code> — Focus Instant Search</div>
        <div><code>p</code> — Generate ATS-Safe Prep Studio</div>
        <div><code>c</code> — Toggle Side-by-Side Compare</div>
        <div><code>1</code> / <code>2</code> — Label Would / Wouldn't Apply</div>
        <div><code>Esc</code> — Close Modal</div>
      </div>`));

    $("#btn-compare-clear").addEventListener("click", () => { state.compareIds = []; $("#compare-tray").classList.add("hidden"); renderJobList(); });
    $("#btn-compare-open").addEventListener("click", () => {
      const roles = state.compareIds.map((id) => state.jobs.find((j) => j.posting_id === id)).filter(Boolean);
      openModal("Side-by-Side Comparison", `<div class="compare-grid">${roles.map((j) => `
        <div class="card">
          <div class="jc-emp">${esc(j.employer)}</div><h4 style="margin:4px 0 8px">${esc(j.title)}</h4>
          <div><strong>EV:</strong> ${j.ev_score}</div><div><strong>Pay:</strong> ${esc(fmtPay(j))}</div>
          <div><strong>Posted:</strong> ${esc(j.age_label)}</div><div><strong>Mode:</strong> ${esc(j.work_arrangement)}</div>
          <div style="margin-top:8px"><strong>Ask at first contact:</strong><br/><span class="small muted">${j.ask_at_first_contact.length ? j.ask_at_first_contact.map(esc).join("<br/>") : "None"}</span></div>
        </div>`).join("")}</div>`);
    });

    $("#sl-priv-floor").addEventListener("input", (e) => { $("#val-priv-floor").textContent = `$${Number(e.target.value).toLocaleString()}`; });
    $("#sl-ky-floor").addEventListener("input", (e) => { $("#val-ky-floor").textContent = `$${Number(e.target.value).toLocaleString()}`; });
    $("#sl-ev-thresh").addEventListener("input", (e) => { $("#val-ev-thresh").textContent = e.target.value; });
    $("#sl-pay-prior").addEventListener("input", (e) => { $("#val-pay-prior").textContent = Number(e.target.value).toFixed(2); });
    $("#btn-run-shadow").addEventListener("click", runShadowDiff);
    $("#btn-reload-sample").addEventListener("click", loadCalibrate);

    $("#btn-health-refresh").addEventListener("click", loadSettings);
    $("#btn-reeval").addEventListener("click", async () => {
      const r = await api("/api/ops/evaluate", { method: "POST" });
      toast(`Re-evaluated ${r.evaluated} postings in ${r.elapsed_seconds}s!`, "ok");
      loadSettings();
    });
    $("#btn-backup").addEventListener("click", async () => {
      const r = await api("/api/ops/backup", { method: "POST" });
      toast(r.ok ? `Verified backup ok (${r.integrity_check})` : "Backup check failed", r.ok ? "ok" : "warn");
    });
    $("#btn-copy-snapshot").addEventListener("click", async () => {
      if (state.snapshot) {
        await navigator.clipboard.writeText(JSON.stringify(state.snapshot, null, 2));
        toast("Copied sanitized status_snapshot.json", "ok");
      }
    });

    // Hourly countdown display & auto-refresh of UI data
    setInterval(() => {
      state.nextSyncMinutes = Math.max(0, state.nextSyncMinutes - 1);
      $("#sb-sync-status").textContent = state.nextSyncMinutes === 0 ? "Refreshing hourly data..." : `Next refresh in ${state.nextSyncMinutes}m`;
      if (state.nextSyncMinutes === 0) {
        state.nextSyncMinutes = 60;
        loadGlobalStats();
        if (state.view === "dashboard") loadDashboardJobs();
        if (state.view === "jobs") loadAllJobsChronological();
      }
    }, 60000);

    document.addEventListener("keydown", (e) => {
      if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
      if (e.key === "?") { $("#btn-shortcuts").click(); return; }
      if (e.key === "/") { e.preventDefault(); $("#search-input").focus(); return; }
      if (e.key === "Escape") { closeModal(); return; }
      if (state.view === "dashboard" && state.dashMode === "command" && state.jobs.length) {
        const idx = state.jobs.findIndex((j) => j.posting_id === state.selectedId);
        if (e.key === "j") {
          const next = state.jobs[Math.min(state.jobs.length - 1, idx + 1)];
          if (next) { state.selectedId = next.posting_id; renderJobList(); renderInspector(next); }
        } else if (e.key === "k") {
          const prev = state.jobs[Math.max(0, idx - 1)];
          if (prev) { state.selectedId = prev.posting_id; renderJobList(); renderInspector(prev); }
        } else if (e.key === "p" && idx >= 0) generatePrep(state.jobs[idx]);
        else if (e.key === "c" && idx >= 0) toggleCompare(state.jobs[idx].posting_id);
      } else if (state.view === "dashboard" && state.dashMode === "calibrate") {
        const item = state.sample[state.sampleIndex];
        if (item && e.key === "1") submitLabel(item.posting_id, "would_apply");
        if (item && e.key === "2") submitLabel(item.posting_id, "wouldnt_apply");
      }
    });
  }

  wire();
  loadGlobalStats();
  loadDashboardJobs();
})();
