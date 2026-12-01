(() => {
  const VIEW_META = {
    leads: {
      title: "Scraper & Data Bisnis",
      subtitle: "Kumpulkan data bisnis lokal, ambil kontak website, beri catatan riset, lalu ekspor ke Excel, CSV, atau JSON.",
    },
    jobs: {
      title: "Riwayat Pencarian & Scraping",
      subtitle: "Pantau antrean job, jeda atau lanjutkan proses, dan jalankan ulang pengambilan kontak website.",
    },
    enrich: {
      title: "Cek Kontak dari Satu Website",
      subtitle: "Periksa email, WhatsApp, media sosial, dan validasi DNS MX untuk satu alamat website secara langsung.",
    },
    settings: {
      title: "Pengaturan & Backup Data",
      subtitle: "Atur jeda scraping, proxy opsional, dan unduh salinan database SQLite lokal milikmu.",
    },
  };

  const state = {
    activeView: "leads",
    activeJobId: null,
    activeDetailLeadId: null,
    jobs: [],
    leads: [],
    totalLeads: 0,
    filters: {
      starred_only: false,
      has_whatsapp: false,
      has_email: false,
      no_website: false,
      city: "",
      job_id: "",
      search: "",
      min_rating: "",
      min_reviews: "",
    },
    eventSource: null,
    lastFocusTrigger: null,
  };

  const el = (id) => document.getElementById(id);

  async function api(path, options = {}) {
    const response = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const text = await response.text();
    let payload = {};
    try {
      payload = text ? JSON.parse(text) : {};
    } catch {
      payload = { detail: text };
    }
    if (!response.ok) {
      throw new Error(payload.detail || `Permintaan gagal (${response.status})`);
    }
    return payload;
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function triggerDownload(url) {
    const link = document.createElement("a");
    link.href = url;
    link.setAttribute("download", "");
    document.body.appendChild(link);
    link.click();
    link.remove();
  }

  function showToast(message, kind = "info") {
    const stack = el("toastStack");
    const item = document.createElement("div");
    item.className = `toast-item ${kind === "ok" ? "is-ok" : kind === "error" ? "is-error" : ""}`;
    item.setAttribute("role", kind === "error" ? "alert" : "status");

    const text = document.createElement("span");
    text.textContent = message;

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "btn-subtle";
    closeBtn.textContent = "Tutup";
    closeBtn.addEventListener("click", () => item.remove());

    item.append(text, closeBtn);
    stack.appendChild(item);

    while (stack.children.length > 3) {
      stack.removeChild(stack.firstChild);
    }

    setTimeout(() => {
      if (item.isConnected) item.remove();
    }, 5200);
  }

  function statusTagInfo(status) {
    switch (status) {
      case "running":
        return { label: "Berjalan", cls: "is-warn" };
      case "paused":
        return { label: "Dijeda", cls: "is-warn" };
      case "completed":
        return { label: "Selesai", cls: "is-ok" };
      case "stopped":
        return { label: "Dihentikan", cls: "" };
      case "failed":
        return { label: "Gagal", cls: "is-danger" };
      default:
        return { label: "Antrean", cls: "" };
    }
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("leaddesk-theme", theme);
    el("themeToggleLabel").textContent = theme === "dark" ? "Terang" : "Gelap";
  }

  function initTheme() {
    const saved = localStorage.getItem("leaddesk-theme");
    applyTheme(saved === "light" ? "light" : "dark");
    el("themeToggleBtn").addEventListener("click", () => {
      const current = document.documentElement.getAttribute("data-theme");
      applyTheme(current === "dark" ? "light" : "dark");
    });
  }

  function moveNavSlider() {
    const nav = el("desktopNav");
    const slider = el("navSlider");
    const active = nav.querySelector(".nav-tab.is-active");
    if (!nav || !slider || !active || nav.offsetParent === null) return;
    const navRect = nav.getBoundingClientRect();
    const tabRect = active.getBoundingClientRect();
    slider.style.width = `${tabRect.width}px`;
    slider.style.transform = `translateX(${tabRect.left - navRect.left}px)`;
  }

  function switchView(viewName) {
    if (!VIEW_META[viewName]) return;
    state.activeView = viewName;

    Object.keys(VIEW_META).forEach((name) => {
      const panel = el(`view-${name}`);
      if (!panel) return;
      const show = name === viewName;
      panel.hidden = !show;
      panel.classList.toggle("is-visible", show);
    });

    document.querySelectorAll(".nav-tab, .bottom-tab").forEach((btn) => {
      const current = btn.dataset.view === viewName;
      btn.classList.toggle("is-active", current);
      if (current) {
        btn.setAttribute("aria-current", "page");
      } else {
        btn.removeAttribute("aria-current");
      }
    });

    el("pageTitle").textContent = VIEW_META[viewName].title;
    el("pageSubtitle").textContent = VIEW_META[viewName].subtitle;
    el("openManualLeadBtn").hidden = viewName !== "leads";
    moveNavSlider();

    if (viewName === "jobs") {
      loadJobs();
    } else if (viewName === "settings") {
      loadSettings();
      loadHealthInfo();
    }
  }

  function initNavigation() {
    document.querySelectorAll(".nav-tab, .bottom-tab").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.view));
    });
    el("goToScraperBtn").addEventListener("click", () => {
      switchView("leads");
      el("inputKeyword").focus();
    });

    window.addEventListener("resize", moveNavSlider);
    if (typeof ResizeObserver !== "undefined") {
      new ResizeObserver(moveNavSlider).observe(el("desktopNav"));
    }
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(moveNavSlider);
    }
    requestAnimationFrame(moveNavSlider);
  }

  function updateStatsUi(stats, cities) {
    if (stats) {
      el("statTotalLeads").textContent = String(stats.total_leads ?? 0);
      el("statWithWa").textContent = String(stats.with_whatsapp ?? 0);
      el("statWithEmail").textContent = String(stats.with_email ?? 0);
      el("statNoWeb").textContent = String(stats.without_website ?? 0);
      el("statStarred").textContent = String(stats.starred ?? 0);
    }

    if (Array.isArray(cities)) {
      const select = el("fltCity");
      const prev = select.value;
      select.innerHTML = '<option value="">Semua kota</option>';
      cities.forEach((city) => {
        const opt = document.createElement("option");
        opt.value = city;
        opt.textContent = city;
        select.appendChild(opt);
      });
      if (cities.includes(prev)) select.value = prev;
    }
  }

  async function loadStats() {
    try {
      const data = await api("/api/stats");
      updateStatsUi(data.stats, data.cities);
    } catch (err) {
      showToast(`Gagal memuat statistik: ${err.message}`, "error");
    }
  }

  async function loadHealthInfo() {
    try {
      const data = await api("/api/health");
      el("dbPathValue").textContent = data.db_path || "data/b2b_leads.db";
    } catch {
      el("dbPathValue").textContent = "Tidak terbaca";
    }
  }

  function buildFilterQuery() {
    const params = new URLSearchParams();
    if (state.filters.starred_only) params.set("starred_only", "true");
    if (state.filters.has_whatsapp) params.set("has_whatsapp", "true");
    if (state.filters.has_email) params.set("has_email", "true");
    if (state.filters.no_website) params.set("no_website", "true");
    if (state.filters.city) params.set("city", state.filters.city);
    if (state.filters.job_id) params.set("job_id", state.filters.job_id);
    if (state.filters.search) params.set("search", state.filters.search);
    if (state.filters.min_rating !== "") params.set("min_rating", state.filters.min_rating);
    if (state.filters.min_reviews !== "") params.set("min_reviews", state.filters.min_reviews);
    return params;
  }

  function syncSegmentButtons() {
    const f = state.filters;
    const anySeg = f.starred_only || f.has_whatsapp || f.has_email || f.no_website;
    el("segAll").setAttribute("aria-pressed", String(!anySeg));
    el("fltStarred").setAttribute("aria-pressed", String(f.starred_only));
    el("fltHasWa").setAttribute("aria-pressed", String(f.has_whatsapp));
    el("fltHasEmail").setAttribute("aria-pressed", String(f.has_email));
    el("fltNoWebsite").setAttribute("aria-pressed", String(f.no_website));
  }

  function hasActiveFilter() {
    const f = state.filters;
    return Boolean(
      f.starred_only ||
        f.has_whatsapp ||
        f.has_email ||
        f.no_website ||
        f.city ||
        f.job_id ||
        f.search ||
        f.min_rating !== "" ||
        f.min_reviews !== ""
    );
  }

  async function loadLeads() {
    el("leadsLoadingState").hidden = false;
    el("leadsErrorState").hidden = true;
    el("leadsEmptyState").hidden = true;
    el("leadsTableWrap").hidden = true;

    try {
      const params = buildFilterQuery();
      params.set("limit", "200");
      const data = await api(`/api/leads?${params.toString()}`);
      state.leads = data.items || [];
      state.totalLeads = data.total ?? state.leads.length;
      el("leadsLoadingState").hidden = true;
      renderLeadsTable();
    } catch (err) {
      el("leadsLoadingState").hidden = true;
      el("leadsErrorText").textContent = err.message;
      el("leadsErrorState").hidden = false;
    }
  }

  function renderLeadsTable() {
    el("leadsCountLabel").textContent = `Menampilkan ${state.leads.length} dari ${state.totalLeads} data`;

    if (state.leads.length === 0) {
      const filtered = hasActiveFilter();
      el("leadsEmptyTitle").textContent = filtered
        ? "Tidak ada data yang cocok dengan filter"
        : "Belum ada data tersimpan";
      el("leadsEmptyDesc").textContent = filtered
        ? "Longgarkan filter segmen, kota, atau rating untuk melihat data lain di database lokal."
        : "Isi Kata Kunci Bisnis dan Kota di atas lalu tekan Mulai Scraping, atau tambah data manual untuk mencoba catatan dan ekspor.";
      el("emptyResetBtn").hidden = !filtered;
      el("leadsEmptyState").hidden = false;
      el("leadsTableWrap").hidden = true;
      return;
    }

    el("leadsEmptyState").hidden = true;
    el("leadsTableWrap").hidden = false;
    const tbody = el("leadsTableBody");
    tbody.innerHTML = "";

    state.leads.forEach((lead) => {
      const tr = document.createElement("tr");

      const mxTag =
        lead.email_mx_valid === true
          ? '<span class="status-tag is-ok">MX Valid</span>'
          : lead.email_mx_valid === false
            ? '<span class="status-tag is-danger">MX Gagal</span>'
            : "";

      const waHtml = lead.whatsapp_url
        ? `<a class="text-link mono-text" href="${escapeHtml(lead.whatsapp_url)}" target="_blank" rel="noopener noreferrer">WA ${escapeHtml(lead.phone_normalized || "")}</a>`
        : lead.phone_normalized
          ? `<span class="mono-text">${escapeHtml(lead.phone_normalized)}</span>`
          : "";

      const emailHtml = lead.primary_email
        ? `<div class="contact-inline"><a class="text-link" href="mailto:${escapeHtml(lead.primary_email)}">${escapeHtml(lead.primary_email)}</a>${mxTag}</div>`
        : "";

      const socials = [];
      if (lead.instagram_url) socials.push(`<a class="text-link" href="${escapeHtml(lead.instagram_url)}" target="_blank" rel="noopener noreferrer">IG</a>`);
      if (lead.facebook_url) socials.push(`<a class="text-link" href="${escapeHtml(lead.facebook_url)}" target="_blank" rel="noopener noreferrer">FB</a>`);
      if (lead.tiktok_url) socials.push(`<a class="text-link" href="${escapeHtml(lead.tiktok_url)}" target="_blank" rel="noopener noreferrer">TikTok</a>`);
      if (lead.linkedin_url) socials.push(`<a class="text-link" href="${escapeHtml(lead.linkedin_url)}" target="_blank" rel="noopener noreferrer">LinkedIn</a>`);

      const websiteHtml = lead.has_website
        ? `<a class="text-link" href="${escapeHtml(lead.website_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(lead.website_url.replace(/^https?:\/\//, ""))}</a>`
        : '<span class="status-tag is-warn">Tanpa Website</span>';

      const ratingHtml =
        lead.rating !== null && lead.rating !== undefined
          ? `<strong class="mono-text">${escapeHtml(lead.rating.toFixed(1))}</strong><span class="row-sub mono-text">${escapeHtml(lead.review_count)} ulasan</span>`
          : '<span class="row-sub">N/A</span>';

      const noteHtml = lead.notes ? `<div class="row-note-chip">${escapeHtml(lead.notes)}</div>` : "";

      tr.innerHTML = `
        <td>
          <button type="button" class="row-title-btn" data-action="open-detail" data-id="${lead.id}">${escapeHtml(lead.business_name)}</button>
          <span class="row-sub">${escapeHtml(lead.category || "Bisnis lokal")}${lead.city ? " / " + escapeHtml(lead.city) : ""}</span>
          ${lead.address ? `<span class="row-sub">${escapeHtml(lead.address)}</span>` : ""}
          ${noteHtml}
        </td>
        <td>
          <div class="contact-stack">
            ${waHtml ? `<div class="contact-inline">${waHtml}</div>` : ""}
            ${emailHtml}
            <div class="contact-inline">
              ${websiteHtml}
              ${socials.join("")}
            </div>
          </div>
        </td>
        <td>${ratingHtml}</td>
        <td>
          <div class="row-actions">
            <button type="button" class="star-btn" data-action="toggle-star" data-id="${lead.id}" aria-pressed="${lead.is_starred ? "true" : "false"}">${lead.is_starred ? "Favorit" : "Tandai"}</button>
            <button type="button" class="btn btn-secondary btn-sm" data-action="open-detail" data-id="${lead.id}">Detail</button>
          </div>
        </td>
      `;
      tbody.appendChild(tr);
    });
  }

  function openDetailDrawer(lead, trigger) {
    state.activeDetailLeadId = lead.id;
    state.lastFocusTrigger = trigger || document.activeElement;
    el("drawerCategory").textContent = `${lead.category || "Bisnis Lokal"}${lead.city ? " / " + lead.city : ""}`;
    el("drawerTitle").textContent = lead.business_name;
    el("drawerNoteInput").value = lead.notes || "";

    const starBtn = el("drawerStarBtn");
    starBtn.setAttribute("aria-pressed", lead.is_starred ? "true" : "false");
    starBtn.textContent = lead.is_starred ? "Hapus dari Favorit" : "Tandai Favorit";

    const quick = [];
    if (lead.whatsapp_url) {
      quick.push(`<a class="btn btn-primary btn-sm" href="${escapeHtml(lead.whatsapp_url)}" target="_blank" rel="noopener noreferrer">Buka WhatsApp</a>`);
    }
    if (lead.maps_url) {
      quick.push(`<a class="btn btn-secondary btn-sm" href="${escapeHtml(lead.maps_url)}" target="_blank" rel="noopener noreferrer">Google Maps</a>`);
    }
    if (lead.has_website) {
      quick.push(`<button type="button" class="btn btn-secondary btn-sm" id="drawerEnrichBtn">Ambil Kontak Web</button>`);
    }
    el("drawerQuickActions").innerHTML = quick.join("");

    const enrichBtn = el("drawerEnrichBtn");
    if (enrichBtn) {
      enrichBtn.addEventListener("click", async () => {
        enrichBtn.disabled = true;
        enrichBtn.textContent = "Memproses...";
        try {
          const res = await api(`/api/leads/${lead.id}/enrich?check_mx=true`, { method: "POST" });
          showToast("Kontak website berhasil diperbarui.", "ok");
          loadStats();
          await loadLeads();
          openDetailDrawer(res.lead, state.lastFocusTrigger);
        } catch (err) {
          showToast(err.message, "error");
          enrichBtn.disabled = false;
          enrichBtn.textContent = "Ambil Kontak Web";
        }
      });
    }

    const socials = [
      lead.instagram_url ? `<a class="text-link" href="${escapeHtml(lead.instagram_url)}" target="_blank" rel="noopener noreferrer">Instagram</a>` : "",
      lead.facebook_url ? `<a class="text-link" href="${escapeHtml(lead.facebook_url)}" target="_blank" rel="noopener noreferrer">Facebook</a>` : "",
      lead.tiktok_url ? `<a class="text-link" href="${escapeHtml(lead.tiktok_url)}" target="_blank" rel="noopener noreferrer">TikTok</a>` : "",
      lead.linkedin_url ? `<a class="text-link" href="${escapeHtml(lead.linkedin_url)}" target="_blank" rel="noopener noreferrer">LinkedIn</a>` : "",
    ].filter(Boolean);

    el("drawerDetailsList").innerHTML = `
      <dt>Alamat</dt><dd>${escapeHtml(lead.address || "-")}</dd>
      <dt>Telepon</dt><dd class="mono-text">${escapeHtml(lead.phone_normalized || lead.phone_raw || "-")}</dd>
      <dt>Email</dt><dd class="mono-text">${escapeHtml((lead.emails || []).join(", ") || "-")}</dd>
      <dt>Website</dt><dd>${lead.has_website ? `<a class="text-link" href="${escapeHtml(lead.website_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(lead.website_url)}</a>` : "Belum punya website"}</dd>
      <dt>Media Sosial</dt><dd>${socials.length ? socials.join(" / ") : "-"}</dd>
      <dt>Reputasi</dt><dd class="mono-text">${lead.rating !== null && lead.rating !== undefined ? `${lead.rating.toFixed(1)} (${lead.review_count} ulasan)` : "Tanpa rating"}</dd>
    `;

    el("detailDrawer").hidden = false;
    el("closeDrawerDetailBtn").focus();
  }

  function closeDetailDrawer() {
    el("detailDrawer").hidden = true;
    state.activeDetailLeadId = null;
    if (state.lastFocusTrigger && typeof state.lastFocusTrigger.focus === "function") {
      state.lastFocusTrigger.focus();
    }
  }

  function syncJobFilterDropdown(jobs) {
    const select = el("fltJob");
    const prev = select.value;
    select.innerHTML = '<option value="">Semua job</option>';
    jobs.forEach((job) => {
      const opt = document.createElement("option");
      opt.value = String(job.id);
      opt.textContent = `#${job.id} ${job.keyword}`;
      select.appendChild(opt);
    });
    if (jobs.some((j) => String(j.id) === prev)) select.value = prev;
  }

  function renderLiveJobStrip(job) {
    const strip = el("liveJobStrip");
    if (!job || !["queued", "running", "paused"].includes(job.status)) {
      if (!job || state.activeJobId !== job.id) strip.hidden = true;
      if (job && state.activeJobId === job.id) updateLiveJobFields(job);
      return;
    }
    state.activeJobId = job.id;
    strip.hidden = false;
    updateLiveJobFields(job);
  }

  function updateLiveJobFields(job) {
    const info = statusTagInfo(job.status);
    const tag = el("liveJobStatusTag");
    tag.textContent = info.label;
    tag.className = `status-tag ${info.cls}`;
    el("liveJobTitle").textContent = `#${job.id} ${job.keyword} (${job.cities.join(", ")})`;
    el("liveJobCounters").textContent = `${job.total_found} ditemukan / ${job.total_saved} unik / ${job.total_enriched} enrich`;
    el("liveJobMessage").textContent = job.progress_message || "";

    const isRunning = job.status === "running" || job.status === "queued";
    const isPaused = job.status === "paused";
    el("btnPauseJob").hidden = !isRunning;
    el("btnResumeJob").hidden = !isPaused;
    el("btnStopJob").disabled = !(isRunning || isPaused);
  }

  function appendLogEntry(entry) {
    const list = el("liveLogList");
    const li = document.createElement("li");
    li.className = "mono-text";
    li.textContent = `[${entry.time}] ${entry.message}`;
    list.appendChild(li);
    while (list.children.length > 80) list.removeChild(list.firstChild);
    el("liveLogDrawer").scrollTop = el("liveLogDrawer").scrollHeight;
  }

  async function loadJobs() {
    try {
      const data = await api("/api/jobs");
      state.jobs = data.items || [];
      syncJobFilterDropdown(state.jobs);
      renderJobsCards();
      const active = state.jobs.find((j) => ["queued", "running", "paused"].includes(j.status));
      if (active) renderLiveJobStrip(active);
    } catch (err) {
      showToast(`Gagal memuat riwayat job: ${err.message}`, "error");
    }
  }

  function renderJobsCards() {
    if (state.jobs.length === 0) {
      el("jobsEmptyState").hidden = false;
      el("jobsTableWrap").hidden = true;
      return;
    }
    el("jobsEmptyState").hidden = true;
    el("jobsTableWrap").hidden = false;
    const container = el("jobsTableBody");
    container.innerHTML = "";

    state.jobs.forEach((job) => {
      const info = statusTagInfo(job.status);
      const isActive = job.status === "running" || job.status === "paused";
      const card = document.createElement("article");
      card.className = "job-card";
      card.innerHTML = `
        <div class="job-card-head">
          <div>
            <strong>#${job.id} ${escapeHtml(job.keyword)}</strong>
            <div class="job-card-meta">${escapeHtml(job.cities.join(", "))} (maks ${job.max_leads_per_city}/kota)</div>
          </div>
          <span class="status-tag ${info.cls}">${info.label}</span>
        </div>
        <div class="mono-text job-card-meta">${job.total_found} ditemukan / ${job.total_saved} unik / ${job.total_enriched} enrich</div>
        <div class="job-card-meta">${escapeHtml(job.progress_message || job.error_message || "")}</div>
        <div class="job-card-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-job-action="filter" data-id="${job.id}">Lihat Data</button>
          ${
            !isActive
              ? `<button type="button" class="btn btn-secondary btn-sm" data-job-action="enrich" data-id="${job.id}">Enrich Ulang</button>`
              : `<button type="button" class="btn btn-danger btn-sm" data-job-action="stop" data-id="${job.id}">Hentikan</button>`
          }
          <button type="button" class="btn btn-danger btn-sm" data-job-action="delete" data-id="${job.id}">Hapus</button>
        </div>
      `;
      container.appendChild(card);
    });
  }

  function initScrapeForm() {
    el("toggleAdvancedScrapeBtn").addEventListener("click", () => {
      const box = el("advancedScrapeOptions");
      const open = box.hidden;
      box.hidden = !open;
      el("toggleAdvancedScrapeBtn").setAttribute("aria-expanded", String(open));
    });

    document.querySelectorAll(".preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        el("inputKeyword").value = btn.dataset.preset || "";
        el("inputCities").focus();
      });
    });

    el("scrapeForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const keyword = el("inputKeyword").value.trim();
      const cities = el("inputCities")
        .value.split(/[\n,]+/)
        .map((c) => c.trim())
        .filter(Boolean);
      const maxLeads = parseInt(el("inputMaxLeads").value, 10) || 20;

      if (keyword.length < 2) {
        showToast("Isi Kata Kunci Bisnis minimal 2 karakter.", "error");
        el("inputKeyword").focus();
        return;
      }
      if (cities.length === 0) {
        showToast("Masukkan minimal satu kota tujuan.", "error");
        el("inputCities").focus();
        return;
      }

      const btn = el("startScrapeBtn");
      btn.disabled = true;
      btn.textContent = "Memulai...";
      try {
        const res = await api("/api/jobs", {
          method: "POST",
          body: JSON.stringify({
            keyword,
            cities,
            max_leads_per_city: maxLeads,
            headless: el("optHeadless").checked,
            enrich_websites: el("optEnrich").checked,
            check_mx: el("optMx").checked,
          }),
        });
        el("liveLogList").innerHTML = "";
        state.activeJobId = res.job.id;
        renderLiveJobStrip(res.job);
        showToast(`Pencarian #${res.job.id} untuk "${res.job.keyword}" dimulai.`, "ok");
        loadJobs();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "Mulai Scraping";
      }
    });

    el("btnPauseJob").addEventListener("click", async () => {
      if (!state.activeJobId) return;
      try {
        const res = await api(`/api/jobs/${state.activeJobId}/pause`, { method: "POST" });
        updateLiveJobFields(res.job);
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    el("btnResumeJob").addEventListener("click", async () => {
      if (!state.activeJobId) return;
      try {
        const res = await api(`/api/jobs/${state.activeJobId}/resume`, { method: "POST" });
        updateLiveJobFields(res.job);
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    el("btnStopJob").addEventListener("click", async () => {
      if (!state.activeJobId) return;
      try {
        const res = await api(`/api/jobs/${state.activeJobId}/stop`, { method: "POST" });
        updateLiveJobFields(res.job);
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    el("btnToggleLog").addEventListener("click", () => {
      const drawer = el("liveLogDrawer");
      const open = drawer.hidden;
      drawer.hidden = !open;
      el("btnToggleLog").setAttribute("aria-expanded", String(open));
      el("btnToggleLog").textContent = open ? "Tutup Log" : "Lihat Log";
    });
  }

  function initFiltersAndActions() {
    el("segAll").addEventListener("click", () => {
      state.filters.starred_only = false;
      state.filters.has_whatsapp = false;
      state.filters.has_email = false;
      state.filters.no_website = false;
      syncSegmentButtons();
      loadLeads();
    });

    const toggleSegments = [
      ["fltStarred", "starred_only"],
      ["fltHasWa", "has_whatsapp"],
      ["fltHasEmail", "has_email"],
      ["fltNoWebsite", "no_website"],
    ];

    toggleSegments.forEach(([id, key]) => {
      el(id).addEventListener("click", () => {
        state.filters[key] = !state.filters[key];
        syncSegmentButtons();
        loadLeads();
      });
    });

    el("toggleExtraFilterBtn").addEventListener("click", () => {
      const bar = el("extraFilterBar");
      const open = bar.hidden;
      bar.hidden = !open;
      el("toggleExtraFilterBtn").setAttribute("aria-expanded", String(open));
    });

    let timer = null;
    el("fltSearch").addEventListener("input", () => {
      state.filters.search = el("fltSearch").value.trim();
      clearTimeout(timer);
      timer = setTimeout(loadLeads, 200);
    });

    el("fltCity").addEventListener("change", () => {
      state.filters.city = el("fltCity").value;
      loadLeads();
    });
    el("fltJob").addEventListener("change", () => {
      state.filters.job_id = el("fltJob").value;
      loadLeads();
    });
    el("fltMinRating").addEventListener("change", () => {
      state.filters.min_rating = el("fltMinRating").value;
      loadLeads();
    });
    el("fltMinReviews").addEventListener("change", () => {
      state.filters.min_reviews = el("fltMinReviews").value;
      loadLeads();
    });

    function resetFilters() {
      state.filters = {
        starred_only: false,
        has_whatsapp: false,
        has_email: false,
        no_website: false,
        city: "",
        job_id: "",
        search: "",
        min_rating: "",
        min_reviews: "",
      };
      syncSegmentButtons();
      el("fltSearch").value = "";
      el("fltCity").value = "";
      el("fltJob").value = "";
      el("fltMinRating").value = "";
      el("fltMinReviews").value = "";
      loadLeads();
    }

    el("resetFiltersBtn").addEventListener("click", resetFilters);
    el("emptyResetBtn").addEventListener("click", resetFilters);
    el("refreshLeadsBtn").addEventListener("click", () => {
      loadStats();
      loadLeads();
    });
    el("retryLeadsBtn").addEventListener("click", loadLeads);

    el("copyEmailsBtn").addEventListener("click", async () => {
      const emails = Array.from(new Set(state.leads.map((x) => x.primary_email).filter(Boolean)));
      if (emails.length === 0) {
        showToast("Belum ada email pada daftar yang tampil.", "error");
        return;
      }
      try {
        await navigator.clipboard.writeText(emails.join("\n"));
        showToast(`${emails.length} email disalin ke clipboard.`, "ok");
      } catch {
        showToast(`Email tersedia (${emails.length}): ${emails.slice(0, 4).join(", ")}`, "ok");
      }
    });

    el("exportXlsxBtn").addEventListener("click", () => {
      const qs = buildFilterQuery().toString();
      triggerDownload(`/api/export/xlsx${qs ? "?" + qs : ""}`);
    });
    el("exportCsvBtn").addEventListener("click", () => {
      const qs = buildFilterQuery().toString();
      triggerDownload(`/api/export/csv${qs ? "?" + qs : ""}`);
    });
    el("exportJsonBtn").addEventListener("click", () => {
      const qs = buildFilterQuery().toString();
      triggerDownload(`/api/export/json${qs ? "?" + qs : ""}`);
    });

    el("leadsTableBody").addEventListener("click", async (event) => {
      const btn = event.target.closest("button[data-action]");
      if (!btn) return;
      const id = Number(btn.dataset.id);
      const action = btn.dataset.action;

      if (action === "open-detail") {
        const target = state.leads.find((x) => x.id === id);
        if (target) openDetailDrawer(target, btn);
      } else if (action === "toggle-star") {
        const current = btn.getAttribute("aria-pressed") === "true";
        btn.disabled = true;
        try {
          const res = await api(`/api/leads/${id}`, {
            method: "PATCH",
            body: JSON.stringify({ is_starred: !current }),
          });
          updateStatsUi(res.stats);
          loadLeads();
        } catch (err) {
          showToast(err.message, "error");
          btn.disabled = false;
        }
      }
    });

    el("jobsTableBody").addEventListener("click", async (event) => {
      const btn = event.target.closest("button[data-job-action]");
      if (!btn) return;
      const id = btn.dataset.id;
      const action = btn.dataset.jobAction;

      if (action === "filter") {
        state.filters.job_id = id;
        el("fltJob").value = id;
        switchView("leads");
        loadLeads();
      } else if (action === "enrich") {
        try {
          const res = await api(`/api/jobs/${id}/enrich`, { method: "POST" });
          state.activeJobId = res.job.id;
          renderLiveJobStrip(res.job);
          showToast(`Enrichment ulang untuk Job #${id} dimulai.`, "ok");
        } catch (err) {
          showToast(err.message, "error");
        }
      } else if (action === "stop") {
        try {
          await api(`/api/jobs/${id}/stop`, { method: "POST" });
          loadJobs();
        } catch (err) {
          showToast(err.message, "error");
        }
      } else if (action === "delete") {
        try {
          await api(`/api/jobs/${id}`, { method: "DELETE" });
          loadJobs();
          loadStats();
          showToast(`Job #${id} dihapus.`, "ok");
        } catch (err) {
          showToast(err.message, "error");
        }
      }
    });

    el("refreshJobsBtn").addEventListener("click", loadJobs);
  }

  function initOverlays() {
    const manualModal = el("manualLeadModal");
    const detailDrawer = el("detailDrawer");

    function openManualModal(trigger) {
      state.lastFocusTrigger = trigger || document.activeElement;
      manualModal.hidden = false;
      el("mName").focus();
    }

    function closeManualModal() {
      manualModal.hidden = true;
      if (state.lastFocusTrigger && typeof state.lastFocusTrigger.focus === "function") {
        state.lastFocusTrigger.focus();
      }
    }

    el("openManualLeadBtn").addEventListener("click", (e) => openManualModal(e.currentTarget));
    el("emptyManualBtn").addEventListener("click", (e) => openManualModal(e.currentTarget));
    el("closeManualModalBtn").addEventListener("click", closeManualModal);
    el("cancelManualModalBtn").addEventListener("click", closeManualModal);
    manualModal.addEventListener("click", (e) => {
      if (e.target === manualModal) closeManualModal();
    });

    el("closeDrawerDetailBtn").addEventListener("click", closeDetailDrawer);
    detailDrawer.addEventListener("click", (e) => {
      if (e.target === detailDrawer) closeDetailDrawer();
    });

    el("drawerNoteForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.activeDetailLeadId) return;
      try {
        await api(`/api/leads/${state.activeDetailLeadId}`, {
          method: "PATCH",
          body: JSON.stringify({ notes: el("drawerNoteInput").value.trim() }),
        });
        showToast("Catatan riset disimpan.", "ok");
        loadLeads();
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    el("drawerStarBtn").addEventListener("click", async () => {
      if (!state.activeDetailLeadId) return;
      const btn = el("drawerStarBtn");
      const current = btn.getAttribute("aria-pressed") === "true";
      try {
        const res = await api(`/api/leads/${state.activeDetailLeadId}`, {
          method: "PATCH",
          body: JSON.stringify({ is_starred: !current }),
        });
        btn.setAttribute("aria-pressed", res.lead.is_starred ? "true" : "false");
        btn.textContent = res.lead.is_starred ? "Hapus dari Favorit" : "Tandai Favorit";
        updateStatsUi(res.stats);
        loadLeads();
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    el("drawerDeleteBtn").addEventListener("click", async () => {
      if (!state.activeDetailLeadId) return;
      try {
        const res = await api(`/api/leads/${state.activeDetailLeadId}`, { method: "DELETE" });
        closeDetailDrawer();
        updateStatsUi(res.stats);
        loadLeads();
        showToast("Data bisnis dihapus.", "ok");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    el("manualLeadForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const name = el("mName").value.trim();
      if (!name) {
        showToast("Nama Bisnis wajib diisi.", "error");
        el("mName").focus();
        return;
      }

      const ratingRaw = el("mRating").value.trim();
      const reviewsRaw = el("mReviews").value.trim();
      try {
        const res = await api("/api/leads", {
          method: "POST",
          body: JSON.stringify({
            business_name: name,
            category: el("mCategory").value.trim(),
            city: el("mCity").value.trim(),
            address: el("mAddress").value.trim(),
            phone_raw: el("mPhone").value.trim(),
            website_url: el("mWebsite").value.trim(),
            rating: ratingRaw !== "" ? parseFloat(ratingRaw) : null,
            review_count: reviewsRaw !== "" ? parseInt(reviewsRaw, 10) : 0,
            notes: el("mNotes").value.trim(),
          }),
        });
        el("manualLeadForm").reset();
        closeManualModal();
        updateStatsUi(res.stats);
        loadStats();
        loadLeads();
        showToast(
          res.created
            ? `Data "${res.lead.business_name}" disimpan.`
            : `Data "${res.lead.business_name}" digabung otomatis (deduplikasi).`,
          "ok"
        );
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        if (!manualModal.hidden) closeManualModal();
        if (!detailDrawer.hidden) closeDetailDrawer();
      }
    });
  }

  function initEnrichTool() {
    el("enrichToolForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const url = el("toolUrlInput").value.trim();
      if (!url) {
        el("enrichToolError").textContent = "Masukkan URL website terlebih dahulu.";
        el("enrichToolError").hidden = false;
        el("toolUrlInput").focus();
        return;
      }

      el("enrichToolEmpty").hidden = true;
      el("enrichToolError").hidden = true;
      el("enrichToolOutput").hidden = true;
      el("enrichToolLoading").hidden = false;
      el("runEnrichToolBtn").disabled = true;

      try {
        const data = await api("/api/tools/enrich-url", {
          method: "POST",
          body: JSON.stringify({
            url,
            check_mx: el("toolCheckMx").checked,
          }),
        });
        el("enrichToolLoading").hidden = true;
        const dl = el("enrichToolOutput");
        const mxText =
          data.email_mx_valid === true
            ? "Valid (MX ditemukan)"
            : data.email_mx_valid === false
              ? "Tidak ditemukan MX"
              : "Tidak dicek";
        dl.innerHTML = `
          <dt>Status</dt><dd>${escapeHtml(data.status)}${data.error ? " (" + escapeHtml(data.error) + ")" : ""}</dd>
          <dt>Halaman</dt><dd class="mono-text">${escapeHtml((data.pages_checked || []).join(", ") || "-")}</dd>
          <dt>Email</dt><dd class="mono-text">${escapeHtml((data.emails || []).join(", ") || "Tidak ditemukan")}</dd>
          <dt>Validasi MX</dt><dd>${escapeHtml(mxText)}</dd>
          <dt>WhatsApp</dt><dd class="mono-text">${escapeHtml(data.whatsapp_url || "Tidak ditemukan")}</dd>
          <dt>Instagram</dt><dd>${escapeHtml(data.instagram_url || "-")}</dd>
          <dt>Facebook</dt><dd>${escapeHtml(data.facebook_url || "-")}</dd>
          <dt>TikTok</dt><dd>${escapeHtml(data.tiktok_url || "-")}</dd>
          <dt>LinkedIn</dt><dd>${escapeHtml(data.linkedin_url || "-")}</dd>
        `;
        dl.hidden = false;
      } catch (err) {
        el("enrichToolLoading").hidden = true;
        el("enrichToolError").textContent = err.message;
        el("enrichToolError").hidden = false;
      } finally {
        el("runEnrichToolBtn").disabled = false;
      }
    });
  }

  async function loadSettings() {
    try {
      const data = await api("/api/settings");
      el("setProxies").value = (data.proxies || []).join("\n");
      el("setDelayMin").value = data.delay_min_sec ?? 1.2;
      el("setDelayMax").value = data.delay_max_sec ?? 3.0;
      el("setConcurrency").value = data.enrich_concurrency ?? 6;
      el("setRotateUa").checked = Boolean(data.rotate_user_agent);
      el("setDefaultHeadless").checked = Boolean(data.default_headless);
      el("optHeadless").checked = Boolean(data.default_headless);
    } catch (err) {
      showToast(`Gagal memuat pengaturan: ${err.message}`, "error");
    }
  }

  function initSettingsAndBackup() {
    el("settingsForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const feedback = el("settingsFeedback");
      feedback.classList.remove("is-error");
      feedback.textContent = "Menyimpan...";
      const proxies = el("setProxies")
        .value.split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean);

      try {
        await api("/api/settings", {
          method: "PUT",
          body: JSON.stringify({
            proxies,
            delay_min_sec: parseFloat(el("setDelayMin").value) || 1.2,
            delay_max_sec: parseFloat(el("setDelayMax").value) || 3.0,
            enrich_concurrency: parseInt(el("setConcurrency").value, 10) || 6,
            rotate_user_agent: el("setRotateUa").checked,
            default_headless: el("setDefaultHeadless").checked,
          }),
        });
        feedback.textContent = "Pengaturan disimpan.";
        showToast("Pengaturan scraper diperbarui.", "ok");
      } catch (err) {
        feedback.classList.add("is-error");
        feedback.textContent = err.message;
      }
    });

    el("requestResetBtn").addEventListener("click", () => {
      el("confirmResetBox").hidden = false;
    });

    el("cancelResetBtn").addEventListener("click", () => {
      el("confirmResetBox").hidden = true;
    });

    el("confirmResetBtn").addEventListener("click", async () => {
      try {
        const res = await api("/api/data/reset", { method: "DELETE" });
        el("confirmResetBox").hidden = true;
        updateStatsUi(res.stats, []);
        loadJobs();
        loadLeads();
        showToast("Seluruh data bisnis dan riwayat job dikosongkan.", "ok");
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  }

  function initEventStream() {
    if (state.eventSource) state.eventSource.close();
    const es = new EventSource("/api/events");
    state.eventSource = es;

    es.onopen = () => {
      el("streamMarker").classList.remove("is-offline");
      el("streamLabel").textContent = "Lokal aktif";
    };

    es.onerror = () => {
      el("streamMarker").classList.add("is-offline");
      el("streamLabel").textContent = "Menyambung ulang";
    };

    es.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.stats) updateStatsUi(msg.stats);
        if (msg.type === "log" && msg.entry && msg.job_id === state.activeJobId) {
          appendLogEntry(msg.entry);
        }
        if (msg.type === "job_update" && msg.job) {
          if (msg.job.id === state.activeJobId || ["running", "paused"].includes(msg.job.status)) {
            renderLiveJobStrip(msg.job);
          }
          loadJobs();
          if (["completed", "stopped", "running"].includes(msg.job.status)) {
            loadLeads();
          }
        }
      } catch {
        // Ignore non-JSON SSE keep-alive frames.
      }
    };
  }

  function boot() {
    initTheme();
    initNavigation();
    initScrapeForm();
    initFiltersAndActions();
    initOverlays();
    initEnrichTool();
    initSettingsAndBackup();

    loadStats();
    loadHealthInfo();
    loadSettings();
    loadJobs();
    loadLeads();
    initEventStream();
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
