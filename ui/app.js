(() => {
  const $ = (s) => document.querySelector(s);
  const $$ = (s) => [...document.querySelectorAll(s)];

  const VIEW_META = {
    overview: ["Übersicht", "Telemetrie, Akku und Onboard-Konfiguration deiner Cherry Xtrfy M8 Wireless."],
    sensor: ["Sensor & DPI", "Polling-Rate, Lift-Off-Distance, Motion Sync und alle 8 DPI-Stufen direkt im EEPROM."],
    buttons: ["Tasten & Debounce", "Debounce-Zeit gegen Doppelklick-Prellen, Energiespar-Timer und Tastenbelegung."],
    windows: ["Windows & Backup", "Systemweite Maus-Einstellungen unter Windows 11 und lokale EEPROM-Sicherungen."],
  };

  let appState = null;
  let draft = {
    polling_hz: 1000,
    lod_mm: 1,
    motion_sync: true,
    angle_snapping: false,
    ripple_control: false,
    stage_count: 8,
    active_stage: 1,
    stages: [],
    debounce_ms: 8,
    sleep_s: 60,
  };

  let toastTimer = null;
  function showToast(msg, kind = "info") {
    const bar = $("#toastBar");
    $("#toastText").textContent = msg;
    bar.className = `toast-bar ${kind === "ok" ? "ok" : kind === "bad" ? "bad" : ""}`;
    bar.hidden = false;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { bar.hidden = true; }, 5400);
  }
  $("#toastClose").addEventListener("click", () => { $("#toastBar").hidden = true; });

  function switchView(viewId) {
    $$(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.view === viewId));
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${viewId}`));
    const [t, s] = VIEW_META[viewId] || VIEW_META.overview;
    $("#pageTitle").textContent = t;
    $("#pageSub").textContent = s;
  }
  $$(".nav-btn").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.view)));

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...opts,
    });
    const data = await res.json();
    if (!res.ok || data.ok === false) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    return data;
  }

  function syncDraftFromState(s) {
    if (!s) return;
    draft = {
      polling_hz: s.polling_hz,
      lod_mm: s.lod_mm,
      motion_sync: s.motion_sync,
      angle_snapping: s.angle_snapping,
      ripple_control: s.ripple_control,
      stage_count: s.stage_count,
      active_stage: s.active_stage,
      stages: s.stages.map((st) => ({ ...st })),
      debounce_ms: s.debounce_ms,
      sleep_s: s.sleep_s,
    };
  }

  function renderAll() {
    if (!appState) return;
    const { status, settings, eeprom_live, settings_source, eeprom_notice, windows, backups } = appState;

    const connected = Boolean(status?.connected);
    const online = Boolean(status?.online);
    const isWireless = status?.connection_mode === "wireless";
    const modeLabel = status?.connection_label || (isWireless ? "2,4 GHz Wireless" : "USB-C Kabel");

    // Sidebar status
    const dot = $("#connDot");
    dot.className = `status-dot ${online ? "ok" : (connected ? "warn" : "bad")}`;
    $("#connLabel").textContent = online
      ? modeLabel
      : (connected ? (isWireless ? "Wireless · Standby" : "Verbunden (Standby)") : "Getrennt");
    $("#fwLabel").textContent = connected
      ? `FW ${status.firmware_bcd} · ${status.pid}`
      : "25A7 · FA48 / FA49";

    function fmtTimestamp(iso) {
      if (!iso) return "";
      const m = String(iso).match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/);
      return m ? `${m[3]}.${m[2]}.${m[1]}, ${m[4]}:${m[5]}` : String(iso);
    }

    // Notice strip when EEPROM isn't live (standby or receiver read-only)
    const noticeBar = $("#eepromNoticeBar");
    if (eeprom_notice) {
      const cleaned = eeprom_notice.replace(/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?/g, (ts) => fmtTimestamp(ts));
      $("#eepromNoticeText").textContent = cleaned;
      noticeBar.hidden = false;
    } else {
      noticeBar.hidden = true;
    }

    // Overview hero
    const pill = $("#ovConnPill");
    pill.textContent = online ? modeLabel : (connected ? "Standby" : "Offline");
    pill.className = `status-pill ${online ? "ok" : (connected ? "warn" : "bad")}`;

    if (status?.battery_pct !== null && status?.battery_pct !== undefined) {
      const pct = Number(status.battery_pct);
      const estHours = Math.round((pct / 100) * 75);
      $("#ovBattery").textContent = `${pct} %`;
      $("#ovBatteryBar").value = pct;
      $("#ovChargeText").textContent = status.charging ? "Wird per USB-C geladen" : (online ? "Akkubetrieb" : "Zuletzt gemeldet (Standby)");
      $("#ovRuntime").textContent = status.charging ? "Kabel verbunden" : `ca. ${estHours} h Restlaufzeit`;
    } else {
      $("#ovBattery").textContent = "—";
      $("#ovBatteryBar").value = 0;
      $("#ovChargeText").textContent = status?.error || "Kein Akkustand verfügbar";
      $("#ovRuntime").textContent = "—";
    }

    $("#ovLinkDetail").textContent = connected
      ? `Verbindung: ${modeLabel} (${status.vid.replace("0x", "")}:${status.pid.replace("0x", "")})`
      : "Verbindung: Nicht erkannt";
    $("#ovSourceTag").textContent = eeprom_live
      ? "EEPROM: Live"
      : (settings_source === "cached" ? "EEPROM: Gespeicherter Stand" : "EEPROM: Keine Daten");

    // Live DPI LED color inside SVG diagram
    const led = $("#svgDpiLed");
    if (led && settings?.stages?.length) {
      const activeStage = settings.stages[settings.active_stage] || settings.stages[0];
      if (activeStage?.color) {
        led.setAttribute("fill", activeStage.color);
      }
    }

    if (settings) {
      $("#ovDpi").textContent = `${settings.active_dpi} DPI`;
      $("#ovDpiStage").textContent = `Stufe ${settings.active_stage + 1} von ${settings.stage_count}`;
      $("#ovPolling").textContent = `${settings.polling_hz} Hz`;
      $("#ovPollingMeta").textContent = `${(1000 / settings.polling_hz).toFixed(settings.polling_hz === 1000 ? 0 : 1)} ms Intervall`;
      $("#ovDebounce").textContent = `${settings.debounce_ms} ms`;
      $("#ovLod").textContent = `${settings.lod_mm} mm`;
      $("#ovMotionSync").textContent = settings.motion_sync ? "Aktiv" : "Aus";
      const chk = $("#ovChecksumPill");
      chk.textContent = eeprom_live
        ? `${settings.checksum_valid_count}/${settings.checksum_total_count} Checksummen OK`
        : "Cache validiert";
      chk.className = `status-pill ${eeprom_live ? (settings.checksums_all_valid ? "ok" : "bad") : "warn"}`;
    }

    if (windows) {
      $("#ovWinAccel").textContent = windows.enhance_pointer_precision ? "Aktiv" : "Aus (1:1)";
      $("#ovWinSpeed").textContent = `Tempo ${windows.mouse_speed}/20 · ${windows.double_click_ms} ms`;
      $("#swWinAccel").checked = windows.enhance_pointer_precision;
      $("#winSpeedRange").value = windows.mouse_speed;
      $("#winSpeedVal").textContent = `${windows.mouse_speed} / 20`;
      $("#winDblRange").value = windows.double_click_ms;
      $("#winDblVal").textContent = `${windows.double_click_ms} ms`;
      $("#winWheelSelect").value = String(windows.wheel_scroll_lines);
    }

    // Sensor view
    $$("#pollingGroup .seg-btn").forEach((b) => b.classList.toggle("active", Number(b.dataset.hz) === draft.polling_hz));
    $$("#lodGroup .seg-btn").forEach((b) => b.classList.toggle("active", Number(b.dataset.lod) === draft.lod_mm));
    $("#swMotionSync").checked = draft.motion_sync;
    $("#swAngleSnap").checked = draft.angle_snapping;
    $("#swRipple").checked = draft.ripple_control;
    $("#stageCountSelect").value = String(draft.stage_count);
    renderDpiList();

    // Buttons view
    $$("#debounceGroup .seg-btn").forEach((b) => b.classList.toggle("active", Number(b.dataset.deb) === draft.debounce_ms));
    $("#debWarning").hidden = draft.debounce_ms > 2;
    const sleepSel = $("#sleepSelect");
    if ([...sleepSel.options].some((o) => Number(o.value) === draft.sleep_s)) {
      sleepSel.value = String(draft.sleep_s);
    }

    const bList = $("#buttonMapList");
    bList.innerHTML = "";
    (settings?.buttons || []).forEach((btn) => {
      const row = document.createElement("div");
      row.className = "kv-row";
      row.innerHTML = `<span>${btn.name}</span><strong>${btn.action}</strong>`;
      bList.appendChild(row);
    });

    // Backups view
    const bkList = $("#backupList");
    bkList.innerHTML = "";
    if (!backups || backups.length === 0) {
      const row = document.createElement("div");
      row.className = "kv-row";
      row.innerHTML = `<span>Noch keine Sicherung vorhanden</span><strong>—</strong>`;
      bkList.appendChild(row);
    } else {
      backups.forEach((bk) => {
        const row = document.createElement("div");
        row.className = "kv-row";
        const left = document.createElement("span");
        left.className = "tabular";
        left.textContent = `${bk.name} (${bk.saved_at})`;
        const rbtn = document.createElement("button");
        rbtn.type = "button";
        rbtn.className = "btn";
        rbtn.textContent = "Wiederherstellen";
        rbtn.addEventListener("click", async () => {
          if (!window.confirm(`Backup "${bk.name}" wirklich in die Maus zurückschreiben?`)) return;
          try {
            await api("/api/backup/restore", { method: "POST", body: JSON.stringify({ name: bk.name }) });
            showToast(`Backup ${bk.name} erfolgreich wiederhergestellt.`, "ok");
            await loadState();
          } catch (err) {
            showToast(`Wiederherstellung fehlgeschlagen: ${err.message}`, "bad");
          }
        });
        row.appendChild(left);
        row.appendChild(rbtn);
        bkList.appendChild(row);
      });
    }
  }

  function renderDpiList() {
    const root = $("#dpiList");
    root.innerHTML = "";
    draft.stages.forEach((st, idx) => {
      const disabled = idx >= draft.stage_count;
      const row = document.createElement("div");
      row.className = `dpi-row ${idx === draft.active_stage ? "is-active" : ""} ${disabled ? "is-disabled" : ""}`;

      const radio = document.createElement("button");
      radio.type = "button";
      radio.className = "dpi-radio tabular";
      radio.textContent = String(idx + 1);
      radio.disabled = disabled;
      radio.setAttribute("aria-label", `Stufe ${idx + 1} aktivieren`);
      radio.addEventListener("click", () => {
        draft.active_stage = idx;
        const led = $("#svgDpiLed");
        if (led && draft.stages[idx]?.color) led.setAttribute("fill", draft.stages[idx].color);
        renderDpiList();
      });

      const inp = document.createElement("input");
      inp.type = "number";
      inp.className = "dpi-input tabular";
      inp.min = "50";
      inp.max = "26000";
      inp.step = "50";
      inp.value = String(st.dpi);
      inp.disabled = disabled;
      inp.setAttribute("aria-label", `DPI für Stufe ${idx + 1}`);
      inp.addEventListener("change", () => {
        let v = Math.round(Number(inp.value || 800) / 50) * 50;
        v = Math.max(50, Math.min(26000, v));
        inp.value = String(v);
        draft.stages[idx].dpi = v;
      });

      const col = document.createElement("input");
      col.type = "color";
      col.className = "dpi-color";
      col.value = st.color;
      col.disabled = disabled;
      col.setAttribute("aria-label", `LED-Farbe für Stufe ${idx + 1}`);
      col.addEventListener("input", () => {
        draft.stages[idx].color = col.value.toUpperCase();
        if (idx === draft.active_stage) {
          const led = $("#svgDpiLed");
          if (led) led.setAttribute("fill", draft.stages[idx].color);
        }
      });

      row.appendChild(radio);
      row.appendChild(inp);
      row.appendChild(col);
      root.appendChild(row);
    });
  }

  async function loadState() {
    try {
      const data = await api("/api/state");
      appState = data;
      syncDraftFromState(data.settings);
      renderAll();
    } catch (err) {
      showToast(`Status konnte nicht geladen werden: ${err.message}`, "bad");
    }
  }

  // Bindings
  $("#refreshBtn").addEventListener("click", loadState);
  $("#noticeRetryBtn").addEventListener("click", loadState);

  $$("#pollingGroup .seg-btn").forEach((b) => {
    b.addEventListener("click", () => {
      draft.polling_hz = Number(b.dataset.hz);
      $$("#pollingGroup .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
    });
  });

  $$("#lodGroup .seg-btn").forEach((b) => {
    b.addEventListener("click", () => {
      draft.lod_mm = Number(b.dataset.lod);
      $$("#lodGroup .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
    });
  });

  $("#swMotionSync").addEventListener("change", (e) => { draft.motion_sync = e.target.checked; });
  $("#swAngleSnap").addEventListener("change", (e) => { draft.angle_snapping = e.target.checked; });
  $("#swRipple").addEventListener("change", (e) => { draft.ripple_control = e.target.checked; });

  $("#stageCountSelect").addEventListener("change", (e) => {
    draft.stage_count = Number(e.target.value);
    if (draft.active_stage >= draft.stage_count) draft.active_stage = draft.stage_count - 1;
    renderDpiList();
  });

  $$("#debounceGroup .seg-btn").forEach((b) => {
    b.addEventListener("click", () => {
      draft.debounce_ms = Number(b.dataset.deb);
      $$("#debounceGroup .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
      $("#debWarning").hidden = draft.debounce_ms > 2;
    });
  });

  $("#sleepSelect").addEventListener("change", (e) => { draft.sleep_s = Number(e.target.value); });

  $("#winSpeedRange").addEventListener("input", (e) => { $("#winSpeedVal").textContent = `${e.target.value} / 20`; });
  $("#winDblRange").addEventListener("input", (e) => { $("#winDblVal").textContent = `${e.target.value} ms`; });

  $("#applyOptimalBtn").addEventListener("click", async () => {
    const btn = $("#applyOptimalBtn");
    btn.disabled = true;
    try {
      const res = await api("/api/preset/optimal", { method: "POST" });
      showToast(res.message || "Optimales Gaming-Profil aktiv.", res.hw_notice ? "info" : "ok");
      await loadState();
    } catch (err) {
      showToast(`Profil konnte nicht angewendet werden: ${err.message}`, "bad");
    } finally {
      btn.disabled = false;
    }
  });

  $("#saveSensorBtn").addEventListener("click", async () => {
    const btn = $("#saveSensorBtn");
    btn.disabled = true;
    try {
      const res = await api("/api/mouse/apply", {
        method: "POST",
        body: JSON.stringify({
          polling_hz: draft.polling_hz,
          lod_mm: draft.lod_mm,
          motion_sync: draft.motion_sync,
          angle_snapping: draft.angle_snapping,
          ripple_control: draft.ripple_control,
          stage_count: draft.stage_count,
          active_stage: draft.active_stage,
          stages: draft.stages,
        }),
      });
      const count = (res.changed || []).length;
      showToast(count ? `${count} Hardware-Einstellung(en) gespeichert und per Read-Back geprüft.` : "Alle Sensor-Werte waren bereits aktuell.", "ok");
      await loadState();
    } catch (err) {
      showToast(`Speichern fehlgeschlagen: ${err.message}`, "bad");
    } finally {
      btn.disabled = false;
    }
  });

  $("#saveButtonsBtn").addEventListener("click", async () => {
    const btn = $("#saveButtonsBtn");
    btn.disabled = true;
    try {
      const res = await api("/api/mouse/apply", {
        method: "POST",
        body: JSON.stringify({
          debounce_ms: draft.debounce_ms,
          sleep_s: draft.sleep_s,
        }),
      });
      const count = (res.changed || []).length;
      showToast(count ? "Debounce & Sleep gespeichert und verifiziert." : "Keine Änderungen nötig.", "ok");
      await loadState();
    } catch (err) {
      showToast(`Speichern fehlgeschlagen: ${err.message}`, "bad");
    } finally {
      btn.disabled = false;
    }
  });

  $("#saveWinBtn").addEventListener("click", async () => {
    const btn = $("#saveWinBtn");
    btn.disabled = true;
    try {
      await api("/api/windows/apply", {
        method: "POST",
        body: JSON.stringify({
          enhance_pointer_precision: $("#swWinAccel").checked,
          mouse_speed: Number($("#winSpeedRange").value),
          double_click_ms: Number($("#winDblRange").value),
          wheel_scroll_lines: Number($("#winWheelSelect").value),
        }),
      });
      showToast("Windows-11-Mauseinstellungen sofort übernommen.", "ok");
      await loadState();
    } catch (err) {
      showToast(`Übernehmen fehlgeschlagen: ${err.message}`, "bad");
    } finally {
      btn.disabled = false;
    }
  });

  $("#createBackupBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/backup/create", { method: "POST" });
      showToast(`Backup gespeichert: ${res.name}`, "ok");
      await loadState();
    } catch (err) {
      showToast(`Backup fehlgeschlagen: ${err.message}`, "bad");
    }
  });

  // Chatter Quick Check
  let chatterClicks = 0;
  let chatterCount = 0;
  let chatterLastUp = 0;
  let chatterMinGap = null;

  $("#chatterPad").addEventListener("mousedown", (e) => {
    if (e.button !== 0) return;
    const now = performance.now();
    chatterClicks++;
    if (chatterLastUp > 0) {
      const gap = now - chatterLastUp;
      if (chatterMinGap === null || gap < chatterMinGap) chatterMinGap = gap;
      if (gap < 80) chatterCount++;
    }
    $("#chatterCount").textContent = `${chatterClicks} Klicks`;
    $("#chatterPad").classList.toggle("has-chatter", chatterCount > 0);
    const gapText = chatterMinGap === null ? "–" : `${chatterMinGap.toFixed(1)} ms`;
    $("#chatterMeta").textContent = chatterCount > 0
      ? `Prellen erkannt: ${chatterCount}x (< 80 ms) · Min. Abstand ${gapText}`
      : `Min. Abstand: ${gapText} · Kein Prellen erkannt`;
  });
  $("#chatterPad").addEventListener("mouseup", (e) => {
    if (e.button === 0) chatterLastUp = performance.now();
  });
  $("#chatterResetBtn").addEventListener("click", () => {
    chatterClicks = 0;
    chatterCount = 0;
    chatterLastUp = 0;
    chatterMinGap = null;
    $("#chatterCount").textContent = "0 Klicks";
    $("#chatterMeta").textContent = "Hier normal klicken — zeigt min. Abstand und Prellen (< 80 ms).";
    $("#chatterPad").classList.remove("has-chatter");
  });

  loadState();
  setInterval(async () => {
    if (document.hidden) return;
    try {
      const s = await api("/api/status");
      if (appState) {
        const modeChanged = appState.status?.connection_mode !== s.status?.connection_mode;
        const wokeUp = !appState.status?.online && s.status?.online;
        appState.status = s.status;
        if (modeChanged || wokeUp) {
          await loadState();
        } else {
          renderAll();
        }
      }
    } catch {
      /* silent background poll */
    }
  }, 12000);
})();
