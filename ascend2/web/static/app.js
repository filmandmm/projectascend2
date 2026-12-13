/* Project ASCEND 2 — Clean, Responsive Career Workspace */
(() => {
  const state = {
    view: "dashboard",
    settingsTab: "system",
    bucket: "apply_now",
    freshness: "30d",
    includeStale: false,
    track: "all",
    minPay: 0,
    q: "",
    sort: "ev",
    jobs: [],
    selectedId: null,
    prepCache: {},
    sample: [],
    sampleIndex: 0,
    snapshot: null,
  };

  const TRACK_LABELS = {
    higher_ed_id: "Higher Ed",
    edtech_curriculum_pl: "Curriculum / PL",
    edtech_partnerships: "Partnerships",
    edtech_solutions: "EdTech Solutions",
    workforce_pmo_ops: "PMO / Ops",
    gov_sports_compliance_academy: "Gov / Academy",
    general_aligned: "General",
  };

  const DISMISS_REASONS = [
    "Wrong type of work",
    "Incorrect for me",
    "Customer-facing / sales",
    "Wrong industry",
    "Pay too low",
    "Not remote / location",
    "Missing credentials",
    "Bad employer",
    "Stale / closed",
  ];

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  function esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, (m) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[m]));
  }

  function fmtDate(iso) {
    if (!iso) return "Unknown";
    try {
      return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
    } catch { return iso; }
  }

  function fmtPay(job, compact = false) {
    if (job.pay_max == null) return "Pay unlisted";
    const p = job.pay_period === "hourly" ? "/hr" : job.pay_period === "monthly" ? "/mo" : "/yr";
    const f = (n) => {
      const v = Math.round(n);
      if (compact && v >= 1000 && job.pay_period !== "hourly") return `$${Math.round(v / 1000)}k`;
      return "$" + v.toLocaleString();
    };
    if (job.pay_min != null && job.pay_min !== job.pay_max) return `${f(job.pay_min)}–${f(job.pay_max)}${compact && p === "/yr" ? "" : p}`;
    return job.pay_min == null ? `Up to ${f(job.pay_max)}${compact && p === "/yr" ? "" : p}` : `${f(job.pay_max)}${compact && p === "/yr" ? "" : p}`;
  }

  function toast(msg, kind = "ok") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    $("#toast-stack").appendChild(el);
    setTimeout(() => el.remove(), 3000);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    if (res.status === 401) {
      window.location.href = "/login";
      throw new Error("Sign-in required");
    }
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }
    return res.json();
  }

  // ---------------- Theme ----------------
  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    try { localStorage.setItem("ascend2_theme", theme); } catch (_) {}
    const btn = $("#btn-theme-toggle");
    if (btn) btn.textContent = theme === "paper" ? "Dark Mode" : "Light Mode";
  }

  // ---------------- Navigation ----------------
  function switchView(view) {
    state.view = view;
    $$(".rail-link").forEach((b) => {
      const on = b.dataset.view === view;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", String(on));
    });
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
    if (view === "dashboard") loadDashboardJobs();
    if (view === "jobs") loadAllJobs();
    if (view === "applications") loadApplications();
    if (view === "settings") loadSettingsSubtab(state.settingsTab);
  }

  function loadSettingsSubtab(tab) {
    state.settingsTab = tab;
    $$("#settings-subtabs .seg").forEach((b) => b.classList.toggle("active", b.dataset.stab === tab));
    $$(".stab-panel").forEach((p) => p.classList.toggle("active", p.id === `stab-${tab}`));
    if (tab === "system") loadSettings();
    if (tab === "calibrate") loadCalibrate();
    if (tab === "taste") loadTasteBrain();
  }

  function updateFilterDot() {
    const active =
      state.freshness !== "30d" ||
      state.track !== "all" ||
      state.minPay > 0 ||
      state.sort !== "ev" ||
      state.includeStale;
    $("#active-filter-dot")?.classList.toggle("hidden", !active);
  }

  // ---------------- Dashboard Feed & Role Detail ----------------
  async function loadDashboardJobs() {
    updateFilterDot();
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

    const bc = data.bucket_counts || {};
    $("#stale-hidden-badge").textContent = `(${data.hidden_stale_count || 0})`;
    $("#cnt-apply_now").textContent = bc.apply_now || 0;
    $("#cnt-stretch").textContent = bc.stretch || 0;
    $("#cnt-unverified").textContent = bc.unverified || 0;
    $("#sb-ready-count").textContent = bc.apply_now || 0;
    $("#sb-all-jobs-count").textContent = Object.values(bc).reduce((a, b) => a + Number(b || 0), 0);

    const label = state.bucket === "apply_now" ? "ready" : state.bucket === "unverified" ? "needs check" : state.bucket;
    $("#results-summary").textContent = `${data.count} ${label} ${data.count === 1 ? "role" : "roles"}`;

    if (state.jobs.length > 0) {
      const target = state.jobs.find((j) => j.posting_id === state.selectedId) || state.jobs[0];
      state.selectedId = target.posting_id;
      renderJobList();
      renderDetail(target);
    } else {
      state.selectedId = null;
      renderJobList();
      $("#inspector-content").classList.add("hidden");
      $("#inspector-empty").classList.remove("hidden");
    }
  }

  function renderJobList() {
    const root = $("#job-list");
    if (!state.jobs.length) {
      root.innerHTML = `<div class="card muted small" style="text-align:center;padding:28px 18px">No matching roles. Try clearing a filter or clicking <strong>Refresh Jobs</strong>.</div>`;
      return;
    }

    root.innerHTML = state.jobs.map((j) => {
      const sel = j.posting_id === state.selectedId ? "selected" : "";
      const freshCls = j.freshness_tier === "fresh" ? "fresh" : "";
      const score = Math.round(Number(j.ev_score) || 0);
      const pillCls = score >= 75 ? "" : score >= 55 ? "mid" : "ask";
      const locShort = (j.work_arrangement === "remote" ? "Remote" : j.location || "Location TBD");
      return `
        <div class="job-card ${sel}" data-id="${esc(j.posting_id)}">
          <div class="jc-top">
            <span class="jc-emp">${esc(j.employer)}</span>
            <span class="jc-age ${freshCls}">${esc(j.age_label)}</span>
          </div>
          <div class="jc-title">${esc(j.title)}</div>
          <div class="jc-foot">
            <span class="jc-meta">${esc(locShort)} &middot; ${esc(fmtPay(j, true))}</span>
            <span class="match-pill ${pillCls}">${score}%</span>
          </div>
        </div>`;
    }).join("");

    $$(".job-card", root).forEach((card) => {
      card.addEventListener("click", () => {
        const job = state.jobs.find((x) => x.posting_id === card.dataset.id);
        if (!job) return;
        state.selectedId = job.posting_id;
        $$(".job-card.selected", root).forEach((el) => el.classList.remove("selected"));
        card.classList.add("selected");
        renderDetail(job);
        $("#job-inspector").classList.add("mobile-open");
      });
    });
  }

  function renderDetail(job) {
    $("#inspector-empty").classList.add("hidden");
    const root = $("#inspector-content");
    root.classList.remove("hidden");

    const b = job.ev_breakdown || {};
    const prep = state.prepCache[job.posting_id];
    const trackLabel = TRACK_LABELS[job.track_id] || "General";
    const score = Math.round(Number(job.ev_score) || 0);
    const fitReasons = b.fit_reasons || [];
    const asks = job.ask_at_first_contact || [];

    const fitHtml = fitReasons.length
      ? `<ul class="fit-list">${fitReasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>`
      : `<p class="muted small" style="margin:0">Aligned with your verified background and target tracks.</p>`;

    const askHtml = asks.length
      ? `<div class="ask-callout">
           <div class="ask-title">Confirm at first contact</div>
           <ul class="ask-list">${asks.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>
         </div>`
      : "";

    const condHtml = (job.conditions || []).map((c) => {
      const st = String(c.state || "").toLowerCase();
      return `
        <div class="ev-row">
          <div class="ev-top">
            <span class="ev-name">${esc(c.name.replace(/_/g, " "))}</span>
            <span class="pill ${esc(st)}">${esc(c.state)}</span>
          </div>
          <div class="ev-reason">${esc(c.reason)}</div>
          ${c.quote ? `<div class="ev-quote">&ldquo;${esc(c.quote)}&rdquo;</div>` : ""}
        </div>`;
    }).join("");

    root.innerHTML = `
      <button class="btn btn-ghost btn-sm mobile-back" id="btn-mobile-back">&larr; Back to feed</button>

      <div class="role-kicker">
        <span class="role-company">${esc(job.employer)}${job.hiring_unit ? ` &middot; ${esc(job.hiring_unit)}` : ""}</span>
        <span class="pill pass">${score}% match</span>
        <span class="pill">${esc(trackLabel)}</span>
      </div>

      <h1 class="role-title">${esc(job.title)}</h1>

      <div class="facts-strip">
        <div class="fact">
          <span class="fact-lbl">Compensation</span>
          <span class="fact-val">${esc(fmtPay(job))}</span>
        </div>
        <div class="fact">
          <span class="fact-lbl">Location</span>
          <span class="fact-val">${esc(job.location)}</span>
        </div>
        <div class="fact">
          <span class="fact-lbl">Arrangement</span>
          <span class="fact-val" style="text-transform:capitalize">${esc(job.work_arrangement)}</span>
        </div>
        <div class="fact">
          <span class="fact-lbl">Posted</span>
          <span class="fact-val">${esc(job.age_label)} <span class="muted small" style="font-weight:500">(${esc(fmtDate(job.posted_at))})</span></span>
        </div>
      </div>

      <div class="action-bar">
        <a class="btn btn-primary" href="${esc(job.apply_url)}" target="_blank" rel="noopener">Apply Now &nearr;</a>
        <button class="btn btn-soft" id="btn-prep-pkg">${prep ? "Refresh Prep" : "Prep Resume &amp; Cover"}</button>
        <button class="btn btn-ghost" id="btn-mark-applied">${job.app_status === "applied" ? "Applied &#10003;" : "Mark Applied"}</button>
        <button class="btn btn-ghost" id="btn-save-interested">&#9734; Save</button>
        <button class="btn btn-rose" id="btn-show-dismiss">Not for me</button>
      </div>

      <div id="dismiss-strip" class="dismiss-strip hidden">
        <span class="dismiss-label">Hide this role — what's off?</span>
        <div class="dismiss-chips">
          ${DISMISS_REASONS.map(
            (r) => `<button class="btn btn-sm btn-rose dismiss-reason" data-reason="${esc(r)}">${esc(r)}</button>`
          ).join("")}
        </div>
        <div class="dismiss-custom-row">
          <input id="dismiss-custom-input" class="input" type="text" maxlength="120" placeholder="Other reason..." aria-label="Custom dismiss reason" />
          <button class="btn btn-sm btn-rose" id="btn-dismiss-custom" type="button">Hide</button>
        </div>
      </div>

      <div id="prep-studio-slot" class="card ${prep ? "" : "hidden"}"></div>

      <div class="card">
        <div class="card-head"><h3>Why this matches</h3></div>
        ${fitHtml}
        ${askHtml}
      </div>

      <details class="card">
        <summary class="details-summary">Verified posting checks &amp; quotes (${(job.conditions || []).length})</summary>
        <div class="ev-list">${condHtml}</div>
      </details>
    `;

    $("#btn-mobile-back", root)?.addEventListener("click", () => $("#job-inspector").classList.remove("mobile-open"));
    $("#btn-prep-pkg", root).addEventListener("click", () => generatePrep(job));
    $("#btn-mark-applied", root).addEventListener("click", async () => {
      await api("/api/applications/outcome", { method: "POST", body: JSON.stringify({ posting_id: job.posting_id, status: "applied" }) });
      toast(`Marked "${job.title}" as Applied!`, "ok");
      await loadDashboardJobs();
      await loadGlobalStats();
    });
    $("#btn-save-interested", root).addEventListener("click", async (e) => {
      await api("/api/jobs/save", { method: "POST", body: JSON.stringify({ posting_id: job.posting_id, reason: "Interested" }) });
      e.currentTarget.innerHTML = "&#9733; Saved";
      e.currentTarget.classList.add("btn-amber");
      toast(`Saved "${job.title}"`, "ok");
    });
    $("#btn-show-dismiss", root).addEventListener("click", () => {
      const strip = $("#dismiss-strip", root);
      strip.classList.toggle("hidden");
      if (!strip.classList.contains("hidden")) $("#dismiss-custom-input", root)?.focus();
    });
    $$(".dismiss-reason", root).forEach((btn) => btn.addEventListener("click", () => dismissJob(job.posting_id, btn.dataset.reason)));
    const submitCustom = () => {
      const val = ($("#dismiss-custom-input", root)?.value || "").trim();
      dismissJob(job.posting_id, val || "Not for me");
    };
    $("#btn-dismiss-custom", root)?.addEventListener("click", submitCustom);
    $("#dismiss-custom-input", root)?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); submitCustom(); }
    });
    if (prep) renderPrepStudio(job, prep);
  }

  async function generatePrep(job) {
    const slot = $("#prep-studio-slot");
    slot.classList.remove("hidden");
    slot.innerHTML = `<div class="muted small">Drafting single-column ATS resume, cover letter, and clarifying email...</div>`;
    try {
      const pkg = await api(`/api/jobs/${encodeURIComponent(job.posting_id)}/prep`, { method: "POST" });
      state.prepCache[job.posting_id] = pkg;
      renderPrepStudio(job, pkg);
      toast("Application package ready", "ok");
    } catch (err) {
      slot.innerHTML = `<div class="c-rose small">Could not build package: ${esc(err.message)}</div>`;
    }
  }

  function renderPrepStudio(job, pkg) {
    const slot = $("#prep-studio-slot");
    slot.classList.remove("hidden");
    slot.innerHTML = `
      <div class="card-head">
        <h3>Application Package</h3>
        <div class="btn-row">
          <a class="btn btn-primary btn-sm" href="/api/jobs/${encodeURIComponent(job.posting_id)}/resume/pdf" download>PDF</a>
          <a class="btn btn-ghost btn-sm" href="/api/jobs/${encodeURIComponent(job.posting_id)}/resume/docx" download>DOCX</a>
          <a class="btn btn-ghost btn-sm" href="/api/jobs/${encodeURIComponent(job.posting_id)}/resume/txt" download>TXT</a>
        </div>
      </div>
      <div class="studio-tabs">
        <button class="stab active" data-ptab="resume">Resume</button>
        <button class="stab" data-ptab="cover">Cover Letter</button>
        <button class="stab" data-ptab="email">First-Contact Email</button>
        <button class="btn btn-ghost btn-sm" id="btn-copy-prep" style="margin-left:auto">Copy</button>
      </div>
      <textarea class="studio-textarea" id="prep-textarea" readonly></textarea>
    `;
    const map = { resume: pkg.ats_resume_text, cover: pkg.cover_letter, email: pkg.clarifying_email };
    const ta = $("#prep-textarea", slot);
    ta.value = map.resume || "";
    $$(".stab", slot).forEach((tab) => tab.addEventListener("click", () => {
      $$(".stab", slot).forEach((x) => x.classList.remove("active"));
      tab.classList.add("active");
      ta.value = map[tab.dataset.ptab] || "";
    }));
    $("#btn-copy-prep", slot).addEventListener("click", async () => {
      await navigator.clipboard.writeText(ta.value);
      toast("Copied to clipboard", "ok");
    });
  }

  async function dismissJob(postingId, reason) {
    const idx = state.jobs.findIndex((j) => j.posting_id === postingId);
    const nextJob = state.jobs[idx + 1] || state.jobs[idx - 1] || null;
    const card = $(`.job-card[data-id="${CSS.escape(postingId)}"]`);
    if (card) card.classList.add("fading");
    await api("/api/jobs/dismiss", { method: "POST", body: JSON.stringify({ posting_id: postingId, reason }) });
    state.selectedId = nextJob ? nextJob.posting_id : null;
    toast(`Hidden ("${reason}")`, "warn");
    $("#job-inspector").classList.remove("mobile-open");
    await loadDashboardJobs();
    await loadGlobalStats();
  }

  // ---------------- All Jobs Table ----------------
  async function loadAllJobs() {
    const q = ($("#all-jobs-search")?.value || "").trim();
    const bucket = $("#all-jobs-bucket-filter")?.value || "all";
    const qs = new URLSearchParams({ bucket, freshness: "all", include_stale: "true", sort: "newest", q });
    const data = await api(`/api/jobs?${qs.toString()}`);
    const tbody = $("#all-jobs-table tbody");
    const items = data.items || [];
    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="8" class="muted" style="text-align:center;padding:24px">No roles found.</td></tr>`;
      return;
    }
    tbody.innerHTML = items.map((j) => {
      const bCls = j.bucket === "apply_now" ? "pass" : j.bucket === "excluded" ? "fail" : "unknown";
      const bLbl = j.bucket === "apply_now" ? "Ready" : j.bucket === "unverified" ? "Check" : j.bucket;
      return `
        <tr>
          <td><strong>${esc(j.age_label)}</strong><div class="muted small">${esc(fmtDate(j.posted_at))}</div></td>
          <td><span class="pill ${bCls}">${esc(bLbl)}</span></td>
          <td><strong>${Math.round(j.ev_score)}%</strong></td>
          <td>${esc(j.employer)}</td>
          <td><strong>${esc(j.title)}</strong></td>
          <td class="small">${esc(j.location)}</td>
          <td class="small">${esc(fmtPay(j, true))}</td>
          <td><a class="btn btn-ghost btn-sm" href="${esc(j.apply_url)}" target="_blank" rel="noopener">Open &nearr;</a></td>
        </tr>`;
    }).join("");
  }

  // ---------------- Applications Tracker ----------------
  async function loadApplications() {
    const data = await api("/api/applications");
    const k = data.kpis || {};
    $("#tracker-kpis").innerHTML = [
      ["Total Applied", k.total_applications || 0, ""],
      ["This Week", `${k.applications_last_7d || 0} / 5–10`, "c-accent"],
      ["Interviews (30d)", k.interviews_last_30d || 0, "c-accent"],
      ["Avg Speed to Apply", k.avg_days_to_apply != null ? `${k.avg_days_to_apply}d` : "—", ""],
      ["Avg Response", k.avg_days_to_response != null ? `${k.avg_days_to_response}d` : "—", ""],
    ].map(([l, v, c]) => `<div class="stat-card"><div class="stat-lbl">${l}</div><div class="stat-val ${c}">${esc(v)}</div></div>`).join("");

    const sr = data.search_rationale;
    const srBody = $("#search-rationale-body");
    if (sr && srBody) {
      const archHtml = (sr.archetypes || []).map((ar) => `
        <div class="arch-card">
          <div class="arch-top">
            <strong>${esc(ar.name)}</strong>
            <span class="pill pass">${ar.count} ${ar.count === 1 ? "app" : "apps"}</span>
          </div>
          <p class="small muted" style="margin:5px 0 8px">${esc(ar.why)}</p>
          <div class="arch-signals">${(ar.search_signals || []).map((s) => `<span class="pill">${esc(s)}</span>`).join("")}</div>
        </div>`).join("");
      srBody.innerHTML = `
        <p class="rationale-thesis">${esc(sr.thesis)}</p>
        <div class="arch-grid">${archHtml}</div>
        <div class="excl-note"><strong>Filtered out of search:</strong> ${(sr.exclusions_applied || []).map(esc).join(" &middot; ")}</div>
      `;
    }

    const stages = ["applied", "screen", "interview", "offer", "rejected", "no_response"];
    const stageLabels = {
      applied: "Applied",
      screen: "Screen",
      interview: "Interview",
      offer: "Offer",
      rejected: "Rejected",
      no_response: "No Response",
    };
    const apps = data.applications || [];
    $("#applications-list").innerHTML = apps.length
      ? apps.map((a) => `
          <div class="app-card">
            <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap">
              <div>
                <div class="jc-emp">${esc(a.employer)}</div>
                <strong style="font-size:15px">${esc(a.title)}</strong>
                <div class="muted small mt-8">Applied ${esc(fmtDate(a.applied_at || a.updated_at))}${a.notes ? ` &middot; ${esc(a.notes)}` : ""}${a.days_to_response != null ? ` &middot; Response in ${a.days_to_response}d` : ""}</div>
                ${a.rationale ? `<div class="app-rationale">${esc(a.rationale)}</div>` : ""}
              </div>
              <a class="btn btn-ghost btn-sm" href="${esc(a.url)}" target="_blank" rel="noopener">Posting &nearr;</a>
            </div>
            <div class="stage-bar">
              ${stages.map((st) => `<button class="stage-pill ${a.status === st ? "active" : ""}" data-app-pid="${esc(a.posting_id)}" data-stage="${st}">${stageLabels[st]}</button>`).join("")}
            </div>
          </div>`).join("")
      : `<div class="muted small" style="padding:18px;text-align:center">No applications tracked yet. Mark a role as Applied or log an external application.</div>`;

    $$(".stage-pill").forEach((b) => b.addEventListener("click", async () => {
      await api("/api/applications/outcome", { method: "POST", body: JSON.stringify({ posting_id: b.dataset.appPid, status: b.dataset.stage }) });
      toast(`Updated stage to "${b.dataset.stage.replace("_", " ")}"`, "ok");
      loadApplications();
      loadGlobalStats();
    }));
  }

  // ---------------- Settings & Tuning Sub-tabs ----------------
  async function loadSettings() {
    const [snap, cfg] = await Promise.all([api("/api/status"), api("/api/settings")]);
    state.snapshot = snap;
    $("#settings-kpis").innerHTML = [
      ["Salary Floor", `$${(cfg.private_remote_floor_usd / 1000).toFixed(0)}k / $${(cfg.ky_public_floor_usd / 1000).toFixed(0)}k KY`, "c-accent"],
      ["Auto Refresh", `Every ${cfg.hourly_refresh_minutes}m`, ""],
      ["Database Size", `${snap.db_size_mb} MB`, ""],
      ["Protection", cfg.password_auth_active ? "Password" : cfg.tailscale_guard_active ? "Tailscale" : "Local", "c-accent"],
    ].map(([l, v, c]) => `<div class="stat-card"><div class="stat-lbl">${l}</div><div class="stat-val ${c}">${esc(v)}</div></div>`).join("");

    const segs = snap.coverage_by_segment || [];
    $("#coverage-table tbody").innerHTML = segs.map((s) => {
      const pct = s.employers_known ? Math.round((s.boards_readable / s.employers_known) * 100) : 0;
      return `<tr>
        <td><strong>${esc(s.segment)}</strong></td><td>${s.employers_known}</td>
        <td class="c-accent">${s.boards_readable}</td><td class="${s.boards_blocked ? "c-amber" : "muted"}">${s.boards_blocked}</td>
        <td>${s.postings_last_24h}</td><td>${s.total_postings_seen}</td><td><strong>${pct}%</strong></td>
      </tr>`;
    }).join("");
    $("#snapshot-json").textContent = JSON.stringify(snap, null, 2);
  }

  async function loadCalibrate() {
    const data = await api("/api/measure/sample?size=25");
    state.sample = data.sample || [];
    state.sampleIndex = 0;
    const m = data.metrics || {};
    $("#measure-kpis").innerHTML = [
      ["Labels Logged", m.total_labels || 0, ""],
      ["Precision", m.apply_now_precision != null ? `${(m.apply_now_precision * 100).toFixed(0)}%` : "—", "c-accent"],
      ["Missed Would-Apply", m.hidden_would_apply || 0, ""],
    ].map(([l, v, c]) => `<div class="stat-card"><div class="stat-lbl">${l}</div><div class="stat-val ${c}">${esc(v)}</div></div>`).join("");

    const rules = Object.entries(m.hidden_by_rule || {});
    $("#hidden-by-rule-chart").innerHTML = rules.length
      ? rules.map(([rule, cnt]) => `<div class="bar-row"><div class="bar-top"><span>${esc(rule)}</span><strong>${cnt}</strong></div><div class="bar-track"><div class="bar-fill" style="width:${Math.min(100, cnt * 20)}%"></div></div></div>`).join("")
      : `<div class="muted small">No missed roles recorded.</div>`;

    renderCalibrateCard();
  }

  function renderCalibrateCard() {
    const rem = state.sample.length - state.sampleIndex;
    $("#sample-progress").textContent = `${Math.max(0, rem)} left`;
    const slot = $("#labeling-stage");
    if (rem <= 0) {
      slot.innerHTML = `<div class="muted small" style="padding:20px;text-align:center">Review sample complete.</div>`;
      return;
    }
    const item = state.sample[state.sampleIndex];
    slot.innerHTML = `
      <div class="app-card">
        <div class="jc-emp">${esc(item.employer || "Unverified")}</div>
        <h3 style="margin:4px 0 6px">${esc(item.title)}</h3>
        <div class="muted small" style="margin-bottom:10px">${esc(item.location)} &middot; ${Math.round(item.ev_score)}% match</div>
        <input id="label-reason" class="input" placeholder="Short note (optional)" style="margin-bottom:10px" />
        <div class="btn-row">
          <button class="btn btn-primary btn-sm" id="btn-lbl-yes">Would Apply</button>
          <button class="btn btn-rose btn-sm" id="btn-lbl-no">Skip</button>
          <a class="btn btn-ghost btn-sm" href="${esc(item.url)}" target="_blank" rel="noopener">Open &nearr;</a>
        </div>
      </div>`;
    $("#btn-lbl-yes").addEventListener("click", () => submitLabel(item.posting_id, "would_apply"));
    $("#btn-lbl-no").addEventListener("click", () => submitLabel(item.posting_id, "wouldnt_apply"));
  }

  async function submitLabel(postingId, verdict) {
    const reason = ($("#label-reason")?.value || "").trim();
    await api("/api/measure/label", { method: "POST", body: JSON.stringify({ posting_id: postingId, verdict, reason }) });
    state.sampleIndex += 1;
    renderCalibrateCard();
    toast("Saved", "ok");
  }

  async function loadTasteBrain() {
    const data = await api("/api/applications");
    const aff = data.taste_affinities || [];
    $("#taste-brain-bars").innerHTML = aff.length
      ? aff.map((t) => {
          const pct = Math.min(100, Math.max(8, Math.round(((t.multiplier - 0.82) / 0.36) * 100)));
          return `<div class="bar-row"><div class="bar-top"><span>${esc(t.feature_value.replace(/_/g, " "))}</span><strong>${t.multiplier.toFixed(2)}x</strong></div><div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div></div>`;
        }).join("")
      : `<div class="muted small">Save, apply, or hide a few roles to train your preferences.</div>`;

    const rates = data.base_rates || {};
    $("#taste-base-rates").innerHTML = Object.entries(rates).map(([k, r]) => {
      const pct = Math.round((r.effective_rate || 0) * 100);
      return `<div class="bar-row"><div class="bar-top"><span>${esc(k.replace(/_/g, " "))}</span><strong>${pct}%</strong></div><div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div></div>`;
    }).join("");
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
    const flips = (res.flips || []).slice(0, 10).map((f) =>
      `<div style="padding:8px 0;border-bottom:1px solid var(--border)"><strong>${esc(f.employer)}</strong> — ${esc(f.title)}<div class="muted small">${esc(f.old_bucket)} &rarr; ${esc(f.new_bucket)}</div></div>`
    ).join("");
    $("#shadow-diff-output").innerHTML = `<div class="pill pass" style="margin-bottom:8px">${esc(res.summary)}</div>${flips || '<div class="muted small">No roles changed.</div>'}`;
  }

  // ---------------- Modals & Sync ----------------
  function openModal(title, html) {
    $("#modal-title").textContent = title;
    $("#modal-body").innerHTML = html;
    $("#modal-backdrop").classList.remove("hidden");
  }
  function closeModal() { $("#modal-backdrop").classList.add("hidden"); }

  function openExternalAppModal() {
    openModal("Log External Application", `
      <form id="ext-app-form" style="display:flex;flex-direction:column;gap:10px">
        <input class="input" name="employer" placeholder="Company name" required />
        <input class="input" name="title" placeholder="Role title" required />
        <input class="input" name="url" placeholder="Posting URL" value="https://" />
        <input class="input" name="location" placeholder="Location" value="Remote - US" />
        <textarea class="input" name="notes" rows="3" placeholder="Notes (optional)"></textarea>
        <button class="btn btn-primary" type="submit">Save Application</button>
      </form>`);
    $("#ext-app-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      await api("/api/applications/external", { method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(e.target).entries())) });
      closeModal();
      toast("Application logged", "ok");
      loadGlobalStats();
      if (state.view === "applications") loadApplications();
    });
  }

  async function triggerSync() {
    const btn = $("#btn-sync-now");
    btn.classList.add("syncing");
    btn.disabled = true;
    $("#sync-btn-label").textContent = "Syncing...";
    try {
      const res = await api("/api/ops/sync?max_employers=220", { method: "POST" });
      toast(`Found ${res.discovered} postings`, "ok");
      await loadGlobalStats();
      if (state.view === "dashboard") await loadDashboardJobs();
      if (state.view === "jobs") await loadAllJobs();
      if (state.view === "settings") await loadSettings();
    } catch (err) {
      toast(`Sync failed: ${err.message}`, "warn");
    } finally {
      btn.classList.remove("syncing");
      btn.disabled = false;
      $("#sync-btn-label").textContent = "Refresh Jobs";
    }
  }

  async function loadGlobalStats() {
    try {
      const [appsData, health] = await Promise.all([api("/api/applications"), api("/api/health")]);
      $("#sb-ready-count").textContent = health.funnel?.apply_now || 0;
      $("#sb-apps-count").textContent = appsData.kpis?.total_applications || 0;
      $("#kpi-apps-wk").textContent = appsData.kpis?.applications_last_7d || 0;
    } catch (_) {}
  }

  // ---------------- Event Wiring ----------------
  function wire() {
    let savedTheme = "dusk";
    try { savedTheme = localStorage.getItem("ascend2_theme") || "dusk"; } catch (_) {}
    applyTheme(savedTheme);

    $$(".rail-link").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.view)));
    $$("#settings-subtabs .seg").forEach((b) => b.addEventListener("click", () => loadSettingsSubtab(b.dataset.stab)));

    $$("#bucket-tabs .seg").forEach((b) => b.addEventListener("click", () => {
      $$("#bucket-tabs .seg").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      state.bucket = b.dataset.bucket;
      loadDashboardJobs();
    }));

    // Filter popover
    const pop = $("#filter-popover");
    const fBtn = $("#btn-filters-toggle");
    fBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      const open = pop.classList.toggle("hidden");
      fBtn.setAttribute("aria-expanded", String(!open));
    });
    document.addEventListener("click", (e) => {
      if (!pop.classList.contains("hidden") && !pop.contains(e.target) && !fBtn.contains(e.target)) {
        pop.classList.add("hidden");
        fBtn.setAttribute("aria-expanded", "false");
      }
    });

    $$("#freshness-pills .chip").forEach((p) => p.addEventListener("click", () => {
      $$("#freshness-pills .chip").forEach((x) => x.classList.remove("active"));
      p.classList.add("active");
      state.freshness = p.dataset.fresh;
      loadDashboardJobs();
    }));

    $$("#track-pills .chip").forEach((p) => p.addEventListener("click", () => {
      $$("#track-pills .chip").forEach((x) => x.classList.remove("active"));
      p.classList.add("active");
      state.track = p.dataset.track;
      loadDashboardJobs();
    }));

    $("#pay-filter").addEventListener("change", (e) => { state.minPay = Number(e.target.value); loadDashboardJobs(); });
    $("#sort-select").addEventListener("change", (e) => { state.sort = e.target.value; loadDashboardJobs(); });
    $("#toggle-stale").addEventListener("change", (e) => { state.includeStale = e.target.checked; loadDashboardJobs(); });

    $("#btn-reset-filters").addEventListener("click", () => {
      state.freshness = "30d";
      state.track = "all";
      state.minPay = 0;
      state.sort = "ev";
      state.includeStale = false;
      $$("#freshness-pills .chip").forEach((x) => x.classList.toggle("active", x.dataset.fresh === "30d"));
      $$("#track-pills .chip").forEach((x) => x.classList.toggle("active", x.dataset.track === "all"));
      $("#pay-filter").value = "0";
      $("#sort-select").value = "ev";
      $("#toggle-stale").checked = false;
      loadDashboardJobs();
    });

    let tmr = null;
    $("#search-input").addEventListener("input", (e) => {
      clearTimeout(tmr);
      tmr = setTimeout(() => { state.q = e.target.value; loadDashboardJobs(); }, 140);
    });
    $("#all-jobs-search").addEventListener("input", () => { clearTimeout(tmr); tmr = setTimeout(loadAllJobs, 140); });
    $("#all-jobs-bucket-filter").addEventListener("change", loadAllJobs);

    $("#btn-theme-toggle").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") || "dusk";
      applyTheme(cur === "dusk" ? "paper" : "dusk");
    });

    $("#btn-sync-now").addEventListener("click", triggerSync);
    $("#btn-log-ext").addEventListener("click", openExternalAppModal);
    $("#btn-apps-add-ext").addEventListener("click", openExternalAppModal);
    $("#modal-close").addEventListener("click", closeModal);
    $("#modal-backdrop").addEventListener("click", (e) => { if (e.target.id === "modal-backdrop") closeModal(); });

    $("#sl-priv-floor").addEventListener("input", (e) => { $("#val-priv-floor").textContent = `$${Number(e.target.value).toLocaleString()}`; });
    $("#sl-ky-floor").addEventListener("input", (e) => { $("#val-ky-floor").textContent = `$${Number(e.target.value).toLocaleString()}`; });
    $("#sl-ev-thresh").addEventListener("input", (e) => { $("#val-ev-thresh").textContent = e.target.value; });
    $("#sl-pay-prior").addEventListener("input", (e) => { $("#val-pay-prior").textContent = Number(e.target.value).toFixed(2); });
    $("#btn-run-shadow").addEventListener("click", runShadowDiff);
    $("#btn-reload-sample").addEventListener("click", loadCalibrate);

    $("#btn-health-refresh").addEventListener("click", loadSettings);
    $("#btn-reeval").addEventListener("click", async () => {
      const r = await api("/api/ops/evaluate", { method: "POST" });
      toast(`Re-scored ${r.evaluated} roles`, "ok");
      loadSettings();
    });
    $("#btn-backup").addEventListener("click", async () => {
      const r = await api("/api/ops/backup", { method: "POST" });
      toast(r.ok ? "Backup verified" : "Backup failed", r.ok ? "ok" : "warn");
    });
    $("#btn-copy-snapshot").addEventListener("click", async () => {
      if (state.snapshot) { await navigator.clipboard.writeText(JSON.stringify(state.snapshot, null, 2)); toast("Copied JSON", "ok"); }
    });

    // Keyboard shortcuts
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeModal();
        pop.classList.add("hidden");
        return;
      }
      if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
      if (e.key === "/") { e.preventDefault(); $("#search-input")?.focus(); return; }
      if (state.view === "dashboard" && state.jobs.length) {
        const idx = state.jobs.findIndex((j) => j.posting_id === state.selectedId);
        if (e.key === "j" || e.key === "k") {
          const next = e.key === "j" ? Math.min(state.jobs.length - 1, idx + 1) : Math.max(0, idx - 1);
          const target = state.jobs[next];
          if (target) {
            state.selectedId = target.posting_id;
            renderJobList();
            renderDetail(target);
            $(`.job-card[data-id="${CSS.escape(target.posting_id)}"]`)?.scrollIntoView({ block: "nearest" });
          }
        }
        if (e.key === "p" && state.selectedId) {
          const job = state.jobs.find((j) => j.posting_id === state.selectedId);
          if (job) generatePrep(job);
        }
      }
    });
  }

  wire();
  loadGlobalStats();
  loadDashboardJobs();
})();
