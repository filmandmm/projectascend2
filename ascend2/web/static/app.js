/* Project ASCEND 2 — Original Interactive Decision Intelligence Studio */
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
    showFrontier: true,
    jobs: [],
    selectedId: null,
    compareIds: [],
    prepCache: {},
    whatIfOverrides: {},
    sample: [],
    sampleIndex: 0,
    snapshot: null,
    nextSyncMinutes: 60,
  };

  const TRACK_META = {
    higher_ed_id: { label: "Higher Ed ID", color: "#818cf8" },
    edtech_curriculum_pl: { label: "EdTech Curric/PL", color: "#2dd4bf" },
    edtech_partnerships: { label: "Partner Success", color: "#fb923c" },
    edtech_solutions: { label: "EdTech Solutions", color: "#38bdf8" },
    workforce_pmo_ops: { label: "Workforce/PMO", color: "#f472b6" },
    gov_sports_compliance_academy: { label: "Gov/Academy", color: "#a3e635" },
    general_aligned: { label: "General", color: "#94a3b8" },
  };

  const PILLAR_AXES = [
    ["building_learning_programs", "Learning Design"],
    ["enabling_partners_teams", "Partner Enablement"],
    ["structured_delivery_pmo_ops", "PMO & Delivery"],
    ["people_culture_workforce", "People & Workforce"],
    ["tech_enabled_solutions_analytics", "Tech & Analytics"],
  ];

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  function esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, (m) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[m]));
  }

  function fmtDate(iso) {
    if (!iso) return "Date unknown";
    try {
      return new Date(iso).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
    } catch { return iso; }
  }

  function fmtPay(job) {
    if (job.pay_max == null) return "Pay unlisted";
    const p = job.pay_period === "hourly" ? "/hr" : job.pay_period === "monthly" ? "/mo" : "/yr";
    const f = (n) => "$" + Math.round(n).toLocaleString();
    if (job.pay_min != null && job.pay_min !== job.pay_max) return `${f(job.pay_min)}–${f(job.pay_max)}${p}`;
    return job.pay_min == null ? `Up to ${f(job.pay_max)}${p}` : `${f(job.pay_max)}${p}`;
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

  function evRingSvg(score, size = 46) {
    const r = (size / 2) - 4;
    const circ = 2 * Math.PI * r;
    const pct = Math.max(0, Math.min(100, Number(score) || 0));
    const offset = circ * (1 - pct / 100);
    const color = pct >= 75 ? "#2dd4bf" : pct >= 55 ? "#818cf8" : "#fb923c";
    return `
      <div class="ev-ring" style="width:${size}px;height:${size}px">
        <svg width="${size}" height="${size}">
          <circle cx="${size/2}" cy="${size/2}" r="${r}" stroke="var(--border-strong)" stroke-width="3.6" fill="none"/>
          <circle cx="${size/2}" cy="${size/2}" r="${r}" stroke="${color}" stroke-width="3.6" fill="none"
            stroke-dasharray="${circ.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}" stroke-linecap="round"/>
        </svg>
        <span class="ev-ring-val" style="color:${color}">${Math.round(pct)}</span>
      </div>`;
  }

  // ---------------- Interactive 2D SVG Opportunity Frontier Scatter Plot ----------------
  function renderFrontierPlot() {
    const panel = $("#frontier-panel");
    panel.classList.toggle("hidden", !state.showFrontier);
    if (!state.showFrontier) return;
    const wrap = $("#frontier-svg-wrap");
    const items = state.jobs.slice(0, 60);
    if (!items.length) {
      wrap.innerHTML = `<div class="muted small" style="padding:18px;text-align:center">No roles in current filter to plot on the Opportunity Frontier.</div>`;
      return;
    }

    const W = 920, H = 175, padL = 42, padR = 24, padT = 16, padB = 24;
    const plotW = W - padL - padR, plotH = H - padT - padB;

    const xForAge = (age) => {
      // Fresh (0d) on the RIGHT, Older (30d) on the LEFT; Unknown parked cleanly near left edge
      const clamped = age == null ? 29 : Math.max(0, Math.min(30, Number(age)));
      return padL + ((30 - clamped) / 30) * plotW;
    };
    const yForEv = (ev) => {
      const clamped = Math.max(35, Math.min(100, Number(ev) || 40));
      return padT + ((100 - clamped) / 65) * plotH;
    };

    const gridLines = [40, 60, 80, 100].map((v) => {
      const y = yForEv(v);
      return `<line x1="${padL}" y1="${y}" x2="${W-padR}" y2="${y}" stroke="var(--border)" stroke-dasharray="3 4"/>
              <text x="${padL-6}" y="${y+3}" text-anchor="end" fill="var(--ink-2)" font-size="10">${v}</text>`;
    }).join("");

    const xTicks = [[30, "30d / Unk"], [21, "21d"], [14, "14d"], [7, "7d"], [3, "3d"], [0, "Today"]].map(([d, lbl]) => {
      const x = xForAge(d);
      return `<line x1="${x}" y1="${padT}" x2="${x}" y2="${H-padB}" stroke="var(--border)" stroke-dasharray="2 5"/>
              <text x="${x}" y="${H-6}" text-anchor="middle" fill="var(--ink-2)" font-size="10">${lbl}</text>`;
    }).join("");

    const bubbles = items.map((j, idx) => {
      const jitterX = ((idx * 17) % 13) - 6;
      const jitterY = ((idx * 11) % 9) - 4;
      const cx = Math.max(padL + 8, Math.min(W - padR - 8, xForAge(j.age_days) + jitterX));
      const cy = Math.max(padT + 8, Math.min(H - padB - 8, yForEv(j.ev_score) + jitterY));
      const r = j.annual_pay_max ? (j.annual_pay_max >= 110000 ? 11 : j.annual_pay_max >= 90000 ? 9 : 7.5) : 7;
      const color = (TRACK_META[j.track_id] || TRACK_META.general_aligned).color;
      const isSel = j.posting_id === state.selectedId;
      const hasAsk = (j.ask_at_first_contact || []).length > 0;
      return `
        <g class="frontier-bubble" data-fid="${esc(j.posting_id)}">
          ${isSel ? `<circle cx="${cx}" cy="${cy}" r="${r+6}" fill="none" stroke="var(--ink-0)" stroke-width="2" opacity="0.9"/>` : ""}
          <circle cx="${cx}" cy="${cy}" r="${r+2.5}" fill="none" stroke="${color}" stroke-width="1.3"
            ${hasAsk ? 'stroke-dasharray="3 2.5"' : ""} opacity="0.7"/>
          <circle cx="${cx}" cy="${cy}" r="${r}" fill="${color}" fill-opacity="${isSel ? 1 : 0.78}"/>
        </g>`;
    }).join("");

    wrap.innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}" role="img" aria-label="Opportunity Frontier Scatter Plot">
        ${gridLines}${xTicks}${bubbles}
      </svg>`;

    const tip = $("#frontier-tooltip");
    $$(".frontier-bubble", wrap).forEach((g) => {
      const job = state.jobs.find((x) => x.posting_id === g.dataset.fid);
      if (!job) return;
      g.addEventListener("mouseenter", (e) => {
        const rect = panel.getBoundingClientRect();
        tip.innerHTML = `
          <div class="c-teal" style="font-weight:700;font-size:11px">${esc(job.employer)}</div>
          <div style="font-weight:700">${esc(job.title)}</div>
          <div class="muted small">EV ${job.ev_score} &bull; ${esc(job.age_label)} &bull; ${esc(fmtPay(job))}</div>`;
        tip.style.left = `${Math.min(rect.width - 260, Math.max(12, e.clientX - rect.left + 12))}px`;
        tip.style.top = `${Math.max(10, e.clientY - rect.top - 56)}px`;
        tip.classList.remove("hidden");
      });
      g.addEventListener("mouseleave", () => tip.classList.add("hidden"));
      g.addEventListener("click", () => {
        state.selectedId = job.posting_id;
        renderFrontierPlot();
        renderJobList();
        renderInspector(job);
      });
    });
  }

  // ---------------- 5-Pillar Interactive SVG Taste Radar ----------------
  function renderPillarRadarSvg(job) {
    const activePillars = new Set((job.ev_breakdown?.pillars) || []);
    const fit = Number(job.ev_breakdown?.fit_score || 60);
    const cx = 115, cy = 96, maxR = 64;
    const vals = PILLAR_AXES.map(([key]) => activePillars.has(key) ? Math.min(1, 0.78 + (fit / 450)) : 0.24);

    const rings = [0.33, 0.66, 1.0].map((scale) => {
      const pts = PILLAR_AXES.map((_, i) => {
        const ang = (-Math.PI / 2) + (i * 2 * Math.PI / PILLAR_AXES.length);
        return `${(cx + Math.cos(ang) * maxR * scale).toFixed(1)},${(cy + Math.sin(ang) * maxR * scale).toFixed(1)}`;
      }).join(" ");
      return `<polygon points="${pts}" fill="none" stroke="var(--border-strong)" stroke-width="1"/>`;
    }).join("");

    const axes = PILLAR_AXES.map(([, label], i) => {
      const ang = (-Math.PI / 2) + (i * 2 * Math.PI / PILLAR_AXES.length);
      const x2 = cx + Math.cos(ang) * maxR;
      const y2 = cy + Math.sin(ang) * maxR;
      const lx = cx + Math.cos(ang) * (maxR + 18);
      const ly = cy + Math.sin(ang) * (maxR + 14);
      const anchor = Math.abs(Math.cos(ang)) < 0.2 ? "middle" : Math.cos(ang) > 0 ? "start" : "end";
      return `<line x1="${cx}" y1="${cy}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="var(--border)"/>
              <text x="${lx.toFixed(1)}" y="${(ly+3).toFixed(1)}" text-anchor="${anchor}" fill="var(--ink-1)" font-size="9.5" font-weight="600">${label}</text>`;
    }).join("");

    const polyPts = vals.map((v, i) => {
      const ang = (-Math.PI / 2) + (i * 2 * Math.PI / PILLAR_AXES.length);
      return `${(cx + Math.cos(ang) * maxR * v).toFixed(1)},${(cy + Math.sin(ang) * maxR * v).toFixed(1)}`;
    }).join(" ");

    return `
      <svg viewBox="0 0 230 192" width="230" height="192" role="img" aria-label="5-Pillar Taste Radar">
        ${rings}${axes}
        <polygon points="${polyPts}" fill="var(--teal)" fill-opacity="0.24" stroke="var(--teal)" stroke-width="2"/>
      </svg>`;
  }

  // ---------------- Navigation ----------------
  function switchView(viewName) {
    state.view = viewName;
    $$(".rail-link").forEach((b) => {
      const on = b.dataset.view === viewName;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${viewName}`));
    if (viewName === "dashboard") {
      loadDashboardJobs();
      if (state.dashMode === "calibrate") loadCalibrate();
      if (state.dashMode === "taste") loadTasteBrain();
    }
    if (viewName === "jobs") loadAllJobsChronological();
    if (viewName === "applications") loadApplications();
    if (viewName === "settings") loadSettings();
  }

  function switchDashMode(mode) {
    state.dashMode = mode;
    $$("#dash-mode-tabs .dock-btn").forEach((b) => b.classList.toggle("active", b.dataset.dmode === mode));
    $$(".dmode").forEach((s) => s.classList.toggle("active", s.id === `dmode-${mode}`));
    if (mode === "calibrate") loadCalibrate();
    if (mode === "taste") loadTasteBrain();
  }

  // ---------------- Dashboard Action Canvas ----------------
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
    $("#stale-hidden-badge").textContent = `(${data.hidden_stale_count || 0})`;
    const bc = data.bucket_counts || {};
    $("#cnt-apply_now").textContent = bc.apply_now || 0;
    $("#cnt-stretch").textContent = bc.stretch || 0;
    $("#cnt-unverified").textContent = bc.unverified || 0;
    $("#sb-ready-count").textContent = bc.apply_now || 0;
    $("#kpi-apply-now").textContent = bc.apply_now || 0;
    $("#kpi-stretch").textContent = bc.stretch || 0;
    $("#sb-all-jobs-count").textContent = Object.values(bc).reduce((a, b) => a + Number(b || 0), 0);

    if (state.bucket === "apply_now" && state.track === "all" && !state.q) {
      $("#kpi-fresh7").textContent = state.jobs.filter((j) => j.age_days !== null && j.age_days <= 7).length;
    }

    $("#results-summary").textContent = `${data.count} ${state.bucket.replace("_", " ")} roles`;
    if (state.jobs.length > 0) {
      const target = state.jobs.find((j) => j.posting_id === state.selectedId) || state.jobs[0];
      state.selectedId = target.posting_id;
      renderFrontierPlot();
      renderJobList();
      renderInspector(target);
    } else {
      state.selectedId = null;
      renderFrontierPlot();
      renderJobList();
      $("#inspector-content").classList.add("hidden");
      $("#inspector-empty").classList.remove("hidden");
    }
  }

  function renderJobList() {
    const root = $("#job-list");
    if (!state.jobs.length) {
      root.innerHTML = `<div class="surface muted small" style="text-align:center;padding:24px">No roles match these filters. Try widening the age window or clicking <strong>Run Live Sync</strong>.</div>`;
      return;
    }
    root.innerHTML = state.jobs.map((j) => {
      const sel = j.posting_id === state.selectedId ? "selected" : "";
      const cmp = state.compareIds.includes(j.posting_id);
      const ageClass = j.freshness_tier === "fresh" ? "fresh" : j.freshness_tier === "recent" ? "recent" : "";
      const askTags = (j.ask_at_first_contact || []).slice(0, 2).map((a) => `<span class="tag ask">Ask: ${esc(a.split("—")[0].trim())}</span>`).join("");
      const expTag = j.ev_breakdown?.is_exploration_pick ? `<span class="tag explore">Explore</span>` : "";
      const tm = TRACK_META[j.track_id] || TRACK_META.general_aligned;
      return `
        <div class="job-card ${sel}" data-id="${esc(j.posting_id)}">
          ${evRingSvg(j.ev_score, 44)}
          <div>
            <div class="jc-top">
              <span class="jc-emp">${esc(j.employer)}${j.hiring_unit ? ` &middot; ${esc(j.hiring_unit)}` : ""}</span>
              <input type="checkbox" class="cmp-check" data-cmp="${esc(j.posting_id)}" ${cmp ? "checked" : ""} title="Compare side-by-side" />
            </div>
            <div class="jc-title">${esc(j.title)}</div>
            <div class="jc-meta"><span>${esc(j.location)}</span><span>&bull;</span><span>${esc(fmtPay(j))}</span></div>
            <div class="jc-badges">
              <span class="tag ${ageClass}">${esc(j.age_label)}</span>
              <span class="tag">${esc(tm.label)}</span>
              ${expTag}${askTags}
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
        renderFrontierPlot();
        renderJobList();
        renderInspector(job);
        $("#job-inspector").classList.add("mobile-open");
      });
    });
    $$(".cmp-check", root).forEach((chk) => chk.addEventListener("change", (e) => { e.stopPropagation(); toggleCompare(chk.dataset.cmp); }));
  }

  function computeSimulatedEv(job) {
    const b = job.ev_breakdown || {};
    const factors = b.uncertainty_factors || {};
    const overrides = state.whatIfOverrides[job.posting_id] || {};
    let mult = 1.0;
    for (const [k, prob] of Object.entries(factors)) mult *= overrides[k] ? 1.0 : Number(prob);
    mult = Math.max(0.62, mult);
    const val = Number(b.fit_score || 0) * Number(b.track_weight || 1) * mult * Number(b.freshness_multiplier || 1) * Number(b.arrangement_multiplier || 1) * Number(b.comp_bonus || 1) * Number(b.taste_multiplier || 1);
    return Math.min(100, Math.max(0, Math.round(val * 10) / 10));
  }

  function renderInspector(job) {
    $("#inspector-empty").classList.add("hidden");
    const root = $("#inspector-content");
    root.classList.remove("hidden");

    const b = job.ev_breakdown || {};
    const simEv = computeSimulatedEv(job);
    const delta = Math.round((simEv - job.ev_score) * 10) / 10;
    const hasWhatIf = Object.keys(b.uncertainty_factors || {}).length > 0;
    const overrides = state.whatIfOverrides[job.posting_id] || {};
    const inCompare = state.compareIds.includes(job.posting_id);
    const prep = state.prepCache[job.posting_id];
    const tm = TRACK_META[job.track_id] || TRACK_META.general_aligned;

    const whatIfHtml = hasWhatIf ? `
      <div class="whatif-card">
        <div class="whatif-hdr">Interactive What-If Sensitivity Simulator</div>
        ${Object.entries(b.uncertainty_factors).map(([k, p]) => `
          <label class="whatif-row">
            <input type="checkbox" data-whatif="${esc(k)}" ${overrides[k] ? "checked" : ""}/>
            <span>Confirm <strong>${esc(k.replace(/_/g, " "))}</strong> (${(Number(p)*100).toFixed(0)}% &rarr; 100%)</span>
          </label>`).join("")}
        <div class="whatif-delta">Projected EV: <span class="c-teal">${simEv}</span> ${delta > 0 ? `<span class="badge-chip teal">+${delta} EV</span>` : `<span class="muted small">(Baseline ${job.ev_score})</span>`}</div>
      </div>` : "";

    const condHtml = (job.conditions || []).map((c, idx) => `
      <div class="ev-item" data-cond-idx="${idx}">
        <div class="ev-item-head">
          <span class="ev-name">${esc(c.name.replace(/_/g, " "))}</span>
          <span class="st-badge st-${esc(c.state)}">${esc(c.state)}</span>
        </div>
        <div class="ev-reason">${esc(c.reason)}</div>
        ${c.quote ? `<div class="ev-quote hidden" id="quote-${idx}"><div class="verified-seal">VERBATIM SUBSTRING VERIFIED &#10003;</div><div>&ldquo;${esc(c.quote)}&rdquo;</div></div>` : ""}
      </div>`).join("");

    root.innerHTML = `
      <button class="btn btn-ghost btn-sm mobile-back" id="btn-mobile-back">&larr; Back to List</button>
      <div class="dossier-hero">
        <div class="dh-top">
          <div>
            <div class="dh-emp">${esc(job.employer)}${job.hiring_unit ? ` &bull; ${esc(job.hiring_unit)}` : ""}</div>
            <h2 class="dh-title">${esc(job.title)}</h2>
            <div class="dh-meta">
              <span>${esc(job.location)} (${esc(job.work_arrangement)})</span>
              <span><strong>${esc(fmtPay(job))}</strong></span>
              <span>Posted: <strong>${esc(job.age_label)}</strong> <span class="muted small">(${esc(fmtDate(job.posted_at))})</span></span>
              <span class="badge-chip" style="border-color:${tm.color};color:${tm.color}">${esc(tm.label)}</span>
            </div>
            ${(job.ask_at_first_contact || []).length ? `<div style="margin-top:10px;display:flex;flex-wrap:wrap;gap:6px">${job.ask_at_first_contact.map((a) => `<span class="tag ask">&#9888; ${esc(a)}</span>`).join("")}</div>` : ""}
          </div>
          ${evRingSvg(simEv, 64)}
        </div>

        <div class="dh-actions">
          <a class="btn btn-teal" href="${esc(job.apply_url)}" target="_blank" rel="noopener">Open Official Apply &nearr;</a>
          <button class="btn btn-indigo" id="btn-prep-pkg">${prep ? "Refresh Prep Studio" : "ATS-Safe Prep Studio"}</button>
          <button class="btn btn-ghost" id="btn-mark-applied">${job.app_status === "applied" ? "Applied &#10003;" : "Mark Applied"}</button>
          <button class="btn btn-coral" id="btn-save-interested">&#9733; Interested</button>
          <button class="btn btn-ghost" id="btn-toggle-cmp">${inCompare ? "In Compare &#10003;" : "+ Compare"}</button>
          <button class="btn btn-rose" id="btn-show-dismiss">Not For Me</button>
        </div>

        <div id="dismiss-strip" class="dismiss-strip hidden">
          <span class="small dismiss-label">Why not?</span>
          <div class="dismiss-chips">
            ${[
              "Wrong type of work",
              "Incorrect for me",
              "Customer-facing / sales",
              "Wrong industry",
              "Pay too low",
              "Not remote / location",
              "Missing credentials",
              "Bad employer",
              "Stale / closed",
            ].map(
              (r) => `<button class="btn btn-sm btn-rose dismiss-reason" data-reason="${esc(r)}">${esc(r)}</button>`
            ).join("")}
          </div>
          <div class="dismiss-custom-row">
            <input id="dismiss-custom-input" class="input input-sm" type="text" maxlength="120" placeholder="Other reason..." aria-label="Custom dismiss reason" />
            <button class="btn btn-sm btn-rose" id="btn-dismiss-custom" type="button">Hide</button>
          </div>
        </div>
      </div>

      <div class="dossier-grid">
        <div class="surface">
          <div class="s-head"><h3>5-Pillar Taste Radar &amp; EV</h3><span class="badge-chip teal">Explainable</span></div>
          <div class="radar-wrap">${renderPillarRadarSvg(job)}</div>
          <div class="muted small">${(b.fit_reasons || []).map((r) => `&bull; ${esc(r)}`).join("<br/>")}</div>
          ${(b.stretch_reasons || []).length ? `<div style="margin-top:8px">${b.stretch_reasons.map((s) => `<span class="tag ask">${esc(s)}</span>`).join(" ")}</div>` : ""}
          ${whatIfHtml}
        </div>

        <div class="surface">
          <div class="s-head"><h3>Glass-Box Evidence Matrix</h3><span class="muted small">Click row for verbatim quote</span></div>
          <div class="ev-list">${condHtml}</div>
        </div>
      </div>

      <div id="prep-studio-slot" class="surface mt-16 ${prep ? "" : "hidden"}"></div>
    `;

    $("#btn-mobile-back", root)?.addEventListener("click", () => $("#job-inspector").classList.remove("mobile-open"));
    $$("[data-whatif]", root).forEach((cb) => {
      cb.addEventListener("change", () => {
        state.whatIfOverrides[job.posting_id] = { ...(state.whatIfOverrides[job.posting_id] || {}), [cb.dataset.whatif]: cb.checked };
        renderInspector(job);
      });
    });
    $$(".ev-item", root).forEach((el) => el.addEventListener("click", () => $(`#quote-${el.dataset.condIdx}`, el)?.classList.toggle("hidden")));
    $("#btn-prep-pkg", root).addEventListener("click", () => generatePrep(job));
    $("#btn-mark-applied", root).addEventListener("click", async () => {
      await api("/api/applications/outcome", { method: "POST", body: JSON.stringify({ posting_id: job.posting_id, status: "applied" }) });
      toast(`Marked "${job.title}" Applied + updated taste model!`, "ok");
      await loadDashboardJobs(); await loadGlobalStats();
    });
    $("#btn-save-interested", root).addEventListener("click", async () => {
      await api("/api/jobs/save", { method: "POST", body: JSON.stringify({ posting_id: job.posting_id, reason: "Interested" }) });
      toast(`Saved "${job.title}" & reinforced taste affinities!`, "ok");
    });
    $("#btn-toggle-cmp", root).addEventListener("click", () => { toggleCompare(job.posting_id); renderInspector(job); });
    $("#btn-show-dismiss", root).addEventListener("click", () => $("#dismiss-strip", root).classList.toggle("hidden"));
    $$(".dismiss-reason", root).forEach((btn) => btn.addEventListener("click", () => dismissJob(job.posting_id, btn.dataset.reason)));
    const submitCustomDismiss = () => {
      const val = ($("#dismiss-custom-input", root)?.value || "").trim();
      dismissJob(job.posting_id, val || "Not for me");
    };
    $("#btn-dismiss-custom", root)?.addEventListener("click", submitCustomDismiss);
    $("#dismiss-custom-input", root)?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); submitCustomDismiss(); }
    });
    if (prep) renderPrepStudio(job, prep);
  }

  async function generatePrep(job) {
    const slot = $("#prep-studio-slot");
    slot.classList.remove("hidden");
    slot.innerHTML = `<div class="muted small">Building single-column ATS-safe PDF, DOCX, TXT, tailored cover letter &amp; first-contact clarifying email...</div>`;
    try {
      const pkg = await api(`/api/jobs/${encodeURIComponent(job.posting_id)}/prep`, { method: "POST" });
      state.prepCache[job.posting_id] = pkg;
      renderPrepStudio(job, pkg);
      toast("ATS-safe single-column package ready!", "ok");
    } catch (e) { slot.innerHTML = `<div class="tag fail">${esc(e.message)}</div>`; }
  }

  function renderPrepStudio(job, pkg) {
    const slot = $("#prep-studio-slot");
    slot.classList.remove("hidden");
    slot.innerHTML = `
      <div class="s-head">
        <h3>ATS-Safe Single-Column Application Studio</h3>
        <div class="btn-row">
          <a class="btn btn-teal btn-sm" href="/api/jobs/${encodeURIComponent(job.posting_id)}/resume/pdf" download>Download PDF</a>
          <a class="btn btn-indigo btn-sm" href="/api/jobs/${encodeURIComponent(job.posting_id)}/resume/docx" download>DOCX</a>
          <a class="btn btn-ghost btn-sm" href="/api/jobs/${encodeURIComponent(job.posting_id)}/resume/txt" download>TXT</a>
        </div>
      </div>
      <div class="studio-tabs">
        <button class="stab active" data-stab="email">First-Contact Email</button>
        <button class="stab" data-stab="cover">Tailored Cover Letter</button>
        <button class="stab" data-stab="resume">Single-Column Resume</button>
      </div>
      <textarea id="studio-text" class="studio-textarea">${esc(pkg.clarifying_email)}</textarea>
      <div class="btn-row" style="margin-top:10px;justify-content:space-between">
        <span class="muted small">Verified candidate facts only &bull; Zero multi-column ATS scrambling</span>
        <button class="btn btn-teal btn-sm" id="btn-copy-studio">Copy to Clipboard</button>
      </div>`;
    const map = { email: pkg.clarifying_email, cover: pkg.cover_letter, resume: pkg.ats_resume_text };
    $$(".stab", slot).forEach((t) => t.addEventListener("click", () => {
      $$(".stab", slot).forEach((x) => x.classList.remove("active"));
      t.classList.add("active");
      $("#studio-text", slot).value = map[t.dataset.stab];
    }));
    $("#btn-copy-studio", slot).addEventListener("click", async () => {
      await navigator.clipboard.writeText($("#studio-text", slot).value);
      toast("Copied to clipboard!", "ok");
    });
  }

  async function dismissJob(postingId, reason) {
    $(`.job-card[data-id="${CSS.escape(postingId)}"]`)?.classList.add("fading");
    await api("/api/jobs/dismiss", { method: "POST", body: JSON.stringify({ posting_id: postingId, reason }) });
    toast(`Hidden immediately ("${reason}") & logged to taste model.`, "warn");
    await loadDashboardJobs();
  }

  // ---------------- VIEW 2: JOBS (CHRONOLOGICAL, NEWEST FIRST) ----------------
  async function loadAllJobsChronological() {
    const bucket = $("#all-jobs-bucket-filter").value;
    const q = $("#all-jobs-search").value;
    const data = await api(`/api/jobs?${new URLSearchParams({ bucket, freshness: "all", include_stale: "true", sort: "newest", q }).toString()}`);
    const tbody = $("#all-jobs-table tbody");
    const items = data.items || [];
    tbody.innerHTML = items.length ? items.map((j) => {
      const cls = j.bucket === "apply_now" ? "fresh" : j.bucket === "stretch" ? "recent" : j.bucket === "excluded" ? "fail" : "ask";
      return `<tr>
        <td><strong>${esc(fmtDate(j.posted_at))}</strong><div class="muted small">${esc(j.age_label)}</div></td>
        <td><span class="tag ${cls}">${esc(j.bucket.replace("_", " "))}</span></td>
        <td><strong>${Math.round(j.ev_score)}</strong></td>
        <td><strong class="c-teal">${esc(j.employer)}</strong>${j.hiring_unit ? `<div class="muted small">${esc(j.hiring_unit)}</div>` : ""}</td>
        <td><strong>${esc(j.title)}</strong>${j.exclusion_codes.length ? `<div class="muted small">${esc(j.exclusion_codes.join(", "))}</div>` : ""}</td>
        <td>${esc(j.location)} <span class="muted small">(${esc(j.work_arrangement)})</span></td>
        <td>${esc(fmtPay(j))}</td>
        <td><div class="btn-row">
          <button class="btn btn-sm btn-ghost inspect-from-all" data-pid="${esc(j.posting_id)}" data-bkt="${esc(j.bucket)}">Inspect</button>
          <a class="btn btn-sm btn-teal" href="${esc(j.apply_url)}" target="_blank" rel="noopener">Apply</a>
        </div></td>
      </tr>`;
    }).join("") : `<tr><td colspan="8" class="muted">No active jobs yet. Click <strong>Sync Now</strong>.</td></tr>`;

    $$(".inspect-from-all", tbody).forEach((btn) => btn.addEventListener("click", () => {
      if (["apply_now", "stretch", "unverified"].includes(btn.dataset.bkt)) {
        state.bucket = btn.dataset.bkt;
        state.includeStale = true;
        $("#toggle-stale").checked = true;
        $$("#bucket-tabs .seg").forEach((x) => x.classList.toggle("active", x.dataset.bucket === state.bucket));
      }
      state.selectedId = btn.dataset.pid;
      switchDashMode("command");
      switchView("dashboard");
    }));
  }

  // ---------------- VIEW 3: APPLICATIONS & TASTE BRAIN ----------------
  async function loadApplications() {
    const data = await api("/api/applications");
    const k = data.kpis;
    $("#sb-apps-count").textContent = k.total_applications || 0;
    $("#kpi-apps-wk").innerHTML = `${k.applications_last_7d} <span class="m-target">/ 5–10</span>`;
    $("#kpi-interviews").textContent = k.interviews_last_30d || 0;

    $("#tracker-kpis").innerHTML = [
      ["Total Applied", k.total_applications, ""],
      ["Apps This Week", `${k.applications_last_7d} / 5–10`, "c-teal"],
      ["Interviews / Month", k.interviews_last_30d, "c-indigo"],
      ["Median Post &rarr; Apply", k.median_days_posting_to_apply != null ? `${k.median_days_posting_to_apply}d` : "—", "c-coral"],
      ["Median Response Time", k.median_days_to_response != null ? `${k.median_days_to_response}d` : "—", "c-teal"],
    ].map(([l, v, c]) => `<div class="kpi-card"><div class="kpi-lbl">${l}</div><div class="kpi-val ${c}">${v}</div></div>`).join("");

    const stages = ["draft", "applied", "screen", "interview", "offer", "rejected", "no_response"];
    const apps = data.applications || [];
    $("#applications-list").innerHTML = apps.length ? apps.map((a) => `
      <div class="app-card">
        <div class="jc-top">
          <div><div class="jc-emp">${esc(a.employer)}</div><strong>${esc(a.title)}</strong></div>
          <span class="tag recent">${esc(a.status.replace("_", " "))}</span>
        </div>
        <div class="timing-row">
          <span><strong>Applied:</strong> ${esc(fmtDate(a.applied_at))}</span>
          <span>&bull;</span>
          <span><strong>Post &rarr; Apply:</strong> ${a.days_from_posting_to_apply != null ? `${a.days_from_posting_to_apply}d` : "—"}</span>
          <span>&bull;</span>
          <span><strong>Response:</strong> ${a.days_to_response != null ? `${a.days_to_response}d (${fmtDate(a.responded_at)})` : "Awaiting"}</span>
        </div>
        <div class="rationale-panel">
          <strong>Rationale for Applying:</strong> ${esc(a.rationale || "Aligned to validated career pivot.")}
          <button class="btn btn-ghost btn-sm edit-rat-btn" data-pid="${esc(a.posting_id)}" data-st="${esc(a.status)}" data-rat="${esc(a.rationale || "")}" style="margin-left:8px">Edit</button>
        </div>
        <div class="stage-bar">
          ${stages.map((st) => `<button class="stage-pill ${a.status === st ? "active" : ""}" data-app-pid="${esc(a.posting_id)}" data-stage="${st}">${st.replace("_", " ")}</button>`).join("")}
        </div>
      </div>`).join("") : `<div class="muted small">No applications tracked yet. Mark any role Applied on Dashboard or click <strong>+ Log External Application</strong>.</div>`;

    $$("[data-app-pid]").forEach((btn) => btn.addEventListener("click", async () => {
      await api("/api/applications/outcome", { method: "POST", body: JSON.stringify({ posting_id: btn.dataset.appPid, status: btn.dataset.stage }) });
      toast(`Updated to "${btn.dataset.stage}"`, "ok");
      loadApplications();
    }));

    $$(".edit-rat-btn").forEach((btn) => btn.addEventListener("click", () => {
      openModal("Edit Rationale", `
        <form id="edit-rat-form" style="display:flex;flex-direction:column;gap:10px">
          <textarea class="input" name="rationale" rows="4">${esc(btn.dataset.rat)}</textarea>
          <button class="btn btn-teal" type="submit">Save Rationale</button>
        </form>`);
      $("#edit-rat-form").addEventListener("submit", async (e) => {
        e.preventDefault();
        await api("/api/applications/outcome", { method: "POST", body: JSON.stringify({ posting_id: btn.dataset.pid, status: btn.dataset.st, rationale: new FormData(e.target).get("rationale") }) });
        closeModal(); toast("Rationale saved!", "ok"); loadApplications();
      });
    }));

    renderRatesInto("#base-rates-list", data.base_rates || {});
  }

  function renderRatesInto(sel, rates) {
    $(sel).innerHTML = Object.entries(rates).map(([k, p]) => `
      <div class="bar-row">
        <div class="bar-top"><span>${esc(k.replace(/_/g, " "))}</span><strong class="c-teal">${(Number(p)*100).toFixed(1)}%</strong></div>
        <div class="bar-track"><div class="bar-fill" style="width:${Math.round(Number(p)*100)}%"></div></div>
      </div>`).join("");
  }

  async function loadTasteBrain() {
    const data = await api("/api/applications");
    renderRatesInto("#taste-base-rates", data.base_rates || {});
    const taste = data.taste_affinities || {};
    const rows = [];
    for (const [dim, mp] of Object.entries(taste)) {
      for (const [key, mult] of Object.entries(mp || {})) rows.push([`${dim}: ${key.replace(/_/g, " ")}`, Number(mult)]);
    }
    $("#taste-brain-bars").innerHTML = rows.length ? rows.map(([lbl, m]) => `
      <div class="bar-row">
        <div class="bar-top"><span>${esc(lbl)}</span><strong class="${m >= 1 ? "c-teal" : "c-coral"}">${m.toFixed(2)}x</strong></div>
        <div class="bar-track"><div class="bar-fill" style="width:${Math.round(((m - 0.8) / 0.4) * 100)}%"></div></div>
      </div>`).join("") : `<div class="muted small">Neutral 1.00x priors active. Click <strong>Mark Applied</strong>, <strong>&starf; Interested</strong>, or <strong>Not For Me</strong> on any role to watch your Taste Brain adapt live!</div>`;
  }

  // ---------------- Calibrate & Shadow Diff ----------------
  async function loadCalibrate() {
    const data = await api("/api/measure/sample?size=30");
    state.sample = data.sample || []; state.sampleIndex = 0;
    renderMeasureMetrics(data.metrics); renderLabelStage();
  }

  function renderMeasureMetrics(m) {
    const prec = m.apply_now_precision != null ? `${(m.apply_now_precision * 100).toFixed(1)}%` : "—";
    const fnr = m.false_negative_hide_rate != null ? `${(m.false_negative_hide_rate * 100).toFixed(1)}%` : "—";
    $("#measure-kpis").innerHTML = [
      ["Apply Now Precision", prec, "c-teal"],
      ["False-Negative Hide Rate", fnr, "c-coral"],
      ["Total Ground-Truth Labels", m.total_labels || 0, "c-indigo"],
      ["Hidden Would-Apply", m.hidden_would_apply || 0, ""],
    ].map(([l, v, c]) => `<div class="kpi-card"><div class="kpi-lbl">${l}</div><div class="kpi-val ${c}">${v}</div></div>`).join("");

    const rules = Object.entries(m.hidden_by_rule || {});
    $("#hidden-by-rule-chart").innerHTML = rules.length ? rules.map(([rule, cnt]) => `
      <div class="bar-row">
        <div class="bar-top"><span>${esc(rule)}</span><strong>${cnt}</strong></div>
        <div class="bar-track"><div class="bar-fill" style="width:${Math.min(100, cnt * 20)}%"></div></div>
      </div>`).join("") : `<div class="muted small">Zero hidden would-apply postings recorded.</div>`;
  }

  function renderLabelStage() {
    const rem = state.sample.length - state.sampleIndex;
    $("#sample-progress").textContent = `${Math.max(0, rem)} left`;
    const slot = $("#labeling-stage");
    if (rem <= 0) { slot.innerHTML = `<div class="muted small" style="padding:20px;text-align:center">Weekly sample complete!</div>`; return; }
    const item = state.sample[state.sampleIndex];
    slot.innerHTML = `
      <div class="app-card">
        <div class="jc-top"><span class="jc-emp">${esc(item.employer || "Unverified")}</span><span class="tag">${esc(item.stratum)}</span></div>
        <h3 style="margin:6px 0">${esc(item.title)}</h3>
        <div class="muted small" style="margin-bottom:10px">${esc(item.location)} &bull; EV ${item.ev_score} &bull; ${esc(item.freshness_tier)}</div>
        ${item.exclusion_codes.length ? `<div style="margin-bottom:10px"><span class="tag fail">Excluded: ${esc(item.exclusion_codes.join(", "))}</span></div>` : ""}
        <input id="label-reason" class="input" placeholder="Short rationale (optional)" style="margin-bottom:11px"/>
        <div class="btn-row">
          <button class="btn btn-teal" id="btn-lbl-yes">1 &bull; Would Apply</button>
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
    renderMeasureMetrics(res.metrics); state.sampleIndex += 1; renderLabelStage();
    toast("Ground-truth label recorded!", "ok");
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
    $("#shadow-diff-output").innerHTML = `<div class="tag fresh" style="margin-bottom:8px">${esc(res.summary)}</div>${flipsHtml || '<div class="muted small">Zero verdicts flipped.</div>'}`;
  }

  // ---------------- VIEW 4: SETTINGS ----------------
  async function loadSettings() {
    const [snap, cfg] = await Promise.all([api("/api/status"), api("/api/settings")]);
    state.snapshot = snap;
    $("#snapshot-timestamp").textContent = `Updated ${snap.generated_at}`;
    $("#settings-kpis").innerHTML = [
      ["Rules Version", `v${cfg.rules_version}`, "c-teal"],
      ["Salary Floors", `$${(cfg.private_remote_floor_usd/1000).toFixed(0)}k / $${(cfg.ky_public_floor_usd/1000).toFixed(0)}k KY`, "c-coral"],
      ["Hourly Sync", `Every ${cfg.hourly_refresh_minutes}m`, "c-teal"],
      ["SQLite DB Size", `${snap.db_size_mb} MB`, "c-indigo"],
      ["Tailscale Guard", cfg.tailscale_guard_active ? "Locked" : "Localhost", "c-teal"],
    ].map(([l, v, c]) => `<div class="kpi-card"><div class="kpi-lbl">${l}</div><div class="kpi-val ${c}">${esc(v)}</div></div>`).join("");

    const segs = snap.coverage_by_segment || [];
    $("#coverage-table tbody").innerHTML = segs.map((s) => {
      const pct = s.employers_known ? Math.round((s.boards_readable / s.employers_known) * 100) : 0;
      return `<tr>
        <td><strong>${esc(s.segment)}</strong></td><td>${s.employers_known}</td>
        <td class="c-teal">${s.boards_readable}</td><td class="${s.boards_blocked ? "c-coral" : "muted"}">${s.boards_blocked}</td>
        <td>${s.postings_last_24h}</td><td>${s.total_postings_seen}</td><td><strong>${pct}%</strong></td>
      </tr>`;
    }).join("");
    $("#snapshot-json").textContent = JSON.stringify(snap, null, 2);
  }

  // ---------------- Compare, Modals, Live Sync, Theme ----------------
  function toggleCompare(id) {
    const idx = state.compareIds.indexOf(id);
    if (idx >= 0) state.compareIds.splice(idx, 1);
    else if (state.compareIds.length < 3) state.compareIds.push(id);
    else toast("Compare dock holds up to 3 roles.", "warn");
    $("#compare-tray").classList.toggle("hidden", state.compareIds.length === 0);
    $("#compare-tray-label").textContent = `${state.compareIds.length} selected`;
    renderJobList();
  }

  function openModal(title, html) { $("#modal-title").textContent = title; $("#modal-body").innerHTML = html; $("#modal-backdrop").classList.remove("hidden"); }
  function closeModal() { $("#modal-backdrop").classList.add("hidden"); }

  function openExternalAppModal() {
    openModal("Log External Application", `
      <form id="ext-app-form" style="display:flex;flex-direction:column;gap:10px">
        <input class="input" name="employer" placeholder="Employer Name" required />
        <input class="input" name="title" placeholder="Role Title" required />
        <input class="input" name="url" placeholder="Official Posting URL" value="https://" />
        <input class="input" name="location" placeholder="Location" value="Remote - US" />
        <textarea class="input" name="notes" rows="3" placeholder="Why did you apply?"></textarea>
        <button class="btn btn-teal" type="submit">Save Application</button>
      </form>`);
    $("#ext-app-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      await api("/api/applications/external", { method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(e.target).entries())) });
      closeModal(); toast("External application logged!", "ok");
      loadGlobalStats(); if (state.view === "applications") loadApplications();
    });
  }

  async function triggerFullSync() {
    const btn = $("#btn-sync-now");
    btn.classList.add("syncing"); btn.disabled = true;
    toast("Running hourly live research sync (adding new roles & removing closed postings)...", "warn");
    try {
      const res = await api("/api/ops/sync?max_employers=220", { method: "POST" });
      state.nextSyncMinutes = 60;
      toast(`Synced ${res.discovered} postings, removed ${res.removed_closed || 0} closed!`, "ok");
      await loadGlobalStats();
      if (state.view === "dashboard") await loadDashboardJobs();
      if (state.view === "jobs") await loadAllJobsChronological();
      if (state.view === "settings") await loadSettings();
    } catch (err) { toast(`Sync error: ${err.message}`, "warn"); }
    finally { btn.classList.remove("syncing"); btn.disabled = false; }
  }

  async function loadGlobalStats() {
    try {
      const [appsData, health] = await Promise.all([api("/api/applications"), api("/api/health")]);
      $("#sb-ready-count").textContent = health.funnel?.apply_now || 0;
      $("#sb-apps-count").textContent = appsData.kpis?.total_applications || 0;
      $("#kpi-apps-wk").innerHTML = `${appsData.kpis?.applications_last_7d || 0} <span class="m-target">/ 5–10</span>`;
      $("#kpi-interviews").textContent = appsData.kpis?.interviews_last_30d || 0;
    } catch (_) {}
  }

  function wire() {
    $$(".rail-link").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.view)));
    $$("#dash-mode-tabs .dock-btn").forEach((b) => b.addEventListener("click", () => switchDashMode(b.dataset.dmode)));
    $$("[data-jump-bucket]").forEach((el) => el.addEventListener("click", () => {
      state.bucket = el.dataset.jumpBucket;
      $$("#bucket-tabs .seg").forEach((x) => x.classList.toggle("active", x.dataset.bucket === state.bucket));
      switchDashMode("command"); loadDashboardJobs();
    }));
    $$("[data-jump-view]").forEach((el) => el.addEventListener("click", () => switchView(el.dataset.jumpView)));

    $$("#bucket-tabs .seg").forEach((b) => b.addEventListener("click", () => {
      $$("#bucket-tabs .seg").forEach((x) => x.classList.remove("active"));
      b.classList.add("active"); state.bucket = b.dataset.bucket; loadDashboardJobs();
    }));
    $$("#freshness-pills .fpill").forEach((p) => p.addEventListener("click", () => {
      $$("#freshness-pills .fpill").forEach((x) => x.classList.remove("active"));
      p.classList.add("active"); state.freshness = p.dataset.fresh; loadDashboardJobs();
    }));
    $$("#track-pills .fpill").forEach((p) => p.addEventListener("click", () => {
      $$("#track-pills .fpill").forEach((x) => x.classList.remove("active"));
      p.classList.add("active"); state.track = p.dataset.track; loadDashboardJobs();
    }));

    $("#pay-filter").addEventListener("change", (e) => { state.minPay = Number(e.target.value); loadDashboardJobs(); });
    $("#sort-select").addEventListener("change", (e) => { state.sort = e.target.value; loadDashboardJobs(); });
    $("#toggle-stale").addEventListener("change", (e) => { state.includeStale = e.target.checked; loadDashboardJobs(); });
    $("#btn-toggle-frontier").addEventListener("click", () => { state.showFrontier = !state.showFrontier; renderFrontierPlot(); });

    $("#btn-theme-toggle").addEventListener("click", () => {
      const root = document.documentElement;
      const next = root.getAttribute("data-theme") === "carbon" ? "paper" : "carbon";
      root.setAttribute("data-theme", next);
      toast(`Switched to ${next === "paper" ? "Editorial Paper (Light)" : "Studio Carbon (Dark)"} theme`, "ok");
    });

    let tmr = null;
    $("#search-input").addEventListener("input", (e) => { clearTimeout(tmr); tmr = setTimeout(() => { state.q = e.target.value; loadDashboardJobs(); }, 150); });
    $("#all-jobs-search").addEventListener("input", () => { clearTimeout(tmr); tmr = setTimeout(loadAllJobsChronological, 150); });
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
        <div><code>/</code> — Instant Search</div>
        <div><code>p</code> — ATS-Safe Prep Studio</div>
        <div><code>c</code> — Toggle Compare</div>
        <div><code>1</code> / <code>2</code> — 2-Click Calibrate</div>
        <div><code>Esc</code> — Close Modal</div>
      </div>`));

    $("#btn-compare-clear").addEventListener("click", () => { state.compareIds = []; $("#compare-tray").classList.add("hidden"); renderJobList(); });
    $("#btn-compare-open").addEventListener("click", () => {
      const roles = state.compareIds.map((id) => state.jobs.find((j) => j.posting_id === id)).filter(Boolean);
      openModal("Side-by-Side Comparison", `<div class="compare-grid">${roles.map((j) => `
        <div class="surface">
          <div class="jc-emp">${esc(j.employer)}</div><h4 style="margin:4px 0 8px">${esc(j.title)}</h4>
          <div><strong>EV:</strong> ${j.ev_score}</div><div><strong>Pay:</strong> ${esc(fmtPay(j))}</div>
          <div><strong>Posted:</strong> ${esc(j.age_label)}</div><div><strong>Mode:</strong> ${esc(j.work_arrangement)}</div>
          <div style="margin-top:8px"><strong>Ask at first contact:</strong><br/><span class="small muted">${j.ask_at_first_contact.length ? j.ask_at_first_contact.map(esc).join("<br/>") : "All confirmed"}</span></div>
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
      toast(`Re-evaluated ${r.evaluated} postings in ${r.elapsed_seconds}s!`, "ok"); loadSettings();
    });
    $("#btn-backup").addEventListener("click", async () => {
      const r = await api("/api/ops/backup", { method: "POST" });
      toast(r.ok ? `Verified backup ok (${r.integrity_check})` : "Backup failed", r.ok ? "ok" : "warn");
    });
    $("#btn-copy-snapshot").addEventListener("click", async () => {
      if (state.snapshot) { await navigator.clipboard.writeText(JSON.stringify(state.snapshot, null, 2)); toast("Copied sanitized snapshot JSON!", "ok"); }
    });

    // Animated hourly countdown arc
    setInterval(() => {
      state.nextSyncMinutes = Math.max(0, state.nextSyncMinutes - 1);
      const frac = state.nextSyncMinutes / 60;
      const arc = $("#sync-arc");
      if (arc) arc.setAttribute("stroke-dashoffset", String((62.8 * (1 - frac)).toFixed(1)));
      $("#sb-sync-status").textContent = state.nextSyncMinutes === 0 ? "Refreshing hourly..." : `Next run in ${state.nextSyncMinutes}m`;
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
          if (next) { state.selectedId = next.posting_id; renderFrontierPlot(); renderJobList(); renderInspector(next); }
        } else if (e.key === "k") {
          const prev = state.jobs[Math.max(0, idx - 1)];
          if (prev) { state.selectedId = prev.posting_id; renderFrontierPlot(); renderJobList(); renderInspector(prev); }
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
