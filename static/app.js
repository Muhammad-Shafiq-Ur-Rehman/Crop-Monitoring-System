/* AgroScout Interactive Frontend (Zero-Build Vanilla JS) */
(() => {
  const $ = (id) => document.getElementById(id);

  let state = null;
  let selectedIdx = null;
  let lastSeenIdx = 0;
  let trendChart = null;

  // Browser camera state
  let mediaStream = null;
  let facingMode = "environment";
  let autoCamTimer = null;

  // ------------------------------------------------------------------ Toasts & Browser Push
  function toast(msg, type = "ok") {
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    $("toastStack").appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  function playAlertTone(urgent = false) {
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = urgent ? "triangle" : "sine";
      osc.frequency.value = urgent ? 880 : 620;
      gain.gain.value = 0.08;
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + (urgent ? 0.22 : 0.12));
    } catch (_) {}
  }

  function fireBrowserNotification(title, body, urgent = false) {
    playAlertTone(urgent);
    if ("Notification" in window && Notification.permission === "granted") {
      try {
        new Notification(title, { body });
      } catch (_) {}
    }
  }

  $("btnBrowserAlerts").addEventListener("click", async () => {
    if (!("Notification" in window)) {
      toast("This browser does not support desktop notifications.", "warn");
      return;
    }
    const perm = await Notification.requestPermission();
    if (perm === "granted") {
      toast("Instant browser notifications enabled!");
      fireBrowserNotification("AgroScout", "Browser notifications are now active.");
    } else {
      toast("Notification permission was denied.", "warn");
    }
  });

  // ------------------------------------------------------------------ Theme
  const savedTheme = localStorage.getItem("agroscout_theme") || "light";
  document.documentElement.setAttribute("data-theme", savedTheme);
  $("btnTheme").textContent = savedTheme === "dark" ? "☀️" : "🌙";
  $("btnTheme").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme");
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("agroscout_theme", next);
    $("btnTheme").textContent = next === "dark" ? "☀️" : "🌙";
  });

  // ------------------------------------------------------------------ Persist Settings Locally
  const PERSIST_IDS = [
    "autoNotifyMode", "chNtfyEnabled", "ntfyTopic", "ntfyServer",
    "chTelegramEnabled", "tgToken", "tgChatId",
    "chEmailEnabled", "smtpHost", "smtpPort", "smtpUser", "smtpPass", "smtpTo",
    "chWebhookEnabled", "webhookUrl",
    "chWhatsappEnabled", "waToken", "waPhoneId", "waTo",
    "geminiKey", "geminiModel", "chkUseGemini", "chkAutoNotifyReport",
    "chkAutoAIUpload", "reportScope",
  ];

  function loadLocalSettings() {
    try {
      const saved = JSON.parse(localStorage.getItem("agroscout_settings") || "{}");
      for (const id of PERSIST_IDS) {
        const el = $(id);
        if (!el || !(id in saved)) continue;
        if (el.type === "checkbox") el.checked = Boolean(saved[id]);
        else el.value = saved[id];
      }
    } catch (_) {}
  }

  function saveLocalSettings() {
    const out = {};
    for (const id of PERSIST_IDS) {
      const el = $(id);
      if (!el) continue;
      out[id] = el.type === "checkbox" ? el.checked : el.value;
    }
    localStorage.setItem("agroscout_settings", JSON.stringify(out));
  }

  PERSIST_IDS.forEach((id) => {
    const el = $(id);
    if (!el) return;
    el.addEventListener("change", saveLocalSettings);
    if (el.type !== "checkbox" && el.tagName !== "SELECT") {
      el.addEventListener("input", saveLocalSettings);
    }
  });

  // Prevent checkbox click from closing its <details>, and auto-open when enabled
  document.querySelectorAll(".ch-check").forEach((chk) => {
    chk.addEventListener("click", (e) => e.stopPropagation());
    chk.addEventListener("change", () => {
      const det = chk.closest("details");
      if (det && chk.checked) det.open = true;
    });
  });
  loadLocalSettings();

  $("reportScope").addEventListener("change", () => {
    if (state) renderActiveReport();
  });

  function getChannelsConfig() {
    return {
      ntfy: {
        enabled: $("chNtfyEnabled").checked,
        topic: $("ntfyTopic").value.trim(),
        server: $("ntfyServer").value.trim() || "https://ntfy.sh",
      },
      telegram: {
        enabled: $("chTelegramEnabled").checked,
        bot_token: $("tgToken").value.trim(),
        chat_id: $("tgChatId").value.trim(),
      },
      email: {
        enabled: $("chEmailEnabled").checked,
        smtp_host: $("smtpHost").value.trim(),
        smtp_port: $("smtpPort").value.trim(),
        smtp_user: $("smtpUser").value.trim(),
        smtp_pass: $("smtpPass").value.trim(),
        to_addr: $("smtpTo").value.trim(),
      },
      webhook: {
        enabled: $("chWebhookEnabled").checked,
        url: $("webhookUrl").value.trim(),
      },
      whatsapp: {
        enabled: $("chWhatsappEnabled").checked,
        token: $("waToken").value.trim(),
        phone_id: $("waPhoneId").value.trim(),
        to: $("waTo").value.trim(),
      },
    };
  }

  function renderNotifyResults(results) {
    const entries = Object.entries(results || {});
    if (!entries.length) return;
    const html = entries
      .map(([name, r]) => {
        const badge = r.ok ? "badge-green" : "badge-red";
        return `<span class="badge ${badge}">${name}: ${r.ok ? `Sent (${r.ms} ms)` : r.detail}</span>`;
      })
      .join(" ");
    $("notifyFeedback").innerHTML = html;
  }

  // ------------------------------------------------------------------ Tabs
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(btn.dataset.tab).classList.add("active");
    });
  });

  const origin = window.location.origin;
  $("esp32Url").textContent = `${origin}/upload`;
  $("esp32PingUrl").textContent = `${origin}/ping`;
  $("btnCopyEspUrl").addEventListener("click", () => {
    navigator.clipboard?.writeText(`${origin}/upload`);
    toast("ESP32-CAM upload URL copied!");
  });

  // ------------------------------------------------------------------ Select a History Point
  function selectPoint(idx, scrollToInspector = false) {
    if (!state || !state.rows?.length) return;
    const exists = state.rows.some((r) => r.idx === idx);
    if (!exists) return;
    selectedIdx = idx;
    renderInspector(state.rows);
    renderTable(state.rows);
    renderActiveReport();
    updateSelectedKpi(state.rows);
    if (scrollToInspector) {
      $("inspectorSection").scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }

  // ------------------------------------------------------------------ Upload Photos
  const dropzone = $("dropzone");
  const fileInput = $("fileInput");

  $("btnBrowse").addEventListener("click", (e) => {
    e.stopPropagation();
    fileInput.click();
  });
  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    if (e.dataTransfer.files?.length) uploadFiles(e.dataTransfer.files, "upload");
  });
  fileInput.addEventListener("change", () => {
    if (fileInput.files?.length) uploadFiles(fileInput.files, "upload");
    fileInput.value = "";
  });

  async function uploadFiles(fileList, source = "upload") {
    const fd = new FormData();
    for (const f of fileList) fd.append("files", f);
    fd.append("bypass_blur", $("chkBypassBlur").checked ? "true" : "false");
    fd.append("source", source);
    fd.append("auto_notify_mode", $("autoNotifyMode").value);
    fd.append("channels", JSON.stringify(getChannelsConfig()));

    $("uploadStatus").textContent = `Analysing ${fileList.length} image(s)…`;
    try {
      const r = await fetch("/api/upload", { method: "POST", body: fd });
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || "Upload failed");

      const okCount = data.ingested.length;
      const skipCount = data.skipped.length;
      $("uploadStatus").textContent = `Analysed ${okCount}${skipCount ? ` · skipped ${skipCount}` : ""}`;

      if (okCount > 0) {
        const latest = data.ingested[data.ingested.length - 1];
        // Immediately focus the newly uploaded image so old plant reports never linger
        selectedIdx = latest.idx;
        const urgent = String(latest.soil_status).startsWith("DRY") || latest.plant_status === "POOR";
        toast(`New scan #${latest.idx}: Health ${latest.health ?? "-"} · ${latest.soil_status}`, urgent ? "warn" : "ok");
        fireBrowserNotification(
          `AgroScout Scan #${latest.idx}`,
          `Health: ${latest.health ?? "-"}/100 | Soil: ${latest.soil_status}`,
          urgent
        );
        await refreshState(true);

        if ($("chkAutoAIUpload").checked) {
          await runAIAnalysis(latest.idx, "point");
        }
      } else if (skipCount > 0) {
        toast(`Skipped: ${data.skipped[0].reason}`, "warn");
      }

      if (data.notify_results && Object.keys(data.notify_results).length) {
        renderNotifyResults(data.notify_results);
      }
    } catch (err) {
      $("uploadStatus").textContent = "";
      toast(err.message, "error");
    }
  }

  // ------------------------------------------------------------------ Browser / Phone Camera
  async function startBrowserCam() {
    stopBrowserCam();
    if (!navigator.mediaDevices?.getUserMedia) {
      toast("Browser camera requires HTTPS (or localhost).", "error");
      return;
    }
    try {
      mediaStream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode, width: { ideal: 1280 }, height: { ideal: 720 } },
        audio: false,
      });
      $("browserVideo").srcObject = mediaStream;
      $("browserCamPlaceholder").hidden = true;
      $("btnFlipCam").disabled = false;
      $("btnSnapCam").disabled = false;
      $("btnAutoCam").disabled = false;
      $("btnStopBrowserCam").disabled = false;
      toast("Browser camera started.");
    } catch (e) {
      toast(`Camera error: ${e.message}`, "error");
    }
  }

  function stopBrowserCam() {
    if (autoCamTimer) {
      clearInterval(autoCamTimer);
      autoCamTimer = null;
      $("btnAutoCam").textContent = "⏱ Auto-Scan (3s)";
    }
    if (mediaStream) {
      mediaStream.getTracks().forEach((t) => t.stop());
      mediaStream = null;
    }
    $("browserVideo").srcObject = null;
    $("browserCamPlaceholder").hidden = false;
    $("btnFlipCam").disabled = true;
    $("btnSnapCam").disabled = true;
    $("btnAutoCam").disabled = true;
    $("btnStopBrowserCam").disabled = true;
  }

  function captureBrowserFrame() {
    const vid = $("browserVideo");
    if (!vid.videoWidth) return;
    const canvas = $("browserCanvas");
    canvas.width = vid.videoWidth;
    canvas.height = vid.videoHeight;
    canvas.getContext("2d").drawImage(vid, 0, 0);
    canvas.toBlob(
      (blob) => {
        if (!blob) return;
        const file = new File([blob], `cam_${Date.now()}.jpg`, { type: "image/jpeg" });
        uploadFiles([file], "browser_cam");
      },
      "image/jpeg",
      0.88
    );
  }

  $("btnStartBrowserCam").addEventListener("click", startBrowserCam);
  $("btnStopBrowserCam").addEventListener("click", stopBrowserCam);
  $("btnFlipCam").addEventListener("click", () => {
    facingMode = facingMode === "environment" ? "user" : "environment";
    startBrowserCam();
  });
  $("btnSnapCam").addEventListener("click", captureBrowserFrame);
  $("btnAutoCam").addEventListener("click", () => {
    if (autoCamTimer) {
      clearInterval(autoCamTimer);
      autoCamTimer = null;
      $("btnAutoCam").textContent = "⏱ Auto-Scan (3s)";
    } else {
      captureBrowserFrame();
      autoCamTimer = setInterval(captureBrowserFrame, 3000);
      $("btnAutoCam").textContent = "⏸ Stop Auto-Scan";
    }
  });

  // ------------------------------------------------------------------ Local Capture Subprocess
  $("btnLocalStart").addEventListener("click", async () => {
    const r = await fetch("/api/camera/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source: $("localCamSrc").value.trim() || "0",
        interval: parseFloat($("localCamInterval").value) || 1.5,
      }),
    });
    const d = await r.json();
    if (!r.ok) toast(d.error || "Could not start local camera", "error");
    else toast("Local camera capture started.");
    refreshState();
  });

  $("btnLocalStop").addEventListener("click", async () => {
    await fetch("/api/camera/stop", { method: "POST" });
    toast("Local camera stopped.");
    refreshState();
  });

  // ------------------------------------------------------------------ Session, Calibration & Sliders
  $("btnNewScan").addEventListener("click", async () => {
    await fetch("/api/session/new", { method: "POST" });
    selectedIdx = null;
    lastSeenIdx = 0;
    toast("Started a fresh scan session.");
    refreshState();
  });

  async function calibrate(kind) {
    const r = await fetch("/api/calibrate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind, idx: selectedIdx }),
    });
    const d = await r.json();
    if (!r.ok) toast(d.error, "error");
    else toast(`Calibrated ${kind.toUpperCase()} soil & re-analyzed ${d.reanalyzed} frame(s).`);
    refreshState(true);
  }
  $("btnCalDry").addEventListener("click", () => calibrate("dry"));
  $("btnCalWet").addEventListener("click", () => calibrate("wet"));

  async function saveSliders() {
    $("valExg").textContent = parseFloat($("rngExg").value).toFixed(2);
    $("valDry").textContent = `${Math.round(parseFloat($("rngDry").value) * 100)}%`;
    $("valBlur").textContent = Math.round(parseFloat($("rngBlur").value));
    await fetch("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        exg_thr: parseFloat($("rngExg").value),
        dry_thr: parseFloat($("rngDry").value),
        blur_min: parseFloat($("rngBlur").value),
      }),
    });
  }
  ["rngExg", "rngDry", "rngBlur"].forEach((id) => $(id).addEventListener("change", saveSliders));

  $("btnReanalyze").addEventListener("click", async () => {
    const r = await fetch("/api/reanalyze", { method: "POST" });
    const d = await r.json();
    toast(`Re-analyzed ${d.reanalyzed} frame(s) with updated thresholds.`);
    refreshState(true);
  });

  // ------------------------------------------------------------------ AI Report & Notifications
  $("btnLoadModels").addEventListener("click", async () => {
    const r = await fetch("/api/ai/models", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ api_key: $("geminiKey").value.trim() }),
    });
    const d = await r.json();
    if (!r.ok) {
      toast(d.error || "Could not load models", "error");
      return;
    }
    const sel = $("geminiModel");
    const cur = sel.value;
    sel.innerHTML = d.models.map((m) => `<option value="${m}">${m}</option>`).join("");
    if (d.models.includes(cur)) sel.value = cur;
    toast(`Loaded ${d.models.length} Gemini models.`);
  });

  async function runAIAnalysis(overrideIdx = null, overrideScope = null) {
    const btn = $("btnRunAI");
    const scope = overrideScope || $("reportScope").value || "point";
    const targetIdx = overrideIdx ?? selectedIdx;
    btn.disabled = true;
    btn.textContent = scope === "point" && targetIdx ? `⏳ Analysing #${targetIdx}…` : "⏳ Analysing…";
    try {
      const r = await fetch("/api/ai/report", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          scope,
          idx: targetIdx,
          use_gemini: $("chkUseGemini").checked,
          api_key: $("geminiKey").value.trim(),
          model: $("geminiModel").value,
          auto_notify: $("chkAutoNotifyReport").checked,
          channels: getChannelsConfig(),
        }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.error || "Report failed");
      if (d.warning) toast(d.warning, "warn");
      else toast(`AI report ready for ${scope === "point" ? `Point #${d.report.point_idx}` : "session"} (${d.report.elapsed_s}s).`);
      if (d.notify_results && Object.keys(d.notify_results).length) {
        renderNotifyResults(d.notify_results);
      }
      await refreshState();
    } catch (e) {
      toast(e.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "✨ Run AI Analysis";
    }
  }

  $("btnRunAI").addEventListener("click", () => runAIAnalysis());

  $("btnTestNotify").addEventListener("click", async () => {
    const r = await fetch("/api/notify/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ channels: getChannelsConfig() }),
    });
    const d = await r.json();
    if (!r.ok) toast(d.error, "error");
    else {
      renderNotifyResults(d.results);
      toast("Test notification dispatched.");
    }
  });

  $("btnSendLatestNotify").addEventListener("click", async () => {
    const r = await fetch("/api/notify/send", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        channels: getChannelsConfig(),
        scope: $("reportScope").value || "point",
        idx: selectedIdx,
      }),
    });
    const d = await r.json();
    if (!r.ok) toast(d.error, "error");
    else {
      renderNotifyResults(d.results);
      toast("Notification sent to enabled channels!");
    }
  });

  // ------------------------------------------------------------------ Lightbox
  function openLightbox(src) {
    $("lightboxImg").src = src;
    $("lightbox").hidden = false;
  }
  $("imgHeatmap").addEventListener("click", () => openLightbox($("imgHeatmap").src));
  $("imgRaw").addEventListener("click", () => openLightbox($("imgRaw").src));
  $("lightboxClose").addEventListener("click", () => ($("lightbox").hidden = true));
  $("lightbox").addEventListener("click", (e) => {
    if (e.target.id === "lightbox") $("lightbox").hidden = true;
  });

  // ------------------------------------------------------------------ Render Functions
  function statusBadgeClass(status) {
    if (!status) return "badge";
    const s = String(status).toUpperCase();
    if (s.startsWith("DRY") || s === "POOR" || s === "ACTION NEEDED") return "badge badge-red";
    if (s === "MODERATE" || s === "STRESSED" || s === "WATCH") return "badge badge-amber";
    return "badge badge-green";
  }

  function updateSelectedKpi(rows) {
    if (!rows.length) {
      $("kpiLatestSoil").textContent = "—";
      $("kpiLatestMs").textContent = "Analysis: —";
      return;
    }
    const row = rows.find((r) => r.idx === selectedIdx) || rows[rows.length - 1];
    $("kpiLatestSoil").textContent = row.soil_status || "—";
    $("kpiLatestMs").textContent = `Point #${row.idx} · ${row.ms} ms`;
  }

  function renderInspector(rows, bustCache = false) {
    const hasRows = rows.length > 0;
    $("btnCalDry").disabled = !hasRows;
    $("btnCalWet").disabled = !hasRows;

    if (!hasRows) {
      $("selectedPointLabel").textContent = "No frame selected";
      $("rawPointMetrics").textContent = "—";
      $("imgHeatmap").hidden = true;
      $("imgRaw").hidden = true;
      $("mapFrame").querySelector(".empty-state").hidden = false;
      $("rawFrame").querySelector(".empty-state").hidden = false;
      return;
    }

    let row = rows.find((r) => r.idx === selectedIdx);
    if (!row) {
      row = rows[rows.length - 1];
      selectedIdx = row.idx;
    }

    const q = bustCache ? `?t=${Date.now()}` : `?t=${row.ms}_${row.idx}`;
    const fname = row.filename ? ` · ${row.filename}` : "";
    $("selectedPointLabel").textContent = `Point #${row.idx}${fname} (${row.t})`;
    $("rawPointMetrics").textContent = `Health ${row.health ?? "-"} · Moisture ${row.moisture ?? "-"}%`;

    $("imgHeatmap").src = `/api/image/maps/${row.idx}${q}`;
    $("imgHeatmap").hidden = false;
    $("mapFrame").querySelector(".empty-state").hidden = true;

    $("imgRaw").src = `/api/image/frames/${row.idx}${q}`;
    $("imgRaw").hidden = false;
    $("rawFrame").querySelector(".empty-state").hidden = true;
  }

  function renderTable(rows) {
    const tbody = $("pointsTbody");
    const pointReports = state?.point_reports || {};
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="8" class="empty-td">No scanned photos yet.</td></tr>`;
      return;
    }
    tbody.innerHTML = [...rows]
      .reverse()
      .map((r) => {
        const sel = r.idx === selectedIdx ? "selected" : "";
        const hasRep = Boolean(pointReports[String(r.idx)]);
        const label = r.filename ? `${r.filename}` : (r.source || "cam");
        return `
          <tr class="${sel}" data-idx="${r.idx}" title="Click to view Point #${r.idx} heatmap & AI report">
            <td><strong>#${r.idx}</strong></td>
            <td>${r.t}</td>
            <td><span class="badge">${label.length > 22 ? label.slice(0, 20) + "…" : label}</span></td>
            <td>${r.health !== null ? `${r.health}/100` : "—"}</td>
            <td>${r.moisture !== null ? `${r.moisture}%` : "—"}</td>
            <td><span class="${statusBadgeClass(r.soil_status)}">${r.soil_status}</span></td>
            <td>${hasRep ? '<span class="badge badge-green">🤖 Ready</span>' : '<span class="hint">—</span>'}</td>
            <td><button class="del-btn" data-del="${r.idx}" title="Delete point">✕</button></td>
          </tr>
        `;
      })
      .join("");

    tbody.querySelectorAll("tr[data-idx]").forEach((tr) => {
      tr.addEventListener("click", (e) => {
        if (e.target.dataset.del) return;
        selectPoint(Number(tr.dataset.idx), false);
      });
    });

    tbody.querySelectorAll("button[data-del]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const idx = Number(btn.dataset.del);
        await fetch(`/api/point/${idx}`, { method: "DELETE" });
        if (selectedIdx === idx) selectedIdx = null;
        toast(`Deleted point #${idx}.`);
        refreshState();
      });
    });
  }

  function renderChart(rows, cfg) {
    if (typeof Chart === "undefined") return;
    const labels = rows.map((r) => `#${r.idx}`);
    const health = rows.map((r) => r.health);
    const moisture = rows.map((r) => r.moisture);
    const dryLine = rows.map(() => Math.round((cfg.dry_thr || 0.35) * 100));

    if (!trendChart) {
      trendChart = new Chart($("trendChart"), {
        type: "line",
        data: {
          labels,
          datasets: [
            { label: "Crop Health", data: health, borderColor: "#059669", backgroundColor: "rgba(5,150,105,0.12)", tension: 0.3, fill: true },
            { label: "Soil Moisture %", data: moisture, borderColor: "#2563eb", backgroundColor: "rgba(37,99,235,0.08)", tension: 0.3, fill: false },
            { label: "Dry Threshold", data: dryLine, borderColor: "#dc2626", borderDash: [6, 4], pointRadius: 0, borderWidth: 1.5 },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          scales: { y: { min: 0, max: 100 } },
          plugins: { legend: { position: "top" } },
        },
      });
    } else {
      trendChart.data.labels = labels;
      trendChart.data.datasets[0].data = health;
      trendChart.data.datasets[1].data = moisture;
      trendChart.data.datasets[2].data = dryLine;
      trendChart.update("none");
    }
  }

  function renderActiveReport() {
    const scope = $("reportScope").value || "point";
    const rows = state?.rows || [];
    const pointReports = state?.point_reports || {};

    if (!rows.length) {
      $("reportTargetHint").textContent = "Upload or capture a photo first to run an isolated AI analysis.";
      $("reportContainer").hidden = true;
      $("reportEmptyState").hidden = false;
      return;
    }

    let rep = null;
    if (scope === "point") {
      const row = rows.find((r) => r.idx === selectedIdx) || rows[rows.length - 1];
      selectedIdx = row.idx;
      const fname = row.filename ? ` (${row.filename})` : "";
      $("reportTargetHint").textContent = `Showing isolated AI analysis for Point #${row.idx}${fname}.`;
      rep = pointReports[String(row.idx)] || null;
      if (!rep) {
        $("reportEmptyState").innerHTML = `No AI report saved for <strong>Point #${row.idx}${fname}</strong> yet. Click <strong>✨ Run AI Analysis</strong> to analyze only this photo.`;
      }
    } else {
      $("reportTargetHint").textContent = `Showing combined session report across up to 3 frames (${rows.length} total).`;
      rep = state?.report || null;
      if (!rep) {
        $("reportEmptyState").innerHTML = `No combined session report yet. Click <strong>✨ Run AI Analysis</strong>.`;
      }
    }

    if (!rep) {
      $("reportContainer").hidden = true;
      $("reportEmptyState").hidden = false;
      return;
    }

    $("reportEmptyState").hidden = true;
    $("reportContainer").hidden = false;
    const st = rep.overall_status || "UNKNOWN";
    const badge = $("repStatusBadge");
    badge.textContent = st;
    badge.className = `status-badge ${statusBadgeClass(st)}`;
    $("repCropGuess").textContent = `Crop: ${rep.crop_guess || "unknown"}`;
    $("repScopeTag").textContent = rep.scope === "point" ? `Point #${rep.point_idx}` : "Whole Session";
    $("repSourceMeta").textContent = `${rep.source || "AI"}${rep.elapsed_s ? ` · ${rep.elapsed_s}s` : ""}`;
    $("repMsgEn").textContent = rep.message_en || "";
    $("repMsgUr").textContent = rep.message_ur || "";
    $("repIrrigation").textContent = rep.irrigation?.advice || "—";
    $("repFertilizer").textContent = rep.fertilizer_note || "—";

    const issues = rep.issues || [];
    $("repIssuesWrap").hidden = issues.length === 0;
    $("repIssuesTbody").innerHTML = issues
      .map(
        (i) => `
        <tr data-issue-point="${i.point ?? ""}" title="Click to inspect Point #${i.point ?? "-"}">
          <td><strong>#${i.point ?? "-"}</strong></td>
          <td><strong>${i.problem || "-"}</strong></td>
          <td>${i.confidence !== undefined ? `${Math.round(i.confidence * 100)}%` : "-"}</td>
          <td>${i.likely_cause || "-"}</td>
          <td>${i.action || "-"}</td>
        </tr>`
      )
      .join("");

    // Make Detected Issues rows clickable to jump directly to that photo's analysis
    $("repIssuesTbody").querySelectorAll("tr[data-issue-point]").forEach((tr) => {
      tr.addEventListener("click", () => {
        const pt = Number(tr.dataset.issuePoint);
        if (pt) {
          $("reportScope").value = "point";
          selectPoint(pt, true);
        }
      });
    });
  }

  // ------------------------------------------------------------------ Polling Loop
  async function refreshState(bustCache = false) {
    try {
      const r = await fetch("/api/state");
      if (!r.ok) return;
      state = await r.json();

      $("sessionLabel").textContent = `Session: ${state.session}`;
      $("liveStatusPill").className = `status-pill ${state.online ? "online" : ""}`;
      $("liveStatusText").textContent = state.online ? "Live feed active" : "Ready";

      $("cloudCamNote").hidden = !state.is_cloud;
      $("btnLocalStart").disabled = state.is_cloud || state.cam_running;
      $("btnLocalStop").disabled = !state.cam_running;
      if (state.cam_log) $("localCamLog").textContent = state.cam_log;

      const k = state.kpis;
      $("kpiPoints").textContent = k.points;
      $("kpiHealth").textContent = k.avg_health !== null ? `${k.avg_health}/100` : "—";
      $("kpiHealthBar").style.width = k.avg_health !== null ? `${k.avg_health}%` : "0%";
      $("kpiDry").textContent = k.soil_count ? `${k.dry_count}/${k.soil_count}` : "—";

      const c = state.config;
      $("calReadout").textContent = `Dry L = ${Math.round(c.L_dry)} · Wet L = ${Math.round(c.L_wet)}`;
      if (document.activeElement?.type !== "range") {
        $("rngExg").value = c.exg_thr;
        $("rngDry").value = c.dry_thr;
        $("rngBlur").value = c.blur_min;
        $("valExg").textContent = Number(c.exg_thr).toFixed(2);
        $("valDry").textContent = `${Math.round(c.dry_thr * 100)}%`;
        $("valBlur").textContent = Math.round(c.blur_min);
      }

      if (state.rows.length) {
        const newest = state.rows[state.rows.length - 1];
        if (newest.idx > lastSeenIdx) {
          const isFirstLoad = lastSeenIdx === 0;
          lastSeenIdx = newest.idx;
          if (!isFirstLoad && newest.source !== "upload" && newest.source !== "browser_cam") {
            selectedIdx = newest.idx;
            const urgent = String(newest.soil_status).startsWith("DRY") || newest.plant_status === "POOR";
            fireBrowserNotification(
              `AgroScout #${newest.idx} (${newest.source})`,
              `Health: ${newest.health ?? "-"}/100 · ${newest.soil_status}`,
              urgent
            );
          }
        }
      }

      renderInspector(state.rows, bustCache);
      renderTable(state.rows);
      renderChart(state.rows, c);
      updateSelectedKpi(state.rows);
      renderActiveReport();
    } catch (_) {}
  }

  refreshState();
  setInterval(() => refreshState(false), 2500);
})();
