(() => {
  const VIEW_META = {
    explore: {
      title: "Eksplorasi",
      subtitle: "Cari orang, akun sosial, domain, email, file, repo, IP, atau nomor telepon.",
    },
    leads: {
      title: "Data Bisnis",
      subtitle: "Ambil data bisnis Google Maps, lengkapi kontak website, lalu saring atau ekspor.",
    },
    people: {
      title: "Profil Publik",
      subtitle: "Cari profil berdasarkan nama, username, email, atau domain lalu simpan ke koleksi.",
    },
    jobs: {
      title: "Riwayat Scraping",
      subtitle: "Pantau antrean job, hentikan atau lanjutkan proses, dan jalankan enrich ulang.",
    },
    settings: {
      title: "Setelan",
      subtitle: "Atur jeda scraping, proxy, dan cadangan database SQLite lokal.",
    },
  };

  const DEEP_TYPE_LABELS = {
    auto: "Otomatis",
    person: "Orang & Sosmed",
    file: "File & Dokumen",
    source: "Source & Repo",
    domain: "Domain / Web",
    email: "Email",
    username: "Username",
    ip: "Alamat IP",
    phone: "Telepon",
    topic: "Topik / Bisnis",
  };

  const state = {
    activeView: "explore",
    activeJobId: null,
    activeJobStatus: null,
    staleBackendWarned: false,
    staleBackendDetected: false,
    isSubmittingScrape: false,
    sseJobsTimer: null,
    sseLeadsTimer: null,
    drawerMode: null,
    drawerTargetId: null,
    drawerOriginalNote: "",
    hasAnyDbData: false,
    deepMode: "auto",
    deepEventSource: null,
    deepCurrentResult: null,
    deepCurrentInvId: null,
    deepActiveSubtab: "contacts",
    investigations: [],
    jobs: [],
    leads: [],
    totalLeads: 0,
    peopleSaved: [],
    peopleLookupData: null,
    peoplePlatFilter: "all",
    peopleFilter: { search: "", starred_only: false },
    filters: {
      starred_only: false,
      has_whatsapp: false,
      has_email: false,
      has_website: false,
      no_website: false,
      has_social: false,
      high_rated: false,
      mx_valid_only: false,
      has_notes: false,
      city: "",
      category: "",
      social_platform: "",
      enrichment_status: "",
      job_id: "",
      search: "",
      min_rating: "",
      max_rating: "",
      min_reviews: "",
      max_reviews: "",
      sort_by: "newest",
    },
    cmdItems: [],
    cmdIndex: 0,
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

  async function triggerDownload(url) {
    try {
      const response = await fetch(url);
      if (!response.ok) {
        let message = `Gagal mengunduh file (${response.status})`;
        try {
          const errJson = await response.json();
          if (errJson && errJson.detail) message = errJson.detail;
        } catch {
          // Ignore non-JSON error body.
        }
        showToast(message, "error");
        return false;
      }
      const blob = await response.blob();
      const cd = response.headers.get("Content-Disposition") || "";
      const match = cd.match(/filename\*?=(?:UTF-8''|")?([^";\n]+)/i);
      const filename = match ? decodeURIComponent(match[1].replace(/"/g, "").trim()) : "leaddesk-export";
      const blobUrl = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = blobUrl;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(blobUrl), 1500);
      return true;
    } catch (err) {
      showToast(`Unduhan gagal: ${err.message}`, "error");
      return false;
    }
  }

  async function copyText(text, label = "Teks") {
    try {
      await navigator.clipboard.writeText(text);
      showToast(`${label} disalin ke clipboard.`, "ok");
    } catch {
      showToast(`${label}: ${text}`, "ok");
    }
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
    slider.style.width = `${active.offsetWidth}px`;
    slider.style.transform = `translateX(${active.offsetLeft}px)`;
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

    if (viewName === "explore") {
      loadInvestigations();
    } else if (viewName === "leads") {
      loadStats();
      loadLeads();
    } else if (viewName === "jobs") {
      loadJobs();
    } else if (viewName === "people") {
      loadSavedPeople();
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

  function updateStatsUi(stats, cities, categories) {
    if (stats) {
      const total = Number(stats.total_leads ?? 0);
      const noWeb = Number(stats.without_website ?? 0);
      const isStaleBackend =
        typeof stats.with_website === "undefined" ||
        typeof stats.with_social === "undefined" ||
        typeof stats.high_rated === "undefined";

      state.staleBackendDetected = isStaleBackend;
      if (isStaleBackend && !state.staleBackendWarned) {
        state.staleBackendWarned = true;
        showToast(
          "Server Python masih versi lama. Tutup jendela terminal run.bat lalu jalankan ulang run.bat agar semua filter sinkron penuh.",
          "error"
        );
      }

      const withWebCount = isStaleBackend ? Math.max(0, total - noWeb) : Number(stats.with_website ?? 0);
      el("statTotalLeads").textContent = String(total);
      el("statWithWa").textContent = String(stats.with_whatsapp ?? 0);
      el("statWithEmail").textContent = String(stats.with_email ?? 0);
      if (el("statWithWeb")) el("statWithWeb").textContent = String(withWebCount);
      el("statNoWeb").textContent = String(noWeb);
      if (el("statWithSocial")) el("statWithSocial").textContent = String(stats.with_social ?? 0);
      if (el("statHighRated")) el("statHighRated").textContent = String(stats.high_rated ?? 0);
      el("statStarred").textContent = String(stats.starred ?? 0);

      const totalRecords =
        total +
        Number(stats.total_people ?? 0) +
        Number(stats.total_jobs ?? 0) +
        Number(stats.total_investigations ?? state.investigations.length ?? 0);
      state.hasAnyDbData = totalRecords > 0;
      syncDatabaseActionButtons();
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

    if (Array.isArray(categories) && el("fltCategory")) {
      const catSel = el("fltCategory");
      const prevCat = catSel.value;
      catSel.innerHTML = '<option value="">Semua kategori</option>';
      categories.forEach((cat) => {
        const opt = document.createElement("option");
        opt.value = cat;
        opt.textContent = cat;
        catSel.appendChild(opt);
      });
      if (categories.includes(prevCat)) catSel.value = prevCat;
    }
  }

  async function loadStats() {
    try {
      const data = await api("/api/stats");
      updateStatsUi(data.stats, data.cities, data.categories);
    } catch (err) {
      showToast(`Gagal memuat statistik: ${err.message}`, "error");
    }
  }

  async function loadHealthInfo() {
    try {
      const data = await api("/api/health");
      el("dbPathValue").textContent = data.db_path || "data/leaddesk.db";
    } catch {
      el("dbPathValue").textContent = "Tidak terbaca";
    }
  }

  function buildFilterQuery() {
    const f = state.filters;
    const params = new URLSearchParams();
    if (f.starred_only) params.set("starred_only", "true");
    if (f.has_whatsapp) params.set("has_whatsapp", "true");
    if (f.has_email) params.set("has_email", "true");
    if (f.has_website) params.set("has_website", "true");
    if (f.no_website) params.set("no_website", "true");
    if (f.has_social) params.set("has_social", "true");
    if (f.social_platform) params.set("social_platform", f.social_platform);
    if (f.mx_valid_only) params.set("mx_valid_only", "true");
    if (f.has_notes) params.set("has_notes", "true");
    if (f.enrichment_status) params.set("enrichment_status", f.enrichment_status);
    if (f.city) params.set("city", f.city);
    if (f.category) params.set("category", f.category);
    if (f.job_id) params.set("job_id", f.job_id);
    if (f.search) params.set("search", f.search);

    const parsedMinRating = f.min_rating !== "" ? parseFloat(f.min_rating) : NaN;
    if (f.high_rated) {
      const effMin = Number.isFinite(parsedMinRating) ? Math.max(4.5, parsedMinRating) : 4.5;
      params.set("min_rating", String(effMin));
    } else if (Number.isFinite(parsedMinRating)) {
      params.set("min_rating", String(parsedMinRating));
    }
    if (f.max_rating !== "" && Number.isFinite(parseFloat(f.max_rating))) {
      params.set("max_rating", f.max_rating);
    }
    if (f.min_reviews !== "" && Number.isFinite(parseInt(f.min_reviews, 10))) {
      params.set("min_reviews", f.min_reviews);
    }
    if (f.max_reviews !== "" && Number.isFinite(parseInt(f.max_reviews, 10))) {
      params.set("max_reviews", f.max_reviews);
    }
    if (f.sort_by && f.sort_by !== "newest") {
      params.set("sort_by", f.sort_by);
    }
    return params;
  }

  function countExtraFilters() {
    const f = state.filters;
    let count = 0;
    if (f.job_id) count++;
    if (f.social_platform) count++;
    if (f.enrichment_status) count++;
    if (f.min_rating !== "") count++;
    if (f.max_rating !== "") count++;
    if (f.min_reviews !== "") count++;
    if (f.max_reviews !== "") count++;
    if (f.mx_valid_only) count++;
    if (f.has_notes) count++;
    return count;
  }

  function syncSegmentButtons() {
    const f = state.filters;
    const anySeg =
      f.starred_only ||
      f.has_whatsapp ||
      f.has_email ||
      f.has_website ||
      f.no_website ||
      f.has_social ||
      f.high_rated;
    const states = [
      ["segAll", !anySeg],
      ["fltStarred", f.starred_only],
      ["fltHasWa", f.has_whatsapp],
      ["fltHasEmail", f.has_email],
      ["fltHasWebsite", f.has_website],
      ["fltNoWebsite", f.no_website],
      ["fltHasSocial", f.has_social],
      ["fltHighRated", f.high_rated],
    ];
    states.forEach(([id, active]) => {
      const node = el(id);
      if (!node) return;
      node.setAttribute("aria-pressed", String(Boolean(active)));
      node.classList.toggle("is-active", Boolean(active));
    });

    const extraBtn = el("toggleExtraFilterBtn");
    if (extraBtn) {
      const extraCount = countExtraFilters();
      extraBtn.textContent = extraCount > 0 ? `Filter Lanjutan (${extraCount})` : "Filter Lanjutan";
      extraBtn.setAttribute("aria-pressed", String(extraCount > 0));
    }

    const resetBtn = el("resetFiltersBtn");
    if (resetBtn) {
      resetBtn.disabled = !hasActiveFilter();
    }
  }

  function syncDatabaseActionButtons() {
    const hasData = state.hasAnyDbData || state.leads.length > 0 || state.peopleSaved.length > 0 || state.jobs.length > 0 || state.investigations.length > 0;
    const backupBtn = el("downloadBackupBtn");
    const resetBtn = el("requestResetBtn");
    if (backupBtn) {
      backupBtn.disabled = !hasData;
      backupBtn.title = hasData ? "Unduh cadangan database SQLite" : "Belum ada data untuk di-backup";
    }
    if (resetBtn) {
      resetBtn.disabled = !hasData;
      resetBtn.title = hasData ? "Kosongkan seluruh database lokal" : "Database sudah kosong";
    }
    if (!hasData && el("confirmResetBox")) {
      el("confirmResetBox").hidden = true;
    }
  }

  function syncLeadActionButtons() {
    const hasLeads = state.leads.length > 0;
    const emailsCount = new Set(state.leads.map((x) => x.primary_email).filter(Boolean)).size;
    ["exportXlsxBtn", "exportCsvBtn", "exportJsonBtn"].forEach((id) => {
      const btn = el(id);
      if (!btn) return;
      btn.disabled = !hasLeads;
      btn.title = hasLeads ? `Ekspor ${state.leads.length} data bisnis` : "Tidak ada data bisnis untuk diekspor";
    });
    const copyBtn = el("copyEmailsBtn");
    if (copyBtn) {
      copyBtn.disabled = emailsCount === 0;
      copyBtn.textContent = emailsCount > 0 ? `Salin Email (${emailsCount})` : "Salin Email";
      copyBtn.title = emailsCount > 0 ? `Salin ${emailsCount} email unik` : "Tidak ada email pada daftar ini";
    }
  }

  function syncPeopleActionButtons() {
    const hasPeople = state.peopleSaved.length > 0;
    ["exportPeopleXlsxBtn", "exportPeopleCsvBtn", "exportPeopleJsonBtn"].forEach((id) => {
      const btn = el(id);
      if (!btn) return;
      btn.disabled = !hasPeople;
      btn.title = hasPeople ? `Ekspor ${state.peopleSaved.length} profil tersimpan` : "Belum ada profil tersimpan untuk diekspor";
    });
  }

  function syncPeopleLookupSubmitState() {
    const btn = el("runPeopleLookupBtn");
    if (!btn || btn.textContent === "Menelusuri...") return;
    const hasAny = ["pFullName", "pUsername", "pEmail", "pDomain"].some(
      (id) => el(id) && el(id).value.trim().length > 0
    );
    btn.disabled = !hasAny;
  }

  function syncDrawerNoteState() {
    const btn = el("saveDrawerNoteBtn");
    const input = el("drawerNoteInput");
    if (!btn || !input) return;
    btn.disabled = input.value.trim() === (state.drawerOriginalNote || "").trim();
  }

  function resetLeadFilters(reload = true) {
    state.filters = {
      starred_only: false,
      has_whatsapp: false,
      has_email: false,
      has_website: false,
      no_website: false,
      has_social: false,
      high_rated: false,
      mx_valid_only: false,
      has_notes: false,
      city: "",
      category: "",
      social_platform: "",
      enrichment_status: "",
      job_id: "",
      search: "",
      min_rating: "",
      max_rating: "",
      min_reviews: "",
      max_reviews: "",
      sort_by: "newest",
    };
    syncSegmentButtons();
    if (el("fltSearch")) el("fltSearch").value = "";
    if (el("fltCity")) el("fltCity").value = "";
    if (el("fltCategory")) el("fltCategory").value = "";
    if (el("fltSort")) el("fltSort").value = "newest";
    if (el("fltJob")) el("fltJob").value = "";
    if (el("fltSocialPlatform")) el("fltSocialPlatform").value = "";
    if (el("fltEnrichStatus")) el("fltEnrichStatus").value = "";
    if (el("fltMinRating")) el("fltMinRating").value = "";
    if (el("fltMaxRating")) el("fltMaxRating").value = "";
    if (el("fltMinReviews")) el("fltMinReviews").value = "";
    if (el("fltMaxReviews")) el("fltMaxReviews").value = "";
    if (el("fltMxValid")) el("fltMxValid").checked = false;
    if (el("fltHasNotes")) el("fltHasNotes").checked = false;
    if (reload) loadLeads();
  }

  function hasActiveFilter() {
    const f = state.filters;
    return Boolean(
      f.starred_only ||
        f.has_whatsapp ||
        f.has_email ||
        f.has_website ||
        f.no_website ||
        f.has_social ||
        f.high_rated ||
        f.mx_valid_only ||
        f.has_notes ||
        f.city ||
        f.category ||
        f.social_platform ||
        f.enrichment_status ||
        f.job_id ||
        f.search ||
        f.min_rating !== "" ||
        f.max_rating !== "" ||
        f.min_reviews !== "" ||
        f.max_reviews !== ""
    );
  }

  function applyClientLeadFallbackFilters(items) {
    const f = state.filters;
    return items.filter((lead) => {
      const hasWeb = Boolean(lead.has_website && lead.website_url);
      if (f.has_website && !hasWeb) return false;
      if (f.no_website && hasWeb) return false;
      if (f.has_whatsapp && !(lead.whatsapp_url || lead.phone_normalized)) return false;
      if (f.has_email && !lead.primary_email) return false;
      if (f.starred_only && !lead.is_starred) return false;
      const hasSocial = Boolean(
        lead.instagram_url || lead.facebook_url || lead.tiktok_url || lead.linkedin_url
      );
      if (f.has_social && !hasSocial) return false;
      if (f.social_platform) {
        const key = `${f.social_platform}_url`;
        if (!lead[key]) return false;
      }
      if (f.mx_valid_only && lead.email_mx_valid !== true) return false;
      if (f.has_notes && !(lead.notes && lead.notes.trim())) return false;
      if (f.category && (lead.category || "").toLowerCase() !== f.category.toLowerCase()) return false;
      if (f.enrichment_status) {
        const st = (lead.enrichment_status || "").toLowerCase();
        if (f.enrichment_status === "skipped" || f.enrichment_status === "no_website") {
          if (st !== "skipped" && st !== "no_website" && hasWeb) return false;
        } else if (st !== f.enrichment_status.toLowerCase()) {
          return false;
        }
      }
      const minR = f.high_rated
        ? Math.max(4.5, parseFloat(f.min_rating) || 0)
        : f.min_rating !== ""
          ? parseFloat(f.min_rating)
          : NaN;
      if (Number.isFinite(minR) && (lead.rating === null || lead.rating === undefined || lead.rating < minR)) {
        return false;
      }
      if (f.max_rating !== "" && Number.isFinite(parseFloat(f.max_rating))) {
        if (lead.rating === null || lead.rating === undefined || lead.rating > parseFloat(f.max_rating)) {
          return false;
        }
      }
      if (f.max_reviews !== "" && Number.isFinite(parseInt(f.max_reviews, 10))) {
        if ((lead.review_count || 0) > parseInt(f.max_reviews, 10)) return false;
      }
      return true;
    });
  }

  async function loadLeads() {
    el("leadsLoadingState").hidden = false;
    el("leadsErrorState").hidden = true;
    el("leadsEmptyState").hidden = true;
    el("leadsTableWrap").hidden = true;

    try {
      const params = buildFilterQuery();
      params.set("limit", state.staleBackendDetected ? "1000" : "200");
      const data = await api(`/api/leads?${params.toString()}`);
      const rawItems = data.items || [];
      if (state.staleBackendDetected) {
        state.leads = applyClientLeadFallbackFilters(rawItems);
        state.totalLeads = state.leads.length;
      } else {
        state.leads = rawItems;
        state.totalLeads = data.total ?? state.leads.length;
      }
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
    syncLeadActionButtons();
    syncDatabaseActionButtons();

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

      const waNum = lead.phone_normalized || "";
      const waHtml = lead.whatsapp_url
        ? `<div class="contact-inline"><a class="text-link mono-text" href="${escapeHtml(lead.whatsapp_url)}" target="_blank" rel="noopener noreferrer">WA ${escapeHtml(waNum)}</a><button type="button" class="copy-mini-btn" data-copy="${escapeHtml(waNum)}" data-copy-label="Nomor WA">Salin</button></div>`
        : waNum
          ? `<div class="contact-inline"><span class="mono-text">${escapeHtml(waNum)}</span><button type="button" class="copy-mini-btn" data-copy="${escapeHtml(waNum)}" data-copy-label="Telepon">Salin</button></div>`
          : "";

      const emailHtml = lead.primary_email
        ? `<div class="contact-inline"><a class="text-link" href="mailto:${escapeHtml(lead.primary_email)}">${escapeHtml(lead.primary_email)}</a>${mxTag}<button type="button" class="copy-mini-btn" data-copy="${escapeHtml(lead.primary_email)}" data-copy-label="Email">Salin</button></div>`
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
            ${waHtml}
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

  function openLeadDrawer(lead, trigger) {
    state.drawerMode = "lead";
    state.drawerTargetId = lead.id;
    state.lastFocusTrigger = trigger || document.activeElement;
    el("drawerCategory").textContent = `${lead.category || "Bisnis Lokal"}${lead.city ? " / " + lead.city : ""}`;
    el("drawerTitle").textContent = lead.business_name;
    state.drawerOriginalNote = lead.notes || "";
    el("drawerNoteInput").value = state.drawerOriginalNote;
    syncDrawerNoteState();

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
          openLeadDrawer(res.lead, state.lastFocusTrigger);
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

  function openPersonDrawer(person, trigger) {
    state.drawerMode = "person";
    state.drawerTargetId = person.id;
    state.lastFocusTrigger = trigger || document.activeElement;
    el("drawerCategory").textContent = `${person.role || "Profil Publik"}${person.company ? " / " + person.company : ""}`;
    el("drawerTitle").textContent = person.full_name;
    state.drawerOriginalNote = person.notes || "";
    el("drawerNoteInput").value = state.drawerOriginalNote;
    syncDrawerNoteState();

    const starBtn = el("drawerStarBtn");
    starBtn.setAttribute("aria-pressed", person.is_starred ? "true" : "false");
    starBtn.textContent = person.is_starred ? "Hapus dari Favorit" : "Tandai Favorit";

    const quick = [];
    if (person.primary_email) {
      quick.push(`<button type="button" class="btn btn-primary btn-sm" data-copy="${escapeHtml(person.primary_email)}" data-copy-label="Email">Salin Email</button>`);
    }
    if (person.website_url) {
      quick.push(`<a class="btn btn-secondary btn-sm" href="${escapeHtml(person.website_url)}" target="_blank" rel="noopener noreferrer">Buka Website</a>`);
    }
    el("drawerQuickActions").innerHTML = quick.join("");

    const profileLinks = (person.profiles || [])
      .filter((p) => p && p.url)
      .map((p) => `<a class="text-link" href="${escapeHtml(p.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(p.label || p.url)}</a>`)
      .join(" / ");

    el("drawerDetailsList").innerHTML = `
      <dt>Username</dt><dd class="mono-text">${person.username ? "@" + escapeHtml(person.username) : "-"}</dd>
      <dt>Organisasi</dt><dd>${escapeHtml(person.company || "-")}</dd>
      <dt>Lokasi</dt><dd>${escapeHtml(person.location || "-")}</dd>
      <dt>Email Publik</dt><dd class="mono-text">${escapeHtml(person.primary_email || "-")}</dd>
      <dt>Bio</dt><dd>${escapeHtml(person.bio || "-")}</dd>
      <dt>Tautan Profil</dt><dd>${profileLinks || "-"}</dd>
    `;

    el("detailDrawer").hidden = false;
    el("closeDrawerDetailBtn").focus();
  }

  function closeDetailDrawer() {
    el("detailDrawer").hidden = true;
    state.drawerMode = null;
    state.drawerTargetId = null;
    if (state.lastFocusTrigger && typeof state.lastFocusTrigger.focus === "function") {
      state.lastFocusTrigger.focus();
    }
  }

  /* Public People & OSINT Explorer */
  function renderDossierPlatforms() {
    const data = state.peopleLookupData;
    const grid = el("dossierPlatformsGrid");
    if (!data || !data.platforms || data.platforms.length === 0) {
      el("dossierPlatformsSection").hidden = true;
      return;
    }
    el("dossierPlatformsSection").hidden = false;

    const filtered = data.platforms.filter((item) => {
      if (state.peoplePlatFilter === "found") return item.status === "found";
      if (state.peoplePlatFilter === "restricted") return item.status === "restricted";
      return true;
    });

    if (filtered.length === 0) {
      grid.innerHTML = '<p class="card-copy">Tidak ada platform pada filter ini.</p>';
      return;
    }

    const badgeMap = {
      found: { text: "Ditemukan", cls: "is-ok" },
      not_found: { text: "Tidak Ada", cls: "" },
      restricted: { text: "Cek Manual", cls: "is-warn" },
      error: { text: "Timeout", cls: "is-danger" },
    };

    grid.innerHTML = filtered
      .map((item) => {
        const badge = badgeMap[item.status] || badgeMap.error;
        const confTag =
          item.status === "found" && Number(item.confidence) > 0
            ? `<span class="status-tag ${Number(item.confidence) >= 75 ? "is-ok" : "is-warn"} mono-text">${escapeHtml(item.confidence)}% ${escapeHtml(item.confidence_label || "")}</span>`
            : `<span class="status-tag ${badge.cls}">${badge.text}</span>`;
        const reasonsHtml =
          Array.isArray(item.match_reasons) && item.match_reasons.length > 0
            ? `<span class="row-sub match-reason-line">${escapeHtml(item.match_reasons.slice(0, 2).join(" | "))}</span>`
            : "";
        const statsMeta =
          item.extra && item.extra.public_repos !== undefined
            ? `<span class="row-sub mono-text">${item.extra.public_repos} repo / ${item.extra.followers || 0} followers</span>`
            : "";
        return `
          <div class="platform-item ${item.status === "found" ? "is-found" : ""}">
            <div class="platform-item-top">
              <strong>${escapeHtml(item.label)}</strong>
              ${confTag}
            </div>
            ${item.title ? `<span class="row-sub">${escapeHtml(item.title)}</span>` : ""}
            ${item.bio ? `<span class="row-sub">${escapeHtml(item.bio.slice(0, 140))}</span>` : ""}
            ${reasonsHtml}
            ${statsMeta}
            <div class="contact-inline">
              <a class="text-link mono-text" href="${escapeHtml(item.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(item.url)}</a>
              <button type="button" class="copy-mini-btn" data-copy="${escapeHtml(item.url)}" data-copy-label="Link ${escapeHtml(item.label)}">Salin Link</button>
            </div>
          </div>
        `;
      })
      .join("");
  }

  function renderPeopleLookupResult(data) {
    state.peopleLookupData = data;
    const foundCount = (data.platforms || []).filter((p) => p.status === "found").length;
    state.peoplePlatFilter = foundCount > 0 ? "found" : "all";
    document.querySelectorAll("[data-plat-filter]").forEach((b) => {
      b.classList.toggle("is-selected", (b.dataset.platFilter || "all") === state.peoplePlatFilter);
    });
    const s = data.summary || {};

    el("dossierName").textContent = s.full_name || "Profil Publik";
    const saveDossierBtn = el("saveDossierBtn");
    if (saveDossierBtn) {
      saveDossierBtn.disabled = !(s.full_name || s.username || s.primary_email);
    }
    const metaParts = [
      s.username ? `@${s.username}` : "",
      s.company || "",
      s.location || "",
    ].filter(Boolean);
    el("dossierMeta").textContent = metaParts.join(" / ") || "Hasil Penelusuran Sumber Publik";
    el("dossierBio").textContent = s.bio || "Ringkasan diambil dari sumber publik yang tersedia.";

    const contacts = [];
    if (s.primary_email) {
      const mxLabel = s.email_mx_valid === true ? " (MX Valid)" : s.email_mx_valid === false ? " (MX Gagal)" : "";
      contacts.push(
        `<button type="button" class="copy-chip mono-text" data-copy="${escapeHtml(s.primary_email)}" data-copy-label="Email">${escapeHtml(s.primary_email)}${mxLabel}</button>`
      );
    }
    if (s.website_url) {
      contacts.push(
        `<a class="copy-chip" href="${escapeHtml(s.website_url)}" target="_blank" rel="noopener noreferrer">Website: ${escapeHtml(s.website_url.replace(/^https?:\/\//, ""))}</a>`
      );
    }
    if (data.gravatar && data.gravatar.profile_url) {
      contacts.push(
        `<a class="copy-chip" href="${escapeHtml(data.gravatar.profile_url)}" target="_blank" rel="noopener noreferrer">Gravatar Terdeteksi</a>`
      );
    }
    el("dossierContactsBar").innerHTML =
      contacts.join("") || '<span class="row-sub">Belum ada email atau website publik langsung terdeteksi.</span>';

    renderDossierPlatforms();

    const patterns = data.email_patterns || [];
    if (patterns.length > 0) {
      el("dossierEmailPatternsSection").hidden = false;
      el("dossierEmailPatterns").innerHTML = patterns
        .map(
          (addr) =>
            `<button type="button" class="copy-chip mono-text" data-copy="${escapeHtml(addr)}" data-copy-label="Pola email">${escapeHtml(addr)}</button>`
        )
        .join("");
    } else {
      el("dossierEmailPatternsSection").hidden = true;
    }

    const team = data.website_team || [];
    if (team.length > 0) {
      el("dossierTeamSection").hidden = false;
      el("dossierTeamList").innerHTML = team
        .map(
          (member, idx) => `
            <div class="team-item">
              <strong>${escapeHtml(member.name)}</strong>
              <span class="row-sub">${escapeHtml(member.role || member.source || "Website")}</span>
              ${member.email ? `<span class="row-sub mono-text">${escapeHtml(member.email)}</span>` : ""}
              <div class="form-row-actions">
                ${member.profile_url ? `<a class="text-link" href="${escapeHtml(member.profile_url)}" target="_blank" rel="noopener noreferrer">Profil</a>` : ""}
                <button type="button" class="btn btn-secondary btn-sm" data-save-team-idx="${idx}">Simpan</button>
              </div>
            </div>
          `
        )
        .join("");
    } else {
      el("dossierTeamSection").hidden = true;
    }

    const links = data.search_links || [];
    if (links.length > 0) {
      el("dossierSearchLinksSection").hidden = false;
      el("dossierSearchLinks").innerHTML = links
        .map(
          (item) =>
            `<a class="copy-chip" href="${escapeHtml(item.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(item.label)}</a>`
        )
        .join("");
    } else {
      el("dossierSearchLinksSection").hidden = true;
    }

    el("peopleLoadingState").hidden = true;
    el("peopleErrorState").hidden = true;
    el("peopleResultContent").hidden = false;
  }

  async function loadSavedPeople() {
    const params = new URLSearchParams();
    if (state.peopleFilter.search) params.set("search", state.peopleFilter.search);
    if (state.peopleFilter.starred_only) params.set("starred_only", "true");
    try {
      const data = await api(`/api/people?${params.toString()}`);
      state.peopleSaved = data.items || [];
      el("peopleCountLabel").textContent = `${state.peopleSaved.length} profil tersimpan di SQLite lokal`;
      renderSavedPeople();
    } catch (err) {
      showToast(`Gagal memuat koleksi profil: ${err.message}`, "error");
    }
  }

  function renderSavedPeople() {
    syncPeopleActionButtons();
    syncDatabaseActionButtons();
    const grid = el("peopleSavedGrid");
    if (state.peopleSaved.length === 0) {
      el("peopleSavedEmpty").hidden = false;
      grid.hidden = true;
      return;
    }
    el("peopleSavedEmpty").hidden = true;
    grid.hidden = false;
    grid.innerHTML = "";

    state.peopleSaved.forEach((person) => {
      const card = document.createElement("article");
      card.className = "person-card";
      const countProfiles = (person.profiles || []).length;
      card.innerHTML = `
        <div class="person-card-head">
          <div>
            <button type="button" class="row-title-btn" data-person-action="open" data-id="${person.id}">${escapeHtml(person.full_name)}</button>
            <span class="row-sub">${person.username ? "@" + escapeHtml(person.username) + " / " : ""}${escapeHtml(person.company || person.role || "Profil publik")}</span>
            ${person.location ? `<span class="row-sub">${escapeHtml(person.location)}</span>` : ""}
          </div>
          <span class="status-tag">${countProfiles} tautan</span>
        </div>
        ${
          person.primary_email
            ? `<div class="contact-inline"><span class="mono-text row-sub">${escapeHtml(person.primary_email)}</span><button type="button" class="copy-mini-btn" data-copy="${escapeHtml(person.primary_email)}" data-copy-label="Email">Salin</button></div>`
            : ""
        }
        ${person.notes ? `<div class="row-note-chip">${escapeHtml(person.notes)}</div>` : ""}
        <div class="person-card-actions">
          <button type="button" class="star-btn" data-person-action="star" data-id="${person.id}" aria-pressed="${person.is_starred ? "true" : "false"}">${person.is_starred ? "Favorit" : "Tandai"}</button>
          <button type="button" class="btn btn-secondary btn-sm" data-person-action="open" data-id="${person.id}">Detail</button>
        </div>
      `;
      grid.appendChild(card);
    });
  }

  function initPeopleExplorer() {
    ["pFullName", "pUsername", "pEmail", "pDomain"].forEach((id) => {
      const node = el(id);
      if (node) node.addEventListener("input", syncPeopleLookupSubmitState);
    });
    syncPeopleLookupSubmitState();

    el("peopleLookupForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const payload = {
        full_name: el("pFullName").value.trim(),
        username: el("pUsername").value.trim(),
        email: el("pEmail").value.trim(),
        domain: el("pDomain").value.trim(),
        company: el("pCompany").value.trim(),
        city: el("pCity").value.trim(),
        check_mx: el("pCheckMx").checked,
      };
      if (!payload.full_name && !payload.username && !payload.email && !payload.domain) {
        showToast("Isi minimal satu kolom: Nama, Username, Email, atau Domain.", "error");
        el("pFullName").focus();
        return;
      }

      el("peopleResultCard").hidden = false;
      el("peopleResultContent").hidden = true;
      el("peopleErrorState").hidden = true;
      el("peopleLoadingState").hidden = false;
      const btn = el("runPeopleLookupBtn");
      btn.disabled = true;
      btn.textContent = "Menelusuri...";

      try {
        const res = await api("/api/people/lookup", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        renderPeopleLookupResult(res);
      } catch (err) {
        el("peopleLoadingState").hidden = true;
        el("peopleErrorText").textContent = err.message;
        el("peopleErrorState").hidden = false;
      } finally {
        btn.textContent = "Telusuri Profil Publik";
        syncPeopleLookupSubmitState();
      }
    });

    document.querySelectorAll("[data-plat-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.peoplePlatFilter = btn.dataset.platFilter || "all";
        document.querySelectorAll("[data-plat-filter]").forEach((b) => {
          b.classList.toggle("is-selected", b === btn);
        });
        renderDossierPlatforms();
      });
    });

    el("saveDossierBtn").addEventListener("click", async () => {
      const btn = el("saveDossierBtn");
      if (!state.peopleLookupData || btn.disabled) return;
      btn.disabled = true;
      const s = state.peopleLookupData.summary || {};
      const foundProfiles = (state.peopleLookupData.platforms || [])
        .filter((p) => p.status === "found")
        .map((p) => ({ label: p.label, url: p.url }));
      if (state.peopleLookupData.gravatar && state.peopleLookupData.gravatar.profile_url) {
        foundProfiles.push({ label: "Gravatar", url: state.peopleLookupData.gravatar.profile_url });
      }
      try {
        const res = await api("/api/people", {
          method: "POST",
          body: JSON.stringify({
            full_name: s.full_name || "Profil Publik",
            username: s.username || "",
            company: s.company || "",
            location: s.location || "",
            primary_email: s.primary_email || "",
            email_mx_valid: s.email_mx_valid,
            website_url: s.website_url || "",
            bio: s.bio || "",
            profiles: foundProfiles,
          }),
        });
        showToast(
          res.created ? `Profil "${res.person.full_name}" disimpan.` : `Profil "${res.person.full_name}" diperbarui.`,
          "ok"
        );
        loadSavedPeople();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });

    el("dossierTeamList").addEventListener("click", async (e) => {
      const btn = e.target.closest("button[data-save-team-idx]");
      if (!btn || btn.disabled || !state.peopleLookupData) return;
      const member = (state.peopleLookupData.website_team || [])[Number(btn.dataset.saveTeamIdx)];
      if (!member) return;
      btn.disabled = true;
      try {
        await api("/api/people", {
          method: "POST",
          body: JSON.stringify({
            full_name: member.name,
            role: member.role || "",
            company: state.peopleLookupData.summary.company || "",
            primary_email: member.email || "",
            website_url: state.peopleLookupData.summary.website_url || "",
            profiles: member.profile_url ? [{ label: "Profil", url: member.profile_url }] : [],
          }),
        });
        showToast(`Profil "${member.name}" disimpan ke koleksi.`, "ok");
        loadSavedPeople();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });

    let pTimer = null;
    el("fltPeopleSearch").addEventListener("input", () => {
      state.peopleFilter.search = el("fltPeopleSearch").value.trim();
      clearTimeout(pTimer);
      pTimer = setTimeout(loadSavedPeople, 200);
    });

    el("fltPeopleStarred").addEventListener("click", () => {
      state.peopleFilter.starred_only = !state.peopleFilter.starred_only;
      el("fltPeopleStarred").setAttribute("aria-pressed", String(state.peopleFilter.starred_only));
      loadSavedPeople();
    });

    function peopleExportQuery() {
      const p = new URLSearchParams();
      if (state.peopleFilter.search) p.set("search", state.peopleFilter.search);
      if (state.peopleFilter.starred_only) p.set("starred_only", "true");
      return p.toString();
    }

    el("exportPeopleXlsxBtn").addEventListener("click", () => {
      if (state.peopleSaved.length === 0) {
        showToast("Belum ada profil tersimpan untuk diekspor.", "error");
        return;
      }
      const qs = peopleExportQuery();
      triggerDownload(`/api/people/export/xlsx${qs ? "?" + qs : ""}`);
    });
    el("exportPeopleCsvBtn").addEventListener("click", () => {
      if (state.peopleSaved.length === 0) {
        showToast("Belum ada profil tersimpan untuk diekspor.", "error");
        return;
      }
      const qs = peopleExportQuery();
      triggerDownload(`/api/people/export/csv${qs ? "?" + qs : ""}`);
    });
    el("exportPeopleJsonBtn").addEventListener("click", () => {
      if (state.peopleSaved.length === 0) {
        showToast("Belum ada profil tersimpan untuk diekspor.", "error");
        return;
      }
      const qs = peopleExportQuery();
      triggerDownload(`/api/people/export/json${qs ? "?" + qs : ""}`);
    });

    el("peopleSavedGrid").addEventListener("click", async (e) => {
      const btn = e.target.closest("button[data-person-action]");
      if (!btn) return;
      const id = Number(btn.dataset.id);
      const action = btn.dataset.personAction;
      if (action === "open") {
        const target = state.peopleSaved.find((p) => p.id === id);
        if (target) openPersonDrawer(target, btn);
      } else if (action === "star") {
        if (btn.disabled) return;
        const current = btn.getAttribute("aria-pressed") === "true";
        btn.disabled = true;
        try {
          await api(`/api/people/${id}`, {
            method: "PATCH",
            body: JSON.stringify({ is_starred: !current }),
          });
          await loadSavedPeople();
        } catch (err) {
          showToast(err.message, "error");
          btn.disabled = false;
        }
      }
    });
  }

  /* Command Palette (Ctrl+K) */
  function openCmdPalette(trigger) {
    state.lastFocusTrigger = trigger || document.activeElement;
    el("cmdPaletteModal").hidden = false;
    el("cmdPaletteInput").value = "";
    el("cmdPaletteInput").focus();
    refreshCmdResults("");
  }

  function closeCmdPalette() {
    el("cmdPaletteModal").hidden = true;
    if (state.lastFocusTrigger && typeof state.lastFocusTrigger.focus === "function") {
      state.lastFocusTrigger.focus();
    }
  }

  async function refreshCmdResults(query) {
    const q = query.trim().toLowerCase();
    const baseCommands = [
      { group: "Navigasi", label: "Buka Eksplorasi Data Mendalam", sub: "Tab Eksplorasi", run: () => switchView("explore") },
      { group: "Navigasi", label: "Buka Scraper & Data Bisnis", sub: "Tab Bisnis", run: () => switchView("leads") },
      { group: "Navigasi", label: "Buka Cari Profil & Kontak Publik", sub: "Tab Profil", run: () => switchView("people") },
      { group: "Navigasi", label: "Buka Riwayat Scraping", sub: "Tab Riwayat", run: () => switchView("jobs") },
      { group: "Navigasi", label: "Buka Pengaturan & Backup SQLite", sub: "Tab Setelan", run: () => switchView("settings") },
      { group: "Aksi Cepat", label: "Tambah Data Bisnis Manual", sub: "Dialog", run: () => { switchView("leads"); el("openManualLeadBtn").click(); } },
      { group: "Aksi Cepat", label: "Ubah Tema Gelap / Terang", sub: "Tampilan", run: () => el("themeToggleBtn").click() },
      { group: "Aksi Cepat", label: "Unduh Backup Database SQLite (.db)", sub: "Backup", run: () => triggerDownload("/api/backup/db") },
    ];

    const items = [];
    if (query.trim().length >= 2) {
      const rawQ = query.trim();
      items.push({
        group: "Eksplorasi",
        label: `Cari "${rawQ}" di Eksplorasi`,
        sub: DEEP_TYPE_LABELS[clientClassifyQuery(rawQ)] || "Otomatis",
        run: () => {
          switchView("explore");
          el("deepQueryInput").value = rawQ;
          updateDetectBadge();
          syncDeepSubmitState();
          runDeepSearch(rawQ, "auto");
        },
      });
    }

    baseCommands
      .filter((cmd) => !q || cmd.label.toLowerCase().includes(q) || cmd.sub.toLowerCase().includes(q))
      .forEach((cmd) => items.push(cmd));

    if (q.length >= 1) {
      try {
        const res = await api(`/api/search/global?q=${encodeURIComponent(query.trim())}`);
        (res.leads || []).forEach((lead) => {
          items.push({
            group: "Data Bisnis Tersimpan",
            label: lead.business_name,
            sub: lead.city || lead.category || "Bisnis",
            run: () => {
              switchView("leads");
              openLeadDrawer(lead, el("openCmdPaletteBtn"));
            },
          });
        });
        (res.people || []).forEach((person) => {
          items.push({
            group: "Profil Publik Tersimpan",
            label: person.full_name,
            sub: person.username ? `@${person.username}` : person.company || "Profil",
            run: () => {
              switchView("people");
              openPersonDrawer(person, el("openCmdPaletteBtn"));
            },
          });
        });
      } catch {
        // Keep local commands available if search request fails.
      }
    }

    state.cmdItems = items;
    state.cmdIndex = 0;
    renderCmdResults();
  }

  function renderCmdResults() {
    const box = el("cmdPaletteResults");
    if (state.cmdItems.length === 0) {
      box.innerHTML = '<div class="cmd-group-label">Tidak ada hasil yang cocok.</div>';
      return;
    }
    let lastGroup = "";
    const parts = [];
    state.cmdItems.forEach((item, idx) => {
      if (item.group !== lastGroup) {
        lastGroup = item.group;
        parts.push(`<div class="cmd-group-label">${escapeHtml(item.group)}</div>`);
      }
      parts.push(`
        <button type="button" class="cmd-item ${idx === state.cmdIndex ? "is-selected" : ""}" role="option" data-cmd-idx="${idx}">
          <span>${escapeHtml(item.label)}</span>
          <span class="cmd-item-sub">${escapeHtml(item.sub)}</span>
        </button>
      `);
    });
    box.innerHTML = parts.join("");
  }

  function initCommandPalette() {
    el("openCmdPaletteBtn").addEventListener("click", (e) => openCmdPalette(e.currentTarget));
    el("closeCmdPaletteBtn").addEventListener("click", closeCmdPalette);
    el("cmdPaletteModal").addEventListener("click", (e) => {
      if (e.target === el("cmdPaletteModal")) closeCmdPalette();
    });

    let cmdTimer = null;
    el("cmdPaletteInput").addEventListener("input", () => {
      clearTimeout(cmdTimer);
      cmdTimer = setTimeout(() => refreshCmdResults(el("cmdPaletteInput").value), 120);
    });

    el("cmdPaletteInput").addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (state.cmdItems.length > 0) {
          state.cmdIndex = (state.cmdIndex + 1) % state.cmdItems.length;
          renderCmdResults();
        }
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        if (state.cmdItems.length > 0) {
          state.cmdIndex = (state.cmdIndex - 1 + state.cmdItems.length) % state.cmdItems.length;
          renderCmdResults();
        }
      } else if (e.key === "Enter") {
        e.preventDefault();
        const chosen = state.cmdItems[state.cmdIndex];
        if (chosen) {
          closeCmdPalette();
          chosen.run();
        }
      }
    });

    el("cmdPaletteResults").addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-cmd-idx]");
      if (!btn) return;
      const chosen = state.cmdItems[Number(btn.dataset.cmdIdx)];
      if (chosen) {
        closeCmdPalette();
        chosen.run();
      }
    });
  }

  function syncJobFilterDropdown(jobs) {
    const select = el("fltJob");
    const desired = state.filters.job_id || select.value;
    select.innerHTML = '<option value="">Semua job</option>';
    jobs.forEach((job) => {
      const opt = document.createElement("option");
      opt.value = String(job.id);
      opt.textContent = `#${job.id} ${job.keyword}`;
      select.appendChild(opt);
    });
    if (desired && jobs.some((j) => String(j.id) === String(desired))) {
      select.value = String(desired);
    }
  }

  function isJobActiveStatus(status) {
    return status === "queued" || status === "running" || status === "paused";
  }

  function syncScrapeLockState() {
    const locked = state.isSubmittingScrape || isJobActiveStatus(state.activeJobStatus);
    const kwReady = el("inputKeyword") ? el("inputKeyword").value.trim().length >= 2 : false;
    const cityReady = el("inputCities") ? el("inputCities").value.trim().length > 0 : false;
    const btn = el("startScrapeBtn");
    if (btn) {
      btn.disabled = locked || !kwReady || !cityReady;
      if (state.isSubmittingScrape) {
        btn.textContent = "Memulai...";
      } else if (state.activeJobStatus === "paused") {
        btn.textContent = "Scraping Dijeda...";
      } else if (isJobActiveStatus(state.activeJobStatus)) {
        btn.textContent = "Scraping Berjalan...";
      } else {
        btn.textContent = "Mulai Scraping";
      }
    }
    ["inputKeyword", "inputCities", "inputMaxLeads"].forEach((id) => {
      const node = el(id);
      if (node) node.disabled = locked;
    });
    document.querySelectorAll('button[data-job-action="enrich"]').forEach((eBtn) => {
      const hasSaved = Number(eBtn.dataset.saved || 0) > 0;
      eBtn.disabled = locked || !hasSaved;
    });
    const escalateBtn = el("deepEscalateMapsBtn");
    if (escalateBtn && !escalateBtn.hidden) {
      escalateBtn.disabled = locked;
    }
  }

  async function hydrateActiveJobLogs(jobId) {
    try {
      const data = await api(`/api/jobs/${jobId}`);
      if (state.activeJobId !== jobId) return;
      const list = el("liveLogList");
      list.innerHTML = "";
      (data.logs || []).forEach((entry) => appendLogEntry(entry));
    } catch {
      // Ignore transient hydration error; SSE continues delivering live logs.
    }
  }

  function dismissLiveJobStrip() {
    state.activeJobId = null;
    state.activeJobStatus = null;
    el("liveJobStrip").hidden = true;
    el("liveLogDrawer").hidden = true;
    el("liveLogList").innerHTML = "";
    el("btnToggleLog").setAttribute("aria-expanded", "false");
    el("btnToggleLog").textContent = "Lihat Log";
    el("btnDismissJob").hidden = true;
    syncScrapeLockState();
  }

  function renderLiveJobStrip(job) {
    const strip = el("liveJobStrip");
    if (!job) {
      dismissLiveJobStrip();
      return;
    }
    const isActive = isJobActiveStatus(job.status);
    if (!isActive) {
      if (state.activeJobId !== job.id) {
        strip.hidden = true;
        syncScrapeLockState();
        return;
      }
      state.activeJobStatus = job.status;
      updateLiveJobFields(job);
      syncScrapeLockState();
      return;
    }
    const switchedJob = state.activeJobId !== job.id;
    state.activeJobId = job.id;
    state.activeJobStatus = job.status;
    strip.hidden = false;
    updateLiveJobFields(job);
    syncScrapeLockState();
    if (switchedJob && el("liveLogList").children.length === 0) {
      hydrateActiveJobLogs(job.id);
    }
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
    const isActive = isRunning || isPaused;

    const pauseBtn = el("btnPauseJob");
    const resumeBtn = el("btnResumeJob");
    const stopBtn = el("btnStopJob");
    const dismissBtn = el("btnDismissJob");

    pauseBtn.hidden = !isRunning;
    pauseBtn.disabled = !isRunning;
    resumeBtn.hidden = !isPaused;
    resumeBtn.disabled = !isPaused;
    stopBtn.hidden = !isActive;
    stopBtn.disabled = !isActive;
    stopBtn.textContent = "Hentikan";
    if (dismissBtn) dismissBtn.hidden = isActive;
  }

  function appendLogEntry(entry) {
    const list = el("liveLogList");
    const li = document.createElement("li");
    li.className = "mono-text";
    li.textContent = `[${entry.time}] ${entry.message}`;
    list.appendChild(li);
    while (list.children.length > 80) list.removeChild(list.firstChild);
    const drawer = el("liveLogDrawer");
    if (drawer && !drawer.hidden) {
      requestAnimationFrame(() => {
        drawer.scrollTop = drawer.scrollHeight;
      });
    }
  }

  async function loadJobs() {
    try {
      const data = await api("/api/jobs");
      state.jobs = data.items || [];
      syncJobFilterDropdown(state.jobs);
      renderJobsCards();
      const active = state.jobs.find((j) => isJobActiveStatus(j.status));
      if (active) {
        renderLiveJobStrip(active);
      } else if (state.activeJobId !== null) {
        const tracked = state.jobs.find((j) => j.id === state.activeJobId);
        if (tracked) {
          state.activeJobStatus = tracked.status;
          updateLiveJobFields(tracked);
        } else {
          dismissLiveJobStrip();
        }
        syncScrapeLockState();
      } else {
        state.activeJobStatus = null;
        syncScrapeLockState();
      }
    } catch (err) {
      showToast(`Gagal memuat riwayat job: ${err.message}`, "error");
    }
  }

  function renderJobsCards() {
    syncDatabaseActionButtons();
    if (state.jobs.length === 0) {
      el("jobsEmptyState").hidden = false;
      el("jobsTableWrap").hidden = true;
      return;
    }
    el("jobsEmptyState").hidden = true;
    el("jobsTableWrap").hidden = false;
    const container = el("jobsTableBody");
    container.innerHTML = "";
    const anyActive = state.isSubmittingScrape || isJobActiveStatus(state.activeJobStatus);

    state.jobs.forEach((job) => {
      const info = statusTagInfo(job.status);
      const isActive = isJobActiveStatus(job.status);
      const canEnrich = !anyActive && Number(job.total_saved || 0) > 0;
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
          <button type="button" class="btn btn-secondary btn-sm" data-job-action="filter" data-id="${job.id}" ${Number(job.total_saved || 0) === 0 ? "disabled" : ""}>Lihat Data</button>
          ${
            !isActive
              ? `<button type="button" class="btn btn-secondary btn-sm" data-job-action="enrich" data-id="${job.id}" data-saved="${job.total_saved || 0}" ${canEnrich ? "" : "disabled"}>Enrich Ulang</button>`
              : `<button type="button" class="btn btn-danger btn-sm" data-job-action="stop" data-id="${job.id}">Hentikan</button>`
          }
          <button type="button" class="btn btn-danger btn-sm" data-job-action="delete" data-id="${job.id}">Hapus</button>
        </div>
      `;
      container.appendChild(card);
    });
  }

  function initScrapeForm() {
    ["inputKeyword", "inputCities"].forEach((id) => {
      const node = el(id);
      if (node) node.addEventListener("input", syncScrapeLockState);
    });
    syncScrapeLockState();

    el("toggleAdvancedScrapeBtn").addEventListener("click", () => {
      const box = el("advancedScrapeOptions");
      const open = box.hidden;
      box.hidden = !open;
      el("toggleAdvancedScrapeBtn").setAttribute("aria-expanded", String(open));
    });

    el("scrapeForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (state.isSubmittingScrape || isJobActiveStatus(state.activeJobStatus)) {
        showToast("Proses scraping masih berjalan. Hentikan atau tunggu selesai terlebih dahulu.", "error");
        return;
      }

      const keyword = el("inputKeyword").value.trim();
      const cities = el("inputCities")
        .value.split(/[\n,]+/)
        .map((c) => c.trim())
        .filter(Boolean);
      const parsedMax = parseInt(el("inputMaxLeads").value, 10);
      const maxLeads = Number.isFinite(parsedMax) ? Math.max(1, Math.min(500, parsedMax)) : 20;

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

      state.isSubmittingScrape = true;
      syncScrapeLockState();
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
        state.activeJobStatus = res.job.status;
        renderLiveJobStrip(res.job);
        showToast(`Pencarian #${res.job.id} untuk "${res.job.keyword}" dimulai.`, "ok");
        loadJobs();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        state.isSubmittingScrape = false;
        syncScrapeLockState();
      }
    });

    el("btnPauseJob").addEventListener("click", async () => {
      if (!state.activeJobId || !isJobActiveStatus(state.activeJobStatus)) return;
      const btn = el("btnPauseJob");
      btn.disabled = true;
      try {
        const res = await api(`/api/jobs/${state.activeJobId}/pause`, { method: "POST" });
        state.activeJobStatus = res.job.status;
        updateLiveJobFields(res.job);
        syncScrapeLockState();
      } catch (err) {
        showToast(err.message, "error");
        btn.disabled = false;
      }
    });

    el("btnResumeJob").addEventListener("click", async () => {
      if (!state.activeJobId || state.activeJobStatus !== "paused") return;
      const btn = el("btnResumeJob");
      btn.disabled = true;
      try {
        const res = await api(`/api/jobs/${state.activeJobId}/resume`, { method: "POST" });
        state.activeJobStatus = res.job.status;
        updateLiveJobFields(res.job);
        syncScrapeLockState();
      } catch (err) {
        showToast(err.message, "error");
        btn.disabled = false;
      }
    });

    el("btnStopJob").addEventListener("click", async () => {
      if (!state.activeJobId || !isJobActiveStatus(state.activeJobStatus)) return;
      const btn = el("btnStopJob");
      btn.disabled = true;
      btn.textContent = "Menghentikan...";
      el("btnPauseJob").disabled = true;
      el("btnResumeJob").disabled = true;
      try {
        const res = await api(`/api/jobs/${state.activeJobId}/stop`, { method: "POST" });
        state.activeJobStatus = res.job.status;
        updateLiveJobFields(res.job);
        syncScrapeLockState();
        loadJobs();
        loadLeads();
      } catch (err) {
        showToast(err.message, "error");
        loadJobs();
      }
    });

    el("btnToggleLog").addEventListener("click", () => {
      const drawer = el("liveLogDrawer");
      const open = drawer.hidden;
      drawer.hidden = !open;
      el("btnToggleLog").setAttribute("aria-expanded", String(open));
      el("btnToggleLog").textContent = open ? "Tutup Log" : "Lihat Log";
      if (open) {
        requestAnimationFrame(() => {
          drawer.scrollTop = drawer.scrollHeight;
        });
      }
    });

    const dismissBtn = el("btnDismissJob");
    if (dismissBtn) {
      dismissBtn.addEventListener("click", dismissLiveJobStrip);
    }
  }

  function initFiltersAndActions() {
    el("segAll").addEventListener("click", () => {
      state.filters.starred_only = false;
      state.filters.has_whatsapp = false;
      state.filters.has_email = false;
      state.filters.has_website = false;
      state.filters.no_website = false;
      state.filters.has_social = false;
      state.filters.high_rated = false;
      syncSegmentButtons();
      loadLeads();
    });

    const toggleSegments = [
      ["fltStarred", "starred_only"],
      ["fltHasWa", "has_whatsapp"],
      ["fltHasEmail", "has_email"],
      ["fltHasWebsite", "has_website"],
      ["fltNoWebsite", "no_website"],
      ["fltHasSocial", "has_social"],
      ["fltHighRated", "high_rated"],
    ];

    toggleSegments.forEach(([id, key]) => {
      const btn = el(id);
      if (!btn) return;
      btn.addEventListener("click", () => {
        state.filters[key] = !state.filters[key];
        if (key === "has_website" && state.filters.has_website) {
          state.filters.no_website = false;
        } else if (key === "no_website" && state.filters.no_website) {
          state.filters.has_website = false;
        }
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
    if (el("fltCategory")) {
      el("fltCategory").addEventListener("change", () => {
        state.filters.category = el("fltCategory").value;
        loadLeads();
      });
    }
    el("fltSort").addEventListener("change", () => {
      state.filters.sort_by = el("fltSort").value;
      loadLeads();
    });
    el("fltJob").addEventListener("change", () => {
      state.filters.job_id = el("fltJob").value;
      syncSegmentButtons();
      loadLeads();
    });
    if (el("fltSocialPlatform")) {
      el("fltSocialPlatform").addEventListener("change", () => {
        state.filters.social_platform = el("fltSocialPlatform").value;
        syncSegmentButtons();
        loadLeads();
      });
    }
    if (el("fltEnrichStatus")) {
      el("fltEnrichStatus").addEventListener("change", () => {
        state.filters.enrichment_status = el("fltEnrichStatus").value;
        syncSegmentButtons();
        loadLeads();
      });
    }
    let numTimer = null;
    function applyNumericFilters(sourceKey, immediate = false) {
      const clampInput = (id, min, max, isInt) => {
        const node = el(id);
        if (!node) return "";
        const raw = node.value.trim();
        if (raw === "") return "";
        const val = isInt ? parseInt(raw, 10) : parseFloat(raw);
        if (!Number.isFinite(val)) return "";
        const clamped = Math.max(min, Math.min(max, val));
        if (immediate && clamped !== val) node.value = String(clamped);
        return String(clamped);
      };

      state.filters.min_rating = clampInput("fltMinRating", 0, 5, false);
      state.filters.max_rating = clampInput("fltMaxRating", 0, 5, false);
      state.filters.min_reviews = clampInput("fltMinReviews", 0, 10000000, true);
      state.filters.max_reviews = clampInput("fltMaxReviews", 0, 10000000, true);

      if (
        state.filters.min_rating !== "" &&
        state.filters.max_rating !== "" &&
        parseFloat(state.filters.min_rating) > parseFloat(state.filters.max_rating)
      ) {
        if (sourceKey === "min_rating") {
          state.filters.max_rating = state.filters.min_rating;
          if (el("fltMaxRating")) el("fltMaxRating").value = state.filters.max_rating;
        } else {
          state.filters.min_rating = state.filters.max_rating;
          if (el("fltMinRating")) el("fltMinRating").value = state.filters.min_rating;
        }
        showToast("Rentang rating disesuaikan agar minimum tidak melebihi maksimum.", "info");
      }

      if (
        state.filters.min_reviews !== "" &&
        state.filters.max_reviews !== "" &&
        parseInt(state.filters.min_reviews, 10) > parseInt(state.filters.max_reviews, 10)
      ) {
        if (sourceKey === "min_reviews") {
          state.filters.max_reviews = state.filters.min_reviews;
          if (el("fltMaxReviews")) el("fltMaxReviews").value = state.filters.max_reviews;
        } else {
          state.filters.min_reviews = state.filters.max_reviews;
          if (el("fltMinReviews")) el("fltMinReviews").value = state.filters.min_reviews;
        }
        showToast("Rentang ulasan disesuaikan agar minimum tidak melebihi maksimum.", "info");
      }

      syncSegmentButtons();
      clearTimeout(numTimer);
      if (immediate) {
        loadLeads();
      } else {
        numTimer = setTimeout(loadLeads, 260);
      }
    }

    [
      ["fltMinRating", "min_rating"],
      ["fltMaxRating", "max_rating"],
      ["fltMinReviews", "min_reviews"],
      ["fltMaxReviews", "max_reviews"],
    ].forEach(([id, key]) => {
      const node = el(id);
      if (!node) return;
      node.addEventListener("input", () => applyNumericFilters(key, false));
      node.addEventListener("change", () => applyNumericFilters(key, true));
    });
    if (el("fltMxValid")) {
      el("fltMxValid").addEventListener("change", () => {
        state.filters.mx_valid_only = el("fltMxValid").checked;
        syncSegmentButtons();
        loadLeads();
      });
    }
    if (el("fltHasNotes")) {
      el("fltHasNotes").addEventListener("change", () => {
        state.filters.has_notes = el("fltHasNotes").checked;
        syncSegmentButtons();
        loadLeads();
      });
    }

    el("resetFiltersBtn").addEventListener("click", () => resetLeadFilters(true));
    el("emptyResetBtn").addEventListener("click", () => resetLeadFilters(true));
    el("refreshLeadsBtn").addEventListener("click", () => {
      loadStats();
      loadLeads();
    });
    el("retryLeadsBtn").addEventListener("click", loadLeads);

    el("copyEmailsBtn").addEventListener("click", () => {
      const emails = Array.from(new Set(state.leads.map((x) => x.primary_email).filter(Boolean)));
      if (emails.length === 0) {
        showToast("Belum ada email pada daftar yang tampil.", "error");
        return;
      }
      copyText(emails.join("\n"), `${emails.length} email`);
    });

    el("exportXlsxBtn").addEventListener("click", () => {
      if (state.leads.length === 0) {
        showToast("Tidak ada data bisnis untuk diekspor.", "error");
        return;
      }
      const qs = buildFilterQuery().toString();
      triggerDownload(`/api/export/xlsx${qs ? "?" + qs : ""}`);
    });
    el("exportCsvBtn").addEventListener("click", () => {
      if (state.leads.length === 0) {
        showToast("Tidak ada data bisnis untuk diekspor.", "error");
        return;
      }
      const qs = buildFilterQuery().toString();
      triggerDownload(`/api/export/csv${qs ? "?" + qs : ""}`);
    });
    el("exportJsonBtn").addEventListener("click", () => {
      if (state.leads.length === 0) {
        showToast("Tidak ada data bisnis untuk diekspor.", "error");
        return;
      }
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
        if (target) openLeadDrawer(target, btn);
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
      if (!btn || btn.disabled) return;
      const id = btn.dataset.id;
      const action = btn.dataset.jobAction;

      if (action === "filter") {
        state.filters.job_id = id;
        el("fltJob").value = id;
        switchView("leads");
        loadLeads();
      } else if (action === "enrich") {
        if (state.isSubmittingScrape || isJobActiveStatus(state.activeJobStatus)) {
          showToast("Masih ada proses aktif. Hentikan atau tunggu selesai terlebih dahulu.", "error");
          return;
        }
        btn.disabled = true;
        try {
          const res = await api(`/api/jobs/${id}/enrich`, { method: "POST" });
          el("liveLogList").innerHTML = "";
          state.activeJobId = res.job.id;
          state.activeJobStatus = res.job.status;
          renderLiveJobStrip(res.job);
          showToast(`Enrichment ulang untuk Job #${id} dimulai.`, "ok");
          loadJobs();
        } catch (err) {
          showToast(err.message, "error");
          btn.disabled = false;
        }
      } else if (action === "stop") {
        btn.disabled = true;
        try {
          const res = await api(`/api/jobs/${id}/stop`, { method: "POST" });
          if (state.activeJobId === Number(id)) {
            state.activeJobStatus = res.job.status;
            updateLiveJobFields(res.job);
            syncScrapeLockState();
          }
          loadJobs();
        } catch (err) {
          showToast(err.message, "error");
          btn.disabled = false;
        }
      } else if (action === "delete") {
        btn.disabled = true;
        try {
          await api(`/api/jobs/${id}`, { method: "DELETE" });
          if (state.activeJobId === Number(id)) {
            dismissLiveJobStrip();
          }
          if (state.filters.job_id === String(id)) {
            state.filters.job_id = "";
            el("fltJob").value = "";
            loadLeads();
          }
          loadJobs();
          loadStats();
          showToast(`Job #${id} dihapus.`, "ok");
        } catch (err) {
          showToast(err.message, "error");
          btn.disabled = false;
        }
      }
    });

    el("refreshJobsBtn").addEventListener("click", loadJobs);

    // Delegated one-click copy for any button with data-copy across all views.
    document.addEventListener("click", (e) => {
      const copyBtn = e.target.closest("[data-copy]");
      if (!copyBtn) return;
      copyText(copyBtn.dataset.copy, copyBtn.dataset.copyLabel || "Teks");
    });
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

    el("drawerNoteInput").addEventListener("input", syncDrawerNoteState);

    el("drawerNoteForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.drawerTargetId) return;
      const saveBtn = el("saveDrawerNoteBtn");
      if (saveBtn.disabled) return;
      saveBtn.disabled = true;
      const newNote = el("drawerNoteInput").value.trim();
      const endpoint =
        state.drawerMode === "person"
          ? `/api/people/${state.drawerTargetId}`
          : `/api/leads/${state.drawerTargetId}`;
      try {
        await api(endpoint, {
          method: "PATCH",
          body: JSON.stringify({ notes: newNote }),
        });
        state.drawerOriginalNote = newNote;
        showToast("Catatan riset disimpan.", "ok");
        if (state.drawerMode === "person") {
          loadSavedPeople();
        } else {
          loadLeads();
        }
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        syncDrawerNoteState();
      }
    });

    el("drawerStarBtn").addEventListener("click", async () => {
      if (!state.drawerTargetId) return;
      const btn = el("drawerStarBtn");
      if (btn.disabled) return;
      btn.disabled = true;
      const current = btn.getAttribute("aria-pressed") === "true";
      const endpoint =
        state.drawerMode === "person"
          ? `/api/people/${state.drawerTargetId}`
          : `/api/leads/${state.drawerTargetId}`;
      try {
        const res = await api(endpoint, {
          method: "PATCH",
          body: JSON.stringify({ is_starred: !current }),
        });
        const starred = state.drawerMode === "person" ? res.person.is_starred : res.lead.is_starred;
        btn.setAttribute("aria-pressed", starred ? "true" : "false");
        btn.textContent = starred ? "Hapus dari Favorit" : "Tandai Favorit";
        if (res.stats) updateStatsUi(res.stats);
        if (state.drawerMode === "person") {
          loadSavedPeople();
        } else {
          loadLeads();
        }
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });

    el("drawerDeleteBtn").addEventListener("click", async () => {
      if (!state.drawerTargetId) return;
      const delBtn = el("drawerDeleteBtn");
      if (delBtn.disabled) return;
      delBtn.disabled = true;
      const mode = state.drawerMode;
      const endpoint =
        mode === "person"
          ? `/api/people/${state.drawerTargetId}`
          : `/api/leads/${state.drawerTargetId}`;
      try {
        const res = await api(endpoint, { method: "DELETE" });
        closeDetailDrawer();
        if (res.stats) updateStatsUi(res.stats);
        if (mode === "person") {
          loadSavedPeople();
          showToast("Profil dihapus.", "ok");
        } else {
          loadLeads();
          showToast("Data bisnis dihapus.", "ok");
        }
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        delBtn.disabled = false;
      }
    });

    const syncManualSubmit = () => {
      const btn = el("submitManualLeadBtn");
      if (btn) btn.disabled = el("mName").value.trim().length === 0;
    };
    el("mName").addEventListener("input", syncManualSubmit);
    syncManualSubmit();

    el("manualLeadForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const submitBtn = el("submitManualLeadBtn");
      if (submitBtn.disabled) return;
      const name = el("mName").value.trim();
      if (!name) {
        showToast("Nama Bisnis wajib diisi.", "error");
        el("mName").focus();
        return;
      }

      let websiteVal = el("mWebsite").value.trim();
      if (websiteVal && !/^https?:\/\//i.test(websiteVal)) {
        websiteVal = `https://${websiteVal}`;
      }

      const ratingRaw = el("mRating").value.trim();
      const reviewsRaw = el("mReviews").value.trim();
      let ratingVal = null;
      if (ratingRaw !== "") {
        ratingVal = parseFloat(ratingRaw);
        if (!Number.isFinite(ratingVal) || ratingVal < 0 || ratingVal > 5) {
          showToast("Rating harus berupa angka antara 0 sampai 5.", "error");
          el("mRating").focus();
          return;
        }
      }
      let reviewsVal = 0;
      if (reviewsRaw !== "") {
        reviewsVal = parseInt(reviewsRaw, 10);
        if (!Number.isFinite(reviewsVal) || reviewsVal < 0) {
          showToast("Jumlah ulasan harus berupa angka 0 atau lebih.", "error");
          el("mReviews").focus();
          return;
        }
      }

      submitBtn.disabled = true;
      try {
        const res = await api("/api/leads", {
          method: "POST",
          body: JSON.stringify({
            business_name: name,
            category: el("mCategory").value.trim(),
            city: el("mCity").value.trim(),
            address: el("mAddress").value.trim(),
            phone_raw: el("mPhone").value.trim(),
            website_url: websiteVal,
            rating: ratingVal,
            review_count: reviewsVal,
            notes: el("mNotes").value.trim(),
          }),
        });
        el("manualLeadForm").reset();
        syncManualSubmit();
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
      } finally {
        syncManualSubmit();
      }
    });

    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (el("cmdPaletteModal").hidden) {
          openCmdPalette(document.activeElement);
        } else {
          closeCmdPalette();
        }
        return;
      }

      if (
        e.key === "/" &&
        !["INPUT", "TEXTAREA", "SELECT"].includes((document.activeElement || {}).tagName) &&
        el("cmdPaletteModal").hidden &&
        manualModal.hidden &&
        detailDrawer.hidden
      ) {
        e.preventDefault();
        if (state.activeView === "explore") {
          el("deepQueryInput").focus();
        } else if (state.activeView === "people") {
          el("fltPeopleSearch").focus();
        } else {
          switchView("leads");
          el("fltSearch").focus();
        }
        return;
      }

      if (e.key === "Escape") {
        if (!el("cmdPaletteModal").hidden) closeCmdPalette();
        if (!manualModal.hidden) closeManualModal();
        if (!detailDrawer.hidden) closeDetailDrawer();
      }
    });
  }

  /* Universal Deep Search (Eksplorasi) */
  const CLIENT_FILE_EXTS = new Set([
    "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "csv", "tsv", "txt", "rtf", "odt", "ods", "odp",
    "epub", "mobi", "md", "rst", "json", "jsonl", "xml", "yaml", "yml", "toml", "ini", "sql", "db", "sqlite",
    "parquet", "feather", "sav", "dta", "pcap", "pcapng",
    "shp", "shx", "dbf", "prj", "geojson", "topojson", "kml", "kmz", "gpkg", "gml", "gpx",
    "tif", "tiff", "asc", "las", "laz", "nc", "hdf5", "h5",
    "zip", "rar", "7z", "tar", "gz", "iso", "apk", "jar", "exe", "dll", "sys", "elf", "so", "wasm",
    "py", "js", "ts", "tsx", "jsx", "html", "css", "c", "h", "cpp", "hpp", "cs", "go", "rs", "java", "php", "rb", "lua", "sh", "bat", "ps1",
    "png", "jpg", "jpeg", "webp", "svg", "mp3", "mp4",
  ]);
  const CLIENT_NAT_FILE_RE = /\b(shp|shapefiles?|geojson|kml|kmz|gpkg|geopackage|geotiff|pdf|docx|docs|doc|xlsx|xls|csv|pptx|ppt|parquet|datasets?)\b/i;

  function fullUrlLine(url, label = "Link") {
    if (!url) return "";
    return `
      <div class="contact-inline">
        <a class="text-link mono-text" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(url)}</a>
        <button type="button" class="copy-mini-btn" data-copy="${escapeHtml(url)}" data-copy-label="${escapeHtml(label)}">Salin Link</button>
      </div>
    `;
  }

  function collectAllDossierLinks(node, out = new Set()) {
    if (!node) return Array.from(out);
    if (typeof node === "string") {
      if (/^https?:\/\/\S+$/i.test(node.trim())) out.add(node.trim());
    } else if (Array.isArray(node)) {
      node.forEach((item) => collectAllDossierLinks(item, out));
    } else if (typeof node === "object") {
      Object.values(node).forEach((val) => collectAllDossierLinks(val, out));
    }
    return Array.from(out);
  }

  function clientClassifyQuery(raw) {
    const val = (raw || "").trim();
    if (!val) return "auto";
    const lower = val.toLowerCase();
    if (/^(person|orang|profil):/.test(lower)) return "person";
    if (/^(local|file|doc|docs|pdf|xlsx|xls|docx|pptx|csv|zip|apk|iso|shp|shapefile|gis|geojson|kml|kmz|gpkg|dataset|filetype|ext):/.test(lower)) return "file";
    if (/^(source|code|repo|github|pypi|pip|npm|crate):/.test(lower)) return "source";
    if (/^cve-\d{4}-\d{4,}$/i.test(val)) return "source";
    if (
      /^(?:https?:\/\/)?(?:www\.)?github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+/i.test(val) ||
      (/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(val) && !val.startsWith("."))
    ) {
      return "source";
    }
    if (/^[A-Za-z]:[\\/]/.test(val) || /^(\.\.?[\\/]|\\\\)/.test(val)) return "file";
    if (/\b(?:filetype|ext):[a-z0-9]{1,10}\b/i.test(val)) return "file";
    const extMatch = lower.match(/\.([a-z0-9]{1,8})$/);
    if (extMatch && CLIENT_FILE_EXTS.has(extMatch[1]) && !/^https?:\/\//.test(lower)) return "file";
    if (val.includes(" ") && CLIENT_NAT_FILE_RE.test(val) && !/^https?:\/\//.test(lower)) return "file";
    if (/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(val)) return "email";
    if (
      /^(25[0-5]|2[0-4]\d|1?\d?\d)(\.(25[0-5]|2[0-4]\d|1?\d?\d)){3}$/.test(val) ||
      (/^[0-9a-fA-F:]+$/.test(val) && val.includes(":"))
    ) {
      return "ip";
    }
    if (val.startsWith("@") && !val.includes(" ")) return "username";
    if (!val.includes(" ") && /^(?:https?:\/\/)?(?:www\.)?[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z]{2,16})+(?:[/?#].*)?$/i.test(val)) {
      return "domain";
    }
    const digits = val.replace(/[\s().+-]+/g, "");
    if (/^\d{8,15}$/.test(digits)) return "phone";
    if (!val.includes(" ") && /^[A-Za-z0-9._-]{3,39}$/.test(val)) return "username";
    return "topic";
  }

  function updateDetectBadge() {
    const badge = el("liveDetectBadge");
    if (!badge) return;
    if (state.deepMode !== "auto") {
      badge.textContent = DEEP_TYPE_LABELS[state.deepMode] || state.deepMode;
      return;
    }
    const val = el("deepQueryInput").value.trim();
    const detected = val ? clientClassifyQuery(val) : "auto";
    badge.textContent = detected === "auto" ? "Otomatis" : `Auto: ${DEEP_TYPE_LABELS[detected] || detected}`;
  }

  function setDossierSubtab(tabName) {
    state.deepActiveSubtab = tabName;
    document.querySelectorAll("[data-dossier-tab]").forEach((btn) => {
      const active = btn.dataset.dossierTab === tabName;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    });
    ["contacts", "technical", "sources", "raw"].forEach((name) => {
      const panel = el(`dossierPanel-${name}`);
      if (panel) panel.hidden = name !== tabName;
    });
  }

  function renderDeepContactsPanel(result) {
    const blocks = [];
    const c = result.contacts || {};

    const contactChips = [];
    const emails = Array.isArray(c.emails) ? c.emails : c.primary_email ? [c.primary_email] : [];
    emails.forEach((addr, idx) => {
      const mxNote =
        idx === 0 && c.email_mx_valid === true
          ? " (MX Valid)"
          : idx === 0 && c.email_mx_valid === false
            ? " (MX Gagal)"
            : "";
      contactChips.push(
        `<button type="button" class="copy-chip mono-text" data-copy="${escapeHtml(addr)}" data-copy-label="Email">${escapeHtml(addr)}${mxNote}</button>`
      );
    });
    const urlRows = [];
    if (c.whatsapp_url) urlRows.push(`<div><strong>WhatsApp:</strong> ${fullUrlLine(c.whatsapp_url, "Link WhatsApp")}</div>`);
    if (c.website_url) urlRows.push(`<div><strong>Website:</strong> ${fullUrlLine(c.website_url, "Link Website")}</div>`);
    [
      ["Instagram", c.instagram_url],
      ["Facebook", c.facebook_url],
      ["TikTok", c.tiktok_url],
      ["LinkedIn", c.linkedin_url],
    ].forEach(([label, url]) => {
      if (url) urlRows.push(`<div><strong>${label}:</strong> ${fullUrlLine(url, "Link " + label)}</div>`);
    });
    if (c.phone_normalized) {
      contactChips.push(
        `<button type="button" class="copy-chip mono-text" data-copy="${escapeHtml(c.phone_normalized)}" data-copy-label="Nomor Telepon">+${escapeHtml(c.phone_normalized)}</button>`
      );
    }

    blocks.push(`
      <div class="sub-block">
        <h3>Kontak &amp; Kanal Publik Terdeteksi</h3>
        ${contactChips.length ? `<div class="copy-chip-grid">${contactChips.join("")}</div>` : ""}
        ${urlRows.length ? `<div class="contact-stack">${urlRows.join("")}</div>` : ""}
        ${!contactChips.length && !urlRows.length ? '<span class="row-sub">Tidak ada email, WhatsApp, atau akun media sosial langsung pada target ini.</span>' : ""}
      </div>
    `);

    const mapsPlaces = (result.technical && result.technical.maps_places) || [];
    if (Array.isArray(mapsPlaces) && mapsPlaces.length > 0) {
      blocks.push(`
        <div class="sub-block">
          <h3>Bisnis &amp; Lokasi Google Maps (${mapsPlaces.length})</h3>
          <div class="web-result-list">
            ${mapsPlaces
              .map((pl) => {
                const ratingBadge =
                  pl.rating !== null && pl.rating !== undefined
                    ? `<span class="status-tag is-ok mono-text">${escapeHtml(pl.rating)} (${escapeHtml(pl.review_count || 0)} ulasan)</span>`
                    : `<span class="status-tag">${escapeHtml(pl.source || "Google Maps")}</span>`;
                let webHost = "";
                if (pl.website_url) {
                  try {
                    webHost = new URL(pl.website_url).hostname;
                  } catch {
                    webHost = "";
                  }
                }
                return `
                  <article class="web-result-item">
                    <div class="platform-item-top">
                      <strong>${escapeHtml(pl.business_name)}</strong>
                      ${ratingBadge}
                    </div>
                    ${pl.category ? `<span class="row-sub">${escapeHtml(pl.category)}</span>` : ""}
                    ${pl.address ? `<span class="row-sub">${escapeHtml(pl.address)}</span>` : ""}
                    ${pl.whatsapp_url ? `<div><strong>WhatsApp:</strong> ${fullUrlLine(pl.whatsapp_url, "WhatsApp " + pl.business_name)}</div>` : pl.phone_normalized ? `<span class="row-sub mono-text">Telp: +${escapeHtml(pl.phone_normalized)}</span>` : ""}
                    ${pl.website_url ? `<div><strong>Website:</strong> ${fullUrlLine(pl.website_url, "Website " + pl.business_name)}</div>` : ""}
                    ${pl.maps_url ? `<div><strong>Lokasi Maps:</strong> ${fullUrlLine(pl.maps_url, "Link Maps")}</div>` : ""}
                    ${webHost ? `<div class="form-row-actions"><button type="button" class="btn btn-secondary btn-sm" data-deep-pivot="${escapeHtml(webHost)}" data-deep-pivot-mode="domain">Bedah Domain ${escapeHtml(webHost)}</button></div>` : ""}
                  </article>
                `;
              })
              .join("")}
          </div>
        </div>
      `);
    }

    const platforms = result.platforms || [];
    if (platforms.length > 0) {
      const badgeMap = {
        found: { text: "Terverifikasi", cls: "is-ok" },
        not_found: { text: "Tidak Ada", cls: "" },
        restricted: { text: "Cek Manual", cls: "is-warn" },
        error: { text: "Timeout", cls: "is-danger" },
      };
      blocks.push(`
        <div class="sub-block">
          <h3>Akun &amp; Profil Terverifikasi (${platforms.length})</h3>
          <div class="platform-grid">
            ${platforms
              .map((item) => {
                const badge = badgeMap[item.status] || badgeMap.error;
                const confTag =
                  item.status === "found" && Number(item.confidence) > 0
                    ? `<span class="status-tag ${Number(item.confidence) >= 75 ? "is-ok" : "is-warn"} mono-text">${escapeHtml(item.confidence)}% ${escapeHtml(item.confidence_label || "")}</span>`
                    : `<span class="status-tag ${badge.cls}">${badge.text}</span>`;
                const reasonsHtml =
                  Array.isArray(item.match_reasons) && item.match_reasons.length > 0
                    ? `<span class="row-sub match-reason-line">${escapeHtml(item.match_reasons.slice(0, 2).join(" | "))}</span>`
                    : "";
                return `
                  <div class="platform-item ${item.status === "found" ? "is-found" : ""}">
                    <div class="platform-item-top">
                      <strong>${escapeHtml(item.label)}</strong>
                      ${confTag}
                    </div>
                    ${item.title ? `<span class="row-sub">${escapeHtml(item.title)}</span>` : ""}
                    ${item.bio ? `<span class="row-sub">${escapeHtml(item.bio.slice(0, 150))}</span>` : ""}
                    ${reasonsHtml}
                    ${fullUrlLine(item.url, "Link " + item.label)}
                  </div>
                `;
              })
              .join("")}
          </div>
        </div>
      `);
    } else if (result.detected_type === "person" || result.detected_type === "username") {
      blocks.push(`
        <div class="sub-block">
          <h3>Akun &amp; Profil Terverifikasi (0)</h3>
          <p class="card-copy">Tidak ada akun yang lolos verifikasi kecocokan identitas (akun kosong, 404, login wall, dan nama orang lain otomatis dibuang agar hasil tidak ngawur). Tambahkan kota, kampus, atau instansi setelah koma (contoh: <code>Nama Lengkap, Bandung</code>) atau gunakan tautan pencarian terarah di tab <strong>Sumber &amp; Tautan</strong>.</p>
        </div>
      `);
    }

    const people = result.people || [];
    if (people.length > 0) {
      blocks.push(`
        <div class="sub-block">
          <h3>Orang / Tim yang Ditemukan di Halaman Web</h3>
          <div class="team-list">
            ${people
              .map(
                (member, idx) => `
                  <div class="team-item">
                    <strong>${escapeHtml(member.name)}</strong>
                    <span class="row-sub">${escapeHtml(member.role || member.source || "Website")}</span>
                    ${member.email ? `<span class="row-sub mono-text">${escapeHtml(member.email)}</span>` : ""}
                    <div class="form-row-actions">
                      ${member.profile_url ? `<a class="text-link" href="${escapeHtml(member.profile_url)}" target="_blank" rel="noopener noreferrer">Profil</a>` : ""}
                      <button type="button" class="btn btn-secondary btn-sm" data-deep-save-person="${idx}">Simpan ke Profil</button>
                    </div>
                  </div>
                `
              )
              .join("")}
          </div>
        </div>
      `);
    }

    const local = result.local_matches || {};
    const localLeads = local.leads || [];
    const localPeople = local.people || [];
    if (localLeads.length > 0 || localPeople.length > 0) {
      const matchChips = [
        ...localLeads.map(
          (l) =>
            `<button type="button" class="copy-chip" data-open-local-lead="${l.id}">Bisnis: ${escapeHtml(l.business_name)}${l.city ? " (" + escapeHtml(l.city) + ")" : ""}</button>`
        ),
        ...localPeople.map(
          (p) =>
            `<button type="button" class="copy-chip" data-open-local-person="${p.id}">Profil: ${escapeHtml(p.full_name)}</button>`
        ),
      ];
      blocks.push(`
        <div class="sub-block">
          <h3>Kecocokan di Database SQLite Lokal</h3>
          <div class="copy-chip-grid">${matchChips.join("")}</div>
        </div>
      `);
    }

    el("dossierPanel-contacts").innerHTML = blocks.join("");
  }

  function renderDeepTechnicalPanel(result) {
    const tech = result.technical || {};
    const blocks = [];

    if (Array.isArray(tech.direct_files) && tech.direct_files.length > 0) {
      blocks.push(`
        <div class="sub-block">
          <h3>File &amp; Dataset Global Siap Unduh Langsung (${tech.direct_files.length})</h3>
          <div class="web-result-list">
            ${tech.direct_files
              .map(
                (df) => `
                  <article class="web-result-item">
                    <div class="platform-item-top">
                      <strong>${escapeHtml(df.name)}</strong>
                      <span class="status-tag is-ok mono-text">${escapeHtml(df.format || "FILE")} / ${escapeHtml(df.size_human || "-")}</span>
                    </div>
                    <span class="row-sub">${escapeHtml(df.source || "")}${df.dataset_title && df.dataset_title !== df.name ? " | " + escapeHtml(df.dataset_title) : ""}</span>
                    ${df.download_url ? `<div><span class="row-sub">Link Unduh Langsung:</span>${fullUrlLine(df.download_url, "Link File " + (df.format || ""))}</div>` : ""}
                    ${df.page_url && df.page_url !== df.download_url ? `<div><span class="row-sub">Halaman Sumber Dataset:</span>${fullUrlLine(df.page_url, "Halaman Dataset")}</div>` : ""}
                  </article>
                `
              )
              .join("")}
          </div>
        </div>
      `);
    }

    if (tech.gis_info && tech.gis_info.format) {
      const g = tech.gis_info;
      const bb = g.bbox;
      blocks.push(`
        <div class="sub-block">
          <h3>Metadata Geospasial (${escapeHtml(g.format)})</h3>
          <dl class="detail-dl">
            ${g.shape_type ? `<dt>Tipe Geometri</dt><dd class="mono-text">${escapeHtml(g.shape_type)}</dd>` : ""}
            ${g.feature_count !== undefined ? `<dt>Jumlah Fitur</dt><dd class="mono-text">${escapeHtml(g.feature_count)}</dd>` : ""}
            ${g.geometry_types ? `<dt>Jenis Geometri</dt><dd class="mono-text">${escapeHtml(g.geometry_types.join(", ") || "-")}</dd>` : ""}
            ${bb ? `<dt>Bounding Box</dt><dd class="mono-text">[${bb.xmin}, ${bb.ymin}, ${bb.xmax}, ${bb.ymax}]</dd>` : ""}
          </dl>
        </div>
      `);
    }

    if (tech.file_inspection) {
      const fi = tech.file_inspection;
      blocks.push(`
        <div class="sub-block">
          <h3>Bedah File Lokal (Hash, Magic Bytes &amp; Metadata)</h3>
          <dl class="detail-dl">
            <dt>Path Lengkap</dt><dd class="mono-text">${escapeHtml(fi.path || "-")}</dd>
            <dt>Format / Magic</dt><dd>${escapeHtml(fi.magic_format || "-")}</dd>
            <dt>Ukuran</dt><dd class="mono-text">${escapeHtml(fi.size_human || "-")} (${escapeHtml(fi.size_bytes ?? 0)} bytes)</dd>
            <dt>SHA-256</dt><dd class="mono-text">${escapeHtml(fi.sha256 || "-")} <button type="button" class="copy-mini-btn" data-copy="${escapeHtml((fi.sha256 || "").split(" ")[0])}" data-copy-label="SHA-256">Salin</button></dd>
            <dt>MD5</dt><dd class="mono-text">${escapeHtml(fi.md5 || "-")} <button type="button" class="copy-mini-btn" data-copy="${escapeHtml((fi.md5 || "").split(" ")[0])}" data-copy-label="MD5">Salin</button></dd>
            <dt>Diubah Terakhir</dt><dd class="mono-text">${escapeHtml(fi.modified_at || "-")}</dd>
          </dl>
        </div>
      `);
      if (Array.isArray(fi.imports) && fi.imports.length > 0) {
        blocks.push(`
          <div class="sub-block">
            <h3>Import / Dependensi Kode Terdeteksi (${fi.imports.length})</h3>
            <div class="copy-chip-grid">
              ${fi.imports.map((imp) => `<span class="copy-chip mono-text">${escapeHtml(imp)}</span>`).join("")}
            </div>
          </div>
        `);
      }
      if (fi.text_preview) {
        blocks.push(`
          <div class="sub-block">
            <h3>Cuplikan Isi File (${fi.line_count} baris total)</h3>
            <pre class="raw-pre mono-text">${escapeHtml(fi.text_preview)}</pre>
          </div>
        `);
      }
      if (Array.isArray(fi.strings_preview) && fi.strings_preview.length > 0) {
        blocks.push(`
          <div class="sub-block">
            <h3>Cuplikan String ASCII Biner (${fi.strings_preview.length})</h3>
            <pre class="raw-pre mono-text">${escapeHtml(fi.strings_preview.join("\n"))}</pre>
          </div>
        `);
      }
    }

    if (tech.pe_info && tech.pe_info.format) {
      const pe = tech.pe_info;
      const secRows = (pe.sections || [])
        .map(
          (s) => `
            <tr>
              <td class="mono-text">${escapeHtml(s.name)}</td>
              <td class="mono-text">${escapeHtml(s.virtual_address)}</td>
              <td class="mono-text">${escapeHtml(s.virtual_size)}</td>
              <td class="mono-text">${escapeHtml(s.raw_size)}</td>
              <td class="mono-text">${escapeHtml(s.perms)}</td>
            </tr>
          `
        )
        .join("");
      blocks.push(`
        <div class="sub-block">
          <h3>Header Binary PE (${escapeHtml(pe.format)} / ${escapeHtml(pe.machine)})</h3>
          <dl class="detail-dl">
            <dt>Tipe Modul</dt><dd>${pe.is_dll ? "Dynamic Link Library (DLL)" : "Executable (EXE)"}</dd>
            <dt>Timestamp Build</dt><dd class="mono-text">${escapeHtml(pe.timestamp_utc || "-")}</dd>
            <dt>Jumlah Section</dt><dd class="mono-text">${escapeHtml(pe.section_count)}</dd>
          </dl>
          ${
            secRows
              ? `<div class="table-scroll"><table class="dns-table"><thead><tr><th>Section</th><th>VA</th><th>VirtSize</th><th>RawSize</th><th>Perms</th></tr></thead><tbody>${secRows}</tbody></table></div>`
              : ""
          }
        </div>
      `);
    }

    if (Array.isArray(tech.zip_entries) && tech.zip_entries.length > 0) {
      blocks.push(`
        <div class="sub-block">
          <h3>Isi Arsip ZIP / DOCX / XLSX (${tech.zip_entries.length} entri pertama)</h3>
          <div class="table-scroll">
            <table class="dns-table">
              <thead><tr><th>Nama File di Arsip</th><th>Ukuran Asli</th><th>Terkompresi</th></tr></thead>
              <tbody>
                ${tech.zip_entries
                  .map(
                    (z) => `<tr><td class="mono-text">${escapeHtml(z.name)}</td><td class="mono-text">${escapeHtml(z.size)} B</td><td class="mono-text">${escapeHtml(z.compressed)} B</td></tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
      `);
    }

    if (tech.local_directory && Array.isArray(tech.local_directory.files)) {
      const ld = tech.local_directory;
      blocks.push(`
        <div class="sub-block">
          <h3>Isi Folder Lokal (${ld.file_count_scanned} file dipindai, ${escapeHtml(ld.total_size_human)})</h3>
          <div class="copy-chip-grid">
            ${(ld.extensions || [])
              .map((e) => `<span class="copy-chip mono-text">${escapeHtml(e.ext)}: ${escapeHtml(e.count)}</span>`)
              .join("")}
          </div>
          <div class="web-result-list">
            ${ld.files
              .map(
                (f) => `
                  <article class="web-result-item">
                    <div class="platform-item-top">
                      <strong class="mono-text">${escapeHtml(f.rel_path)}</strong>
                      <span class="status-tag mono-text">${escapeHtml(f.size_human)}</span>
                    </div>
                    <div class="form-row-actions">
                      <button type="button" class="btn btn-secondary btn-sm" data-deep-pivot="${escapeHtml(f.path)}" data-deep-pivot-mode="file">Bedah File</button>
                    </div>
                  </article>
                `
              )
              .join("")}
          </div>
        </div>
      `);
    }

    if (Array.isArray(tech.local_files) && tech.local_files.length > 0) {
      blocks.push(`
        <div class="sub-block">
          <h3>Kecocokan File di Workspace Lokal (${tech.local_files.length})</h3>
          <div class="web-result-list">
            ${tech.local_files
              .map(
                (f) => `
                  <article class="web-result-item">
                    <div class="platform-item-top">
                      <strong class="mono-text">${escapeHtml(f.rel_path)}</strong>
                      <span class="status-tag">${escapeHtml(f.match_type)} / ${escapeHtml(f.size_human)}</span>
                    </div>
                    ${f.snippet ? `<code class="row-sub mono-text">${escapeHtml(f.snippet)}</code>` : ""}
                    <div class="form-row-actions">
                      <button type="button" class="btn btn-secondary btn-sm" data-deep-pivot="${escapeHtml(f.path)}" data-deep-pivot-mode="file">Bedah File</button>
                    </div>
                  </article>
                `
              )
              .join("")}
          </div>
        </div>
      `);
    }

    if (Array.isArray(tech.packages) && tech.packages.length > 0) {
      blocks.push(`
        <div class="sub-block">
          <h3>Paket Registri Publik (PyPI / npm)</h3>
          <div class="web-result-list">
            ${tech.packages
              .map(
                (pkg) => `
                  <article class="web-result-item">
                    <div class="platform-item-top">
                      <strong>${escapeHtml(pkg.name)} <span class="mono-text">v${escapeHtml(pkg.version)}</span></strong>
                      <span class="status-tag is-ok">${escapeHtml(pkg.registry)}</span>
                    </div>
                    ${pkg.summary ? `<p class="card-copy">${escapeHtml(pkg.summary)}</p>` : ""}
                    ${pkg.url ? fullUrlLine(pkg.url, "Halaman Paket") : ""}
                    ${pkg.download_url ? `<div><span class="row-sub">Link Unduh Arsip:</span>${fullUrlLine(pkg.download_url, "Arsip Paket")}</div>` : ""}
                  </article>
                `
              )
              .join("")}
          </div>
        </div>
      `);
    }

    if (Array.isArray(tech.repositories) && tech.repositories.length > 0) {
      blocks.push(`
        <div class="sub-block">
          <h3>Repositori Open-Source GitHub (${tech.repositories.length})</h3>
          <div class="web-result-list">
            ${tech.repositories
              .map(
                (r) => `
                  <article class="web-result-item">
                    <div class="platform-item-top">
                      <strong>${escapeHtml(r.full_name)}</strong>
                      <span class="status-tag mono-text">${escapeHtml(r.language)} / ${escapeHtml(r.stars)} stars</span>
                    </div>
                    ${r.description ? `<p class="card-copy">${escapeHtml(r.description)}</p>` : ""}
                    ${r.url ? fullUrlLine(r.url, "Repo GitHub") : ""}
                    ${r.zip_url ? `<div><span class="row-sub">Link Unduh ZIP:</span>${fullUrlLine(r.zip_url, "ZIP Repo")}</div>` : ""}
                    <div class="form-row-actions">
                      <button type="button" class="btn btn-secondary btn-sm" data-deep-pivot="${escapeHtml(r.full_name)}" data-deep-pivot-mode="source">Bedah Repo &amp; Tree</button>
                    </div>
                  </article>
                `
              )
              .join("")}
          </div>
        </div>
      `);
    }

    if (Array.isArray(tech.repo_tree) && tech.repo_tree.length > 0) {
      blocks.push(`
        <div class="sub-block">
          <h3>Struktur File Root Repositori (${tech.repo_tree.length} entri)</h3>
          <div class="table-scroll">
            <table class="dns-table">
              <thead><tr><th>Nama</th><th>Tipe</th><th>Ukuran</th><th>Tautan</th></tr></thead>
              <tbody>
                ${tech.repo_tree
                  .map(
                    (e) => `
                      <tr>
                        <td class="mono-text">${escapeHtml(e.name)}</td>
                        <td>${escapeHtml(e.type)}</td>
                        <td class="mono-text">${escapeHtml(e.size_human)}</td>
                        <td>
                          ${e.url ? `<a class="text-link" href="${escapeHtml(e.url)}" target="_blank" rel="noopener noreferrer">Lihat</a>` : "-"}
                          ${e.download_url ? ` / <a class="text-link" href="${escapeHtml(e.download_url)}" target="_blank" rel="noopener noreferrer">Raw</a>` : ""}
                        </td>
                      </tr>
                    `
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
      `);
    }

    if (tech.release && tech.release.tag) {
      const rel = tech.release;
      blocks.push(`
        <div class="sub-block">
          <h3>Rilis Terbaru (${escapeHtml(rel.tag)})</h3>
          <div class="copy-chip-grid">
            ${rel.url ? `<a class="copy-chip" href="${escapeHtml(rel.url)}" target="_blank" rel="noopener noreferrer">Catatan Rilis ${escapeHtml(rel.tag)}</a>` : ""}
            ${(rel.assets || [])
              .map(
                (a) =>
                  `<a class="copy-chip mono-text" href="${escapeHtml(a.download_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(a.name)} (${escapeHtml(a.size_human)})</a>`
              )
              .join("")}
          </div>
        </div>
      `);
    }

    if (tech.cve && tech.cve.id) {
      blocks.push(`
        <div class="sub-block">
          <h3>Detail Kerentanan (${escapeHtml(tech.cve.id)})</h3>
          ${
            (tech.cve.affected || []).length
              ? `<div class="copy-chip-grid">${tech.cve.affected.map((a) => `<span class="copy-chip mono-text">${escapeHtml(a)}</span>`).join("")}</div>`
              : ""
          }
          ${tech.cve.details ? `<pre class="raw-pre mono-text">${escapeHtml(tech.cve.details)}</pre>` : ""}
        </div>
      `);
    }

    if (Array.isArray(tech.archive_files) && tech.archive_files.length > 0) {
      blocks.push(`
        <div class="sub-block">
          <h3>Arsip &amp; Dokumen di Internet Archive (${tech.archive_files.length})</h3>
          <div class="web-result-list">
            ${tech.archive_files
              .map(
                (arc) => `
                  <article class="web-result-item">
                    <div class="platform-item-top">
                      <strong>${escapeHtml(arc.title)}</strong>
                      <span class="status-tag">${escapeHtml(arc.mediatype || "archive")}${arc.year ? " / " + escapeHtml(arc.year) : ""}</span>
                    </div>
                    ${arc.creator ? `<span class="row-sub">${escapeHtml(arc.creator)}</span>` : ""}
                    ${fullUrlLine(arc.url, "Halaman Archive.org")}
                    ${arc.download_index_url ? fullUrlLine(arc.download_index_url, "Direktori Unduh File") : ""}
                  </article>
                `
              )
              .join("")}
          </div>
        </div>
      `);
    }

    if (tech.wikidata && tech.wikidata.id) {
      const wd = tech.wikidata;
      blocks.push(`
        <div class="sub-block">
          <h3>Entitas Terverifikasi Wikidata (${escapeHtml(wd.id)})</h3>
          <div class="web-result-item">
            <strong>${escapeHtml(wd.label || "")}</strong>
            ${wd.description ? `<p class="card-copy">${escapeHtml(wd.description)}</p>` : ""}
            ${wd.url ? fullUrlLine(wd.url, "Wikidata " + wd.id) : ""}
            ${(wd.socials || []).map((s) => `<div><strong>${escapeHtml(s.label)}:</strong> ${fullUrlLine(s.url, s.label)}</div>`).join("")}
          </div>
        </div>
      `);
    }

    if (Array.isArray(tech.academic_profiles) && tech.academic_profiles.length > 0) {
      blocks.push(`
        <div class="sub-block">
          <h3>Profil Akademik &amp; Publikasi Global (OpenAlex / ORCID)</h3>
          <div class="web-result-list">
            ${tech.academic_profiles
              .map(
                (a) => `
                  <article class="web-result-item">
                    <div class="platform-item-top">
                      <strong>${escapeHtml(a.name)}</strong>
                      <span class="status-tag mono-text">${escapeHtml(a.works_count)} karya / ${escapeHtml(a.cited_by_count)} sitasi</span>
                    </div>
                    ${a.institution ? `<span class="row-sub">${escapeHtml(a.institution)}</span>` : ""}
                    ${a.url ? fullUrlLine(a.url, "OpenAlex") : ""}
                    ${a.orcid ? fullUrlLine(a.orcid, "ORCID") : ""}
                  </article>
                `
              )
              .join("")}
          </div>
        </div>
      `);
    }

    if (tech.wikipedia && tech.wikipedia.extract) {
      const w = tech.wikipedia;
      const altLinks = Array.isArray(w.alternate_urls) && w.alternate_urls.length > 0
        ? w.alternate_urls.map((au) => `<div><strong>Wikipedia (${escapeHtml(au.lang)}):</strong> ${fullUrlLine(au.url, "Wikipedia " + au.lang)}</div>`).join("")
        : (w.url ? fullUrlLine(w.url, "Wikipedia") : "");
      blocks.push(`
        <div class="sub-block">
          <h3>Ringkasan Ensiklopedia (${escapeHtml(w.lang || "Global")})</h3>
          <div class="web-result-item">
            <strong>${escapeHtml(w.title || "")}</strong>
            ${w.description ? `<span class="row-sub">${escapeHtml(w.description)}</span>` : ""}
            <p class="card-copy">${escapeHtml(w.extract)}</p>
            ${altLinks}
          </div>
        </div>
      `);
    }

    if (Array.isArray(tech.tech_stack) && tech.tech_stack.length > 0) {
      blocks.push(`
        <div class="sub-block">
          <h3>Teknologi &amp; Stack Terdeteksi</h3>
          <div class="copy-chip-grid">
            ${tech.tech_stack
              .map(
                (t) =>
                  `<span class="copy-chip"><strong>${escapeHtml(t.name)}</strong><span class="row-sub">${escapeHtml(t.category || "")}</span></span>`
              )
              .join("")}
          </div>
        </div>
      `);
    }

    if (tech.dns && typeof tech.dns === "object") {
      const rows = Object.entries(tech.dns)
        .filter(([, vals]) => Array.isArray(vals) && vals.length > 0)
        .map(
          ([rtype, vals]) => `
            <tr>
              <th scope="row" class="mono-text">${escapeHtml(rtype)}</th>
              <td class="mono-text">${vals.map((v) => escapeHtml(v)).join("<br>")}</td>
            </tr>
          `
        );
      if (rows.length > 0) {
        blocks.push(`
          <div class="sub-block">
            <h3>Catatan DNS Publik</h3>
            <div class="table-scroll">
              <table class="dns-table">
                <thead><tr><th>Tipe</th><th>Nilai Record</th></tr></thead>
                <tbody>${rows.join("")}</tbody>
              </table>
            </div>
          </div>
        `);
      }
    }

    if (tech.tls && tech.tls.available) {
      const tls = tech.tls;
      blocks.push(`
        <div class="sub-block">
          <h3>Sertifikat TLS / SSL</h3>
          <dl class="detail-dl">
            <dt>Common Name</dt><dd class="mono-text">${escapeHtml(tls.common_name || "-")}</dd>
            <dt>Penerbit</dt><dd>${escapeHtml(tls.issuer || "-")}</dd>
            <dt>Berlaku Mulai</dt><dd class="mono-text">${escapeHtml(tls.not_before || "-")}</dd>
            <dt>Kedaluwarsa</dt><dd class="mono-text">${escapeHtml(tls.not_after || "-")}</dd>
            <dt>SAN Domains</dt><dd class="mono-text">${escapeHtml((tls.san_domains || []).join(", ") || "-")}</dd>
          </dl>
        </div>
      `);
    }

    if (tech.http && tech.http.status_code) {
      const h = tech.http;
      const sec = h.security_headers || {};
      blocks.push(`
        <div class="sub-block">
          <h3>Header HTTP &amp; Keamanan</h3>
          <dl class="detail-dl">
            <dt>Status &amp; URL Akhir</dt><dd class="mono-text">${escapeHtml(h.status_code)} / ${escapeHtml(h.final_url || "")}</dd>
            <dt>Server</dt><dd class="mono-text">${escapeHtml(h.server || "-")}</dd>
            <dt>HSTS / CSP</dt><dd>${sec.hsts ? "HSTS Aktif" : "Tanpa HSTS"} / ${sec.csp ? "CSP Aktif" : "Tanpa CSP"}</dd>
            <dt>X-Frame-Options</dt><dd class="mono-text">${escapeHtml(sec.x_frame_options || "-")}</dd>
          </dl>
        </div>
      `);
    }

    if (tech.rdap && Object.keys(tech.rdap).length > 0) {
      const r = tech.rdap;
      blocks.push(`
        <div class="sub-block">
          <h3>Registrasi Domain (RDAP)</h3>
          <dl class="detail-dl">
            <dt>Handle</dt><dd class="mono-text">${escapeHtml(r.handle || "-")}</dd>
            <dt>Registrar</dt><dd>${escapeHtml(r.registrar || "-")}</dd>
            <dt>Terdaftar</dt><dd class="mono-text">${escapeHtml(r.registered_at || "-")}</dd>
            <dt>Kedaluwarsa</dt><dd class="mono-text">${escapeHtml(r.expires_at || "-")}</dd>
            <dt>Status</dt><dd class="mono-text">${escapeHtml((r.status || []).join(", ") || "-")}</dd>
          </dl>
        </div>
      `);
    }

    if (tech.ip_info) {
      const ip = tech.ip_info;
      blocks.push(`
        <div class="sub-block">
          <h3>Detail Jaringan &amp; ASN</h3>
          <dl class="detail-dl">
            <dt>Versi &amp; Scope</dt><dd>IPv${escapeHtml(ip.version)} (${ip.is_global ? "Publik / Global" : "Privat / Lokal"})</dd>
            <dt>Reverse DNS (PTR)</dt><dd class="mono-text">${escapeHtml(ip.ptr || "-")}</dd>
            <dt>CIDR / Blok</dt><dd class="mono-text">${escapeHtml(ip.cidr || "-")}</dd>
            <dt>Nama Jaringan</dt><dd>${escapeHtml(ip.network_name || "-")}</dd>
            <dt>ASN &amp; ISP</dt><dd class="mono-text">${ip.asn ? "AS" + escapeHtml(ip.asn) + " / " : ""}${escapeHtml(ip.isp || "-")}</dd>
            <dt>Negara</dt><dd>${escapeHtml(ip.country || "-")}</dd>
          </dl>
        </div>
      `);
    }

    if (tech.phone) {
      const p = tech.phone;
      blocks.push(`
        <div class="sub-block">
          <h3>Struktur Nomor Telepon Global &amp; Operator</h3>
          <dl class="detail-dl">
            <dt>Input Asli</dt><dd class="mono-text">${escapeHtml(p.raw || "-")}</dd>
            <dt>Negara</dt><dd>${escapeHtml(p.country || "-")}</dd>
            <dt>Kanonik E.164</dt><dd class="mono-text">${escapeHtml(p.normalized || "-")}</dd>
            <dt>Internasional</dt><dd class="mono-text">${escapeHtml(p.international || "-")}</dd>
            <dt>Jenis Jalur</dt><dd>${escapeHtml(p.line_type || "-")}</dd>
            <dt>Operator / Wilayah</dt><dd>${escapeHtml(p.operator_or_region || "-")}</dd>
          </dl>
        </div>
      `);
    }

    if (Array.isArray(tech.subdomains) && tech.subdomains.length > 0) {
      blocks.push(`
        <div class="sub-block">
          <h3>Subdomain dari Certificate Transparency (${tech.subdomains.length})</h3>
          <div class="copy-chip-grid">
            ${tech.subdomains
              .map(
                (sub) =>
                  `<button type="button" class="copy-chip mono-text" data-deep-pivot="${escapeHtml(sub)}" data-deep-pivot-mode="domain">${escapeHtml(sub)}</button>`
              )
              .join("")}
          </div>
        </div>
      `);
    }

    if (tech.robots_txt) {
      blocks.push(`
        <div class="sub-block">
          <h3>Cuplikan robots.txt</h3>
          <pre class="raw-pre mono-text">${escapeHtml(tech.robots_txt)}</pre>
        </div>
      `);
    }

    el("dossierPanel-technical").innerHTML =
      blocks.length > 0
        ? blocks.join("")
        : '<p class="card-copy">Tidak ada metadata teknis tambahan untuk target ini.</p>';
  }

  function renderDeepSourcesPanel(result) {
    const blocks = [];
    const webResults = result.web_results || [];
    if (webResults.length > 0) {
      blocks.push(`
        <div class="sub-block">
          <h3>Hasil Web, Berita &amp; Dokumen Terbuka (${webResults.length})</h3>
          <div class="web-result-list">
            ${webResults
              .map((item) => {
                let host = "";
                try {
                  host = new URL(item.url).hostname;
                } catch {
                  host = "";
                }
                return `
                  <article class="web-result-item">
                    <strong>${escapeHtml(item.title || item.url)}</strong>
                    ${item.snippet ? `<p class="card-copy">${escapeHtml(item.snippet)}</p>` : ""}
                    ${fullUrlLine(item.url, "Link Sumber")}
                    ${item.pdf_url && item.pdf_url !== item.url ? `<div><span class="row-sub">Link Dokumen / PDF:</span>${fullUrlLine(item.pdf_url, "Link PDF")}</div>` : ""}
                    ${host && !host.includes("news.google.com") ? `<div class="form-row-actions"><button type="button" class="btn btn-secondary btn-sm" data-deep-pivot="${escapeHtml(host)}" data-deep-pivot-mode="domain">Gali Domain ${escapeHtml(host)}</button></div>` : ""}
                  </article>
                `;
              })
              .join("")}
          </div>
        </div>
      `);
    }

    const links = result.search_links || [];
    if (links.length > 0) {
      blocks.push(`
        <div class="sub-block">
          <h3>Tautan Lengkap Mesin Pencari &amp; Portal Global (${links.length})</h3>
          <div class="web-result-list">
            ${links
              .map(
                (l) => `
                  <div class="web-result-item">
                    <strong>${escapeHtml(l.label)}</strong>
                    ${fullUrlLine(l.url, l.label)}
                  </div>
                `
              )
              .join("")}
          </div>
        </div>
      `);
    }

    el("dossierPanel-sources").innerHTML =
      blocks.length > 0
        ? blocks.join("")
        : '<p class="card-copy">Belum ada tautan sumber web tambahan.</p>';
  }

  function renderDeepDossier(result, invId = null) {
    state.deepCurrentResult = result;
    state.deepCurrentInvId = invId;

    const dtype = result.detected_type || "topic";
    el("deepTypeTag").textContent = DEEP_TYPE_LABELS[dtype] || dtype;
    el("deepQueryEcho").textContent = result.query || "";
    el("deepHeadline").textContent = result.headline || result.query || "Hasil Investigasi";
    el("deepSummary").textContent = result.summary || "";

    const escalateBtn = el("deepEscalateMapsBtn");
    escalateBtn.hidden = !(result.maps_escalation_hint || dtype === "topic");
    escalateBtn.disabled = state.isSubmittingScrape || isJobActiveStatus(state.activeJobStatus);
    el("deepExportXlsxBtn").hidden = !invId;
    el("deepExportXlsxBtn").disabled = !invId;
    el("deepExportJsonBtn").hidden = !invId;
    el("deepExportJsonBtn").disabled = !invId;

    const allLinks = collectAllDossierLinks(result);
    const copyLinksBtn = el("deepCopyAllLinksBtn");
    if (copyLinksBtn) {
      copyLinksBtn.disabled = allLinks.length === 0;
      copyLinksBtn.textContent = allLinks.length > 0 ? `Salin Semua Link (${allLinks.length})` : "Salin Semua Link";
    }
    const copyJsonBtn = el("copyRawJsonBtn");
    if (copyJsonBtn) copyJsonBtn.disabled = !result;

    const facts = result.key_facts || [];
    el("deepFactsGrid").innerHTML = facts
      .map(
        (f) => `
          <div class="fact-cell">
            <span class="fact-label">${escapeHtml(f.label)}</span>
            <span class="fact-value mono-text">${escapeHtml(f.value)}</span>
          </div>
        `
      )
      .join("");

    renderDeepContactsPanel(result);
    renderDeepTechnicalPanel(result);
    renderDeepSourcesPanel(result);
    el("deepRawJson").textContent = JSON.stringify(result, null, 2);

    el("deepDossierCard").hidden = false;
    const defaultTab = ["file", "source", "ip"].includes(dtype) ? "technical" : "contacts";
    setDossierSubtab(defaultTab);
  }

  function appendDeepStep(stage, message) {
    const li = document.createElement("li");
    li.innerHTML = `<span class="mono-text">[${escapeHtml(stage)}]</span> ${escapeHtml(message)}`;
    el("deepStepList").appendChild(li);
  }

  function syncDeepSubmitState() {
    const input = el("deepQueryInput");
    const btn = el("runDeepSearchBtn");
    if (!input || !btn) return;
    if (state.deepEventSource) return;
    btn.disabled = input.value.trim().length === 0;
  }

  function finishDeepSearchUi() {
    el("deepProgressCard").hidden = true;
    const btn = el("runDeepSearchBtn");
    btn.textContent = "Cari";
    syncDeepSubmitState();
  }

  function cancelDeepSearch(silent = false) {
    if (!state.deepEventSource) return;
    state.deepEventSource._cancelled = true;
    state.deepEventSource.close();
    state.deepEventSource = null;
    finishDeepSearchUi();
    if (!silent) showToast("Pencarian dibatalkan.", "info");
  }

  function runDeepSearch(query, mode = "auto") {
    const clean = (query || "").trim();
    if (!clean) {
      showToast("Ketik nama, domain, email, username, IP, nomor HP, atau file terlebih dahulu.", "error");
      el("deepQueryInput").focus();
      return;
    }

    if (state.deepEventSource) {
      cancelDeepSearch(true);
    }

    el("deepStepList").innerHTML = "";
    el("deepProgressBadge").textContent = "Memproses";
    el("deepProgressTitle").textContent = `Mencari "${clean}"...`;
    el("deepProgressCard").hidden = false;

    const btn = el("runDeepSearchBtn");
    btn.disabled = true;
    btn.textContent = "Mencari...";

    const url = `/api/deep/stream?q=${encodeURIComponent(clean)}&mode=${encodeURIComponent(mode)}`;
    const es = new EventSource(url);
    es._cancelled = false;
    state.deepEventSource = es;
    let completed = false;

    es.onmessage = (event) => {
      if (es._cancelled) return;
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === "progress") {
          appendDeepStep(msg.stage || "proses", msg.message || "");
        } else if (msg.type === "complete" && msg.result) {
          completed = true;
          es.close();
          if (state.deepEventSource === es) state.deepEventSource = null;
          finishDeepSearchUi();
          renderDeepDossier(msg.result, msg.investigation ? msg.investigation.id : null);
          loadInvestigations();
          showToast("Investigasi mendalam selesai dan tersimpan.", "ok");
        } else if (msg.type === "error") {
          completed = true;
          es.close();
          if (state.deepEventSource === es) state.deepEventSource = null;
          finishDeepSearchUi();
          showToast(`Investigasi gagal: ${msg.message || "Kesalahan jaringan"}`, "error");
        }
      } catch {
        // Ignore malformed SSE lines.
      }
    };

    es.onerror = async () => {
      es.close();
      if (state.deepEventSource === es) state.deepEventSource = null;
      if (completed || es._cancelled) return;
      try {
        const res = await api("/api/deep/search", {
          method: "POST",
          body: JSON.stringify({ query: clean, mode }),
        });
        finishDeepSearchUi();
        renderDeepDossier(res.result, res.investigation ? res.investigation.id : null);
        loadInvestigations();
        showToast("Investigasi mendalam selesai.", "ok");
      } catch (err) {
        finishDeepSearchUi();
        showToast(`Investigasi gagal: ${err.message}`, "error");
      }
    };
  }

  async function loadInvestigations() {
    try {
      const data = await api("/api/investigations?limit=24");
      state.investigations = data.items || [];
      renderInvestigations();
    } catch (err) {
      showToast(`Gagal memuat riwayat eksplorasi: ${err.message}`, "error");
    }
  }

  function renderInvestigations() {
    syncDatabaseActionButtons();
    const grid = el("invHistoryGrid");
    const empty = el("invEmptyState");
    const countLabel = el("invCountLabel");
    if (!grid || !empty || !countLabel) return;

    if (state.investigations.length === 0) {
      countLabel.textContent = "Belum ada riwayat eksplorasi tersimpan";
      empty.hidden = false;
      grid.hidden = true;
      return;
    }

    countLabel.textContent = `${state.investigations.length} dossier eksplorasi tersimpan di SQLite lokal`;
    empty.hidden = true;
    grid.hidden = false;
    grid.innerHTML = state.investigations
      .map(
        (inv) => `
          <article class="inv-card">
            <div class="inv-card-top">
              <span class="status-tag">${escapeHtml(DEEP_TYPE_LABELS[inv.detected_type] || inv.detected_type)}</span>
              <span class="row-sub mono-text">#${inv.id}</span>
            </div>
            <strong>${escapeHtml(inv.headline || inv.query)}</strong>
            <span class="row-sub mono-text">${escapeHtml(inv.query)}</span>
            ${inv.summary ? `<p class="card-copy">${escapeHtml(inv.summary.slice(0, 140))}</p>` : ""}
            <div class="inv-card-actions">
              <button type="button" class="btn btn-secondary btn-sm" data-inv-action="open" data-id="${inv.id}">Buka Dossier</button>
              <button type="button" class="btn btn-secondary btn-sm" data-inv-action="xlsx" data-id="${inv.id}">Excel</button>
              <button type="button" class="btn btn-danger btn-sm" data-inv-action="delete" data-id="${inv.id}">Hapus</button>
            </div>
          </article>
        `
      )
      .join("");
  }

  function initDeepSearch() {
    const form = el("deepSearchForm");
    if (!form) return;

    const queryInput = el("deepQueryInput");
    queryInput.addEventListener("input", () => {
      updateDetectBadge();
      syncDeepSubmitState();
    });
    syncDeepSubmitState();

    document.querySelectorAll("[data-deep-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.deepMode = btn.dataset.deepMode || "auto";
        document.querySelectorAll("[data-deep-mode]").forEach((b) => {
          const active = b === btn;
          b.classList.toggle("is-active", active);
          b.setAttribute("aria-pressed", String(active));
        });
        updateDetectBadge();
      });
    });

    form.addEventListener("submit", (e) => {
      e.preventDefault();
      if (state.deepEventSource) {
        showToast("Pencarian sedang berjalan. Klik Batal jika ingin menghentikannya.", "info");
        return;
      }
      const val = queryInput.value.trim();
      if (!val) {
        syncDeepSubmitState();
        showToast("Isi kolom pencarian terlebih dahulu.", "error");
        queryInput.focus();
        return;
      }
      runDeepSearch(val, state.deepMode);
    });

    const cancelDeepBtn = el("cancelDeepSearchBtn");
    if (cancelDeepBtn) {
      cancelDeepBtn.addEventListener("click", () => cancelDeepSearch(false));
    }

    document.querySelectorAll("[data-dossier-tab]").forEach((btn) => {
      btn.addEventListener("click", () => setDossierSubtab(btn.dataset.dossierTab));
    });

    el("deepCopyAllLinksBtn").addEventListener("click", () => {
      if (!state.deepCurrentResult) return;
      const allUrls = collectAllDossierLinks(state.deepCurrentResult);
      if (allUrls.length === 0) {
        showToast("Tidak ada tautan URL pada dossier ini.", "error");
        return;
      }
      copyText(allUrls.join("\n"), `${allUrls.length} tautan lengkap`);
    });

    el("deepExportXlsxBtn").addEventListener("click", () => {
      if (state.deepCurrentInvId) {
        triggerDownload(`/api/investigations/${state.deepCurrentInvId}/export/xlsx`);
      }
    });

    el("deepExportJsonBtn").addEventListener("click", () => {
      if (state.deepCurrentInvId) {
        triggerDownload(`/api/investigations/${state.deepCurrentInvId}/export/json`);
      }
    });

    el("copyRawJsonBtn").addEventListener("click", () => {
      if (state.deepCurrentResult) {
        copyText(JSON.stringify(state.deepCurrentResult, null, 2), "JSON hasil investigasi");
      }
    });

    el("deepEscalateMapsBtn").addEventListener("click", () => {
      const hint =
        (state.deepCurrentResult && (state.deepCurrentResult.maps_escalation_hint || state.deepCurrentResult.query)) ||
        "";
      switchView("leads");
      if (state.isSubmittingScrape || isJobActiveStatus(state.activeJobStatus)) {
        showToast("Scraping sedang berjalan. Tunggu selesai atau hentikan dulu sebelum memulai kata kunci baru.", "info");
        return;
      }
      if (hint) el("inputKeyword").value = hint;
      syncScrapeLockState();
      el("inputCities").focus();
      showToast("Kata kunci disiapkan di Scraper Maps. Isi kota tujuan lalu mulai.", "ok");
    });

    el("refreshInvBtn").addEventListener("click", loadInvestigations);

    el("deepDossierCard").addEventListener("click", async (e) => {
      const pivotBtn = e.target.closest("button[data-deep-pivot]");
      if (pivotBtn) {
        const target = (pivotBtn.dataset.deepPivot || "").trim();
        const mode = pivotBtn.dataset.deepPivotMode || "auto";
        if (!target) return;
        el("deepQueryInput").value = target;
        updateDetectBadge();
        syncDeepSubmitState();
        runDeepSearch(target, mode);
        return;
      }

      const savePersonBtn = e.target.closest("button[data-deep-save-person]");
      if (savePersonBtn && !savePersonBtn.disabled && state.deepCurrentResult) {
        const member = (state.deepCurrentResult.people || [])[Number(savePersonBtn.dataset.deepSavePerson)];
        if (!member) return;
        savePersonBtn.disabled = true;
        try {
          await api("/api/people", {
            method: "POST",
            body: JSON.stringify({
              full_name: member.name,
              role: member.role || "",
              company: state.deepCurrentResult.headline || "",
              primary_email: member.email || "",
              website_url: (state.deepCurrentResult.contacts || {}).website_url || "",
              profiles: member.profile_url ? [{ label: "Profil", url: member.profile_url }] : [],
            }),
          });
          showToast(`Profil "${member.name}" disimpan ke tab Profil.`, "ok");
          loadSavedPeople();
        } catch (err) {
          showToast(err.message, "error");
        } finally {
          savePersonBtn.disabled = false;
        }
        return;
      }

      const localLeadBtn = e.target.closest("button[data-open-local-lead]");
      if (localLeadBtn && state.deepCurrentResult) {
        const id = Number(localLeadBtn.dataset.openLocalLead);
        const match = ((state.deepCurrentResult.local_matches || {}).leads || []).find((l) => l.id === id);
        if (match) openLeadDrawer(match, localLeadBtn);
        return;
      }

      const localPersonBtn = e.target.closest("button[data-open-local-person]");
      if (localPersonBtn && state.deepCurrentResult) {
        const id = Number(localPersonBtn.dataset.openLocalPerson);
        const match = ((state.deepCurrentResult.local_matches || {}).people || []).find((p) => p.id === id);
        if (match) openPersonDrawer(match, localPersonBtn);
      }
    });

    el("invHistoryGrid").addEventListener("click", async (e) => {
      const btn = e.target.closest("button[data-inv-action]");
      if (!btn) return;
      const id = Number(btn.dataset.id);
      const action = btn.dataset.invAction;
      if (action === "open") {
        try {
          const data = await api(`/api/investigations/${id}`);
          if (data.result) {
            el("deepQueryInput").value = data.query || "";
            updateDetectBadge();
            syncDeepSubmitState();
            renderDeepDossier(data.result, data.id);
            el("deepDossierCard").scrollIntoView({ behavior: "smooth", block: "start" });
          }
        } catch (err) {
          showToast(err.message, "error");
        }
      } else if (action === "xlsx") {
        triggerDownload(`/api/investigations/${id}/export/xlsx`);
      } else if (action === "delete") {
        if (btn.disabled) return;
        btn.disabled = true;
        try {
          await api(`/api/investigations/${id}`, { method: "DELETE" });
          if (state.deepCurrentInvId === id) {
            state.deepCurrentInvId = null;
            el("deepExportXlsxBtn").hidden = true;
            el("deepExportJsonBtn").hidden = true;
          }
          loadInvestigations();
          showToast(`Riwayat eksplorasi #${id} dihapus.`, "ok");
        } catch (err) {
          showToast(err.message, "error");
          btn.disabled = false;
        }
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
      const submitBtn = el("settingsForm").querySelector('button[type="submit"]');
      if (submitBtn && submitBtn.disabled) return;
      const feedback = el("settingsFeedback");
      feedback.classList.remove("is-error");

      const delayMin = Math.max(0.2, Math.min(30, parseFloat(el("setDelayMin").value) || 1.2));
      const delayMax = Math.max(delayMin, Math.min(60, parseFloat(el("setDelayMax").value) || 3.0));
      const concurrency = Math.max(1, Math.min(20, parseInt(el("setConcurrency").value, 10) || 6));
      el("setDelayMin").value = String(delayMin);
      el("setDelayMax").value = String(delayMax);
      el("setConcurrency").value = String(concurrency);

      feedback.textContent = "Menyimpan...";
      if (submitBtn) submitBtn.disabled = true;
      const proxies = el("setProxies")
        .value.split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean);

      try {
        await api("/api/settings", {
          method: "PUT",
          body: JSON.stringify({
            proxies,
            delay_min_sec: delayMin,
            delay_max_sec: delayMax,
            enrich_concurrency: concurrency,
            rotate_user_agent: el("setRotateUa").checked,
            default_headless: el("setDefaultHeadless").checked,
          }),
        });
        feedback.textContent = "Pengaturan disimpan.";
        showToast("Pengaturan scraper diperbarui.", "ok");
      } catch (err) {
        feedback.classList.add("is-error");
        feedback.textContent = err.message;
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    });

    const backupBtn = el("downloadBackupBtn");
    if (backupBtn) {
      backupBtn.addEventListener("click", () => {
        if (!state.hasAnyDbData) {
          showToast("Database masih kosong, belum ada data untuk di-backup.", "error");
          return;
        }
        triggerDownload("/api/backup/db");
      });
    }

    el("requestResetBtn").addEventListener("click", () => {
      if (!state.hasAnyDbData) {
        showToast("Database sudah kosong.", "info");
        return;
      }
      el("confirmResetBox").hidden = false;
    });

    el("cancelResetBtn").addEventListener("click", () => {
      el("confirmResetBox").hidden = true;
    });

    el("confirmResetBtn").addEventListener("click", async () => {
      const btn = el("confirmResetBtn");
      if (btn.disabled) return;
      btn.disabled = true;
      try {
        cancelDeepSearch(true);
        const res = await api("/api/data/reset", { method: "DELETE" });
        el("confirmResetBox").hidden = true;
        el("deepDossierCard").hidden = true;
        el("deepProgressCard").hidden = true;
        state.deepCurrentResult = null;
        state.deepCurrentInvId = null;
        resetLeadFilters(false);
        dismissLiveJobStrip();
        updateStatsUi(res.stats, [], []);
        loadInvestigations();
        loadJobs();
        loadLeads();
        loadSavedPeople();
        showToast("Seluruh data eksplorasi, bisnis, profil, dan riwayat job dikosongkan.", "ok");
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });
  }

  function scheduleJobsRefresh(immediate = false) {
    clearTimeout(state.sseJobsTimer);
    if (immediate) {
      loadJobs();
    } else {
      state.sseJobsTimer = setTimeout(loadJobs, 350);
    }
  }

  function scheduleLeadsRefresh(immediate = false) {
    clearTimeout(state.sseLeadsTimer);
    if (immediate) {
      loadLeads();
    } else {
      state.sseLeadsTimer = setTimeout(loadLeads, 450);
    }
  }

  function initEventStream() {
    if (state.eventSource) state.eventSource.close();
    const es = new EventSource("/api/events");
    state.eventSource = es;

    es.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.stats) updateStatsUi(msg.stats, msg.cities, msg.categories);
        if (
          msg.type === "log" &&
          msg.entry &&
          msg.job_id === state.activeJobId &&
          isJobActiveStatus(state.activeJobStatus)
        ) {
          appendLogEntry(msg.entry);
        }
        if (msg.type === "job_update" && msg.job) {
          const prevStatus = state.activeJobId === msg.job.id ? state.activeJobStatus : null;
          const isTerminal = !isJobActiveStatus(msg.job.status);

          if (msg.job.id === state.activeJobId || isJobActiveStatus(msg.job.status)) {
            renderLiveJobStrip(msg.job);
          }

          if (isTerminal && isJobActiveStatus(prevStatus)) {
            if (msg.job.status === "completed") {
              showToast(`Scraping #${msg.job.id} selesai (${msg.job.total_saved} data unik).`, "ok");
            } else if (msg.job.status === "failed") {
              showToast(`Scraping #${msg.job.id} gagal: ${msg.job.error_message || "lihat detail"}`, "error");
            }
          }

          scheduleJobsRefresh(isTerminal);
          if (["completed", "stopped", "running", "failed"].includes(msg.job.status)) {
            scheduleLeadsRefresh(isTerminal);
          }
          if (isTerminal) {
            loadStats();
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
    initCommandPalette();
    initDeepSearch();
    initScrapeForm();
    initFiltersAndActions();
    initPeopleExplorer();
    initOverlays();
    initSettingsAndBackup();

    loadInvestigations();
    loadStats();
    loadHealthInfo();
    loadSettings();
    loadJobs();
    loadLeads();
    loadSavedPeople();
    initEventStream();

    window.addEventListener("beforeunload", () => {
      if (state.eventSource) state.eventSource.close();
      if (state.deepEventSource) state.deepEventSource.close();
    });
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
