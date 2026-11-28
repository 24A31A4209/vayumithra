/* ==========================================================================
   VayuMithra — Intelligent Clean-Air Companion (Vanilla JS)
   ========================================================================== */

const SECTION_META = {
  today: {
    title: "Today — Air Quality Intelligence",
    subtitle: "Personal briefing, hourly forecast trends, and your clean-air plan for today",
  },
  indoor: {
    title: "Indoor Air — Family Protection",
    subtitle: "Home-tailored ventilation balance, source control, and HEPA guidance",
  },
  impact: {
    title: "My Impact — Personal & Community",
    subtitle: "Transport CO₂e estimates, habit consistency, and illustrative community scale",
  },
  ask: {
    title: "Ask VayuMithra",
    subtitle: "Environmental decision-support grounded in your location, plan, and indoor context",
  },
};

const DEFAULT_FACTORS = {
  car: 0.192,
  bus: 0.089,
  metro: 0.035,
  two_wheeler: 0.084,
  cycling: 0.0,
  walking: 0.0,
  combined_reduction_pct: 35,
};

const state = {
  isDemo: false,
  geminiConfigured: false,
  geminiModel: "",
  selectedCity: null, // Never assume a default city silently
  onboardingCityDraft: null,
  airQuality: null,
  routine: null,
  completedPlanIds: [],
  chartMetric: "us_aqi",
  trackerStats: null,
  chatHistory: [],
};

const $ = (id) => document.getElementById(id);

function showToast(message) {
  const toast = $("toast");
  toast.textContent = message;
  toast.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => toast.classList.add("hidden"), 3200);
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function inlineFormat(s) {
  return s
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\*(.+?)\*/g, "<em>$1</em>");
}

function formatSimpleMarkdown(text) {
  const escaped = escapeHtml(text);
  const lines = escaped.split(/\r?\n/);
  let html = "";
  let inList = false;

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (line.startsWith("- ") || line.startsWith("* ")) {
      if (!inList) {
        html += "<ul>";
        inList = true;
      }
      html += `<li>${inlineFormat(line.slice(2))}</li>`;
    } else {
      if (inList) {
        html += "</ul>";
        inList = false;
      }
      if (line) {
        html += `<p>${inlineFormat(line)}</p>`;
      }
    }
  }
  if (inList) html += "</ul>";
  return html || `<p>${escaped}</p>`;
}

function getAqiColor(aqi) {
  if (aqi === null || aqi === undefined) return "#64748b";
  if (aqi <= 50) return "#15803d";
  if (aqi <= 100) return "#0369a1";
  if (aqi <= 150) return "#b45309";
  if (aqi <= 200) return "#b91c1c";
  if (aqi <= 300) return "#7e22ce";
  return "#881337";
}

function getPm25Color(pm) {
  if (pm === null || pm === undefined) return "#64748b";
  if (pm <= 12) return "#15803d";
  if (pm <= 35.4) return "#0369a1";
  if (pm <= 55.4) return "#b45309";
  if (pm <= 150.4) return "#b91c1c";
  return "#7e22ce";
}

async function apiJson(url, options = {}) {
  const resp = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const err = new Error(data.error || `Request failed (${resp.status})`);
    err.payload = data;
    throw err;
  }
  return data;
}

// --------------------------------------------------------------------------
// Navigation & Demo Mode
// --------------------------------------------------------------------------
function switchSection(sectionKey) {
  document.querySelectorAll(".nav-item").forEach((btn) => {
    const active = btn.dataset.section === sectionKey;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });

  document.querySelectorAll(".view-section").forEach((sec) => {
    const active = sec.id === `section-${sectionKey}`;
    sec.classList.toggle("active", active);
    sec.setAttribute("aria-hidden", active ? "false" : "true");
  });

  const meta = SECTION_META[sectionKey];
  if (meta) {
    $("page-title").textContent = meta.title;
    $("page-subtitle").textContent = meta.subtitle;
  }
  closeMobileSidebar();
}

function closeMobileSidebar() {
  $("sidebar").classList.remove("open");
  $("sidebar-backdrop").classList.remove("open");
  $("mobile-menu-btn").setAttribute("aria-expanded", "false");
}

function setDemoMode(enabled, reloadData = true) {
  state.isDemo = Boolean(enabled);
  $("demo-mode-switch").checked = state.isDemo;
  $("global-demo-banner").classList.toggle("hidden", !state.isDemo);

  const badge = $("data-mode-badge");
  badge.classList.toggle("mode-demo", state.isDemo);
  badge.classList.toggle("mode-live", !state.isDemo);
  $("data-mode-text").textContent = state.isDemo ? "Demo Data Mode" : "Model Estimate Mode";

  updateChatContextPills();
  if (reloadData && state.selectedCity) {
    loadAirQuality();
  }
}

// --------------------------------------------------------------------------
// Location Search & Browser Geolocation
// --------------------------------------------------------------------------
function setAqStatus(message, type = "info", showDemoShortcut = false) {
  const box = $("aq-status-box");
  if (!message) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  box.className = `status-box ${type}`;
  box.innerHTML = `<span>${escapeHtml(message)}</span>`;
  if (showDemoShortcut && !state.isDemo) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-sm btn-outline";
    btn.textContent = "Enable Demo Mode";
    btn.addEventListener("click", () => {
      if (!state.selectedCity) {
        state.selectedCity = {
          name: "New Delhi",
          admin1: "Delhi",
          country: "India",
          latitude: 28.6139,
          longitude: 77.2090,
        };
      }
      setDemoMode(true, true);
    });
    box.appendChild(btn);
  }
  box.classList.remove("hidden");
}

async function searchGeocode(query, resultsContainer, onSelect) {
  if (query.trim().length < 2) {
    resultsContainer.classList.add("hidden");
    throw new Error("Please enter at least 2 characters for a city name.");
  }
  const data = await apiJson(
    `/api/geocode?q=${encodeURIComponent(query.trim())}&demo=${state.isDemo ? "true" : "false"}`
  );
  const items = data.results || [];
  resultsContainer.innerHTML = "";
  if (!items.length) {
    resultsContainer.classList.add("hidden");
    return 0;
  }
  items.forEach((loc) => {
    const btnItem = document.createElement("button");
    btnItem.type = "button";
    btnItem.className = "geo-item";
    const sub = [loc.admin1, loc.country].filter(Boolean).join(", ");
    btnItem.innerHTML = `
      <div>
        <strong>${escapeHtml(loc.name)}</strong>
        <span class="muted small-text">${sub ? " — " + escapeHtml(sub) : ""}</span>
      </div>
      <span class="muted small-text">${Number(loc.latitude).toFixed(2)}, ${Number(loc.longitude).toFixed(2)}</span>
    `;
    btnItem.addEventListener("click", () => {
      resultsContainer.classList.add("hidden");
      onSelect({
        name: loc.name,
        admin1: loc.admin1 || "",
        country: loc.country || "",
        latitude: Number(loc.latitude),
        longitude: Number(loc.longitude),
      });
    });
    resultsContainer.appendChild(btnItem);
  });
  resultsContainer.classList.remove("hidden");
  return items.length;
}

async function handleCitySearch(event) {
  event.preventDefault();
  const q = $("city-search-input").value;
  const resultsBox = $("geocode-results");
  const btn = $("city-search-btn");
  btn.disabled = true;
  btn.textContent = "Searching…";

  try {
    setAqStatus(`Searching locations matching "${q.trim()}"…`, "info");
    const count = await searchGeocode(q, resultsBox, (city) => {
      selectCityAndLoad(city);
    });
    if (count === 0) {
      setAqStatus(`No cities found for "${q.trim()}". Try a nearby major city.`, "info");
    } else {
      setAqStatus("");
    }
  } catch (err) {
    setAqStatus(err.message, "error", Boolean(err.payload?.demo_available));
  } finally {
    btn.disabled = false;
    btn.textContent = "Search City";
  }
}

function requestBrowserLocation(onResolved, statusCallback) {
  if (!navigator.geolocation) {
    statusCallback("Browser geolocation is unavailable on this device. Please search for your city manually.");
    return;
  }
  statusCallback("Requesting browser location permission…");
  navigator.geolocation.getCurrentPosition(
    async (pos) => {
      const lat = pos.coords.latitude;
      const lon = pos.coords.longitude;
      try {
        const loc = await apiJson(`/api/reverse-geocode?lat=${lat}&lon=${lon}`);
        onResolved(loc);
      } catch (err) {
        onResolved({
          name: `My Location (${lat.toFixed(2)}, ${lon.toFixed(2)})`,
          admin1: "",
          country: "",
          latitude: lat,
          longitude: lon,
        });
      }
    },
    (err) => {
      const msg =
        err.code === 1
          ? "Location permission denied. Please search and select your city manually."
          : "Could not determine your GPS location. Please search your city manually.";
      statusCallback(msg, true);
    },
    { timeout: 8000 }
  );
}

function selectCityAndLoad(cityObj) {
  state.selectedCity = cityObj;
  $("location-picker-panel").classList.add("hidden");
  loadAirQuality();
}

// --------------------------------------------------------------------------
// Air Quality Overview & Hourly Trend
// --------------------------------------------------------------------------
async function loadAirQuality() {
  if (!state.selectedCity) {
    $("no-location-prompt").classList.remove("hidden");
    $("today-intel-grid").classList.add("hidden");
    return;
  }
  const c = state.selectedCity;
  $("no-location-prompt").classList.add("hidden");
  $("today-intel-grid").classList.remove("hidden");
  $("refresh-aq-btn").disabled = true;

  setAqStatus(
    state.isDemo
      ? `Loading simulated Demo Sample Data for ${c.name}…`
      : `Fetching Open-Meteo / CAMS model estimates for ${c.name}…`,
    "info"
  );

  try {
    const params = new URLSearchParams({
      lat: c.latitude,
      lon: c.longitude,
      city: c.name,
      admin1: c.admin1 || "",
      country: c.country || "",
      demo: state.isDemo ? "true" : "false",
    });
    const data = await apiJson(`/api/air-quality?${params.toString()}`);
    state.airQuality = data;
    renderAirQuality(data);
    setAqStatus("");
    // Automatically keep Your Plan for Today synchronized
    generateDailyPlan(false);
    runIndoorAdvice(false);
  } catch (err) {
    state.airQuality = null;
    renderUnavailableDashboard(err.message);
    setAqStatus(err.message, "error", Boolean(err.payload?.demo_available));
  } finally {
    $("refresh-aq-btn").disabled = false;
  }
}

function renderUnavailableDashboard(reason) {
  const c = state.selectedCity;
  $("aq-city-heading").textContent = [c.name, c.admin1, c.country].filter(Boolean).join(", ");
  $("aq-data-type-badge").textContent = "Data Unavailable";
  $("aq-data-type-badge").classList.remove("demo");
  $("aq-updated-text").textContent = "Source timestamp: Unavailable";
  $("aq-source-pill").textContent = "Open-Meteo / CAMS Unavailable";
  $("aq-source-pill").classList.remove("demo");
  $("aq-stale-warning").classList.add("hidden");
  $("aq-score-value").textContent = "N/A";
  $("aq-meter-fill").style.width = "0%";
  $("aq-badge").style.background = "#f1f5f3";
  $("aq-badge").style.color = "#42524c";
  $("aq-category-name").textContent = "Air Quality Estimate Unavailable";
  $("aq-summary-text").textContent = reason;
  $("aq-guidance-text").textContent =
    "VayuMithra never fabricates live AQI readings. Switch on Demo Mode to explore simulated scenarios or try refreshing later.";
  $("aq-attribution-text").textContent = "";

  ["val-pm25", "val-pm10", "val-o3", "val-no2", "val-co", "val-so2", "val-euaqi", "val-cpcb"].forEach(
    (id) => {
      $(id).textContent = "Unavailable";
    }
  );
  $("cpcb-note").textContent = "";
  $("trend-intelligence-text").textContent = "Hourly trend unavailable without forecast data.";
  $("hourly-chart-container").innerHTML =
    '<div class="empty-state">Hourly forecast chart is unavailable right now.</div>';

  $("sidebar-city-name").textContent = c.name;
  $("sidebar-aqi-pill").textContent = "N/A";
  $("sidebar-aqi-pill").style.background = "#e5ebe8";
  updateChatContextPills();
  generateDailyPlan(false);
}

function renderAirQuality(data) {
  const c = data.city || state.selectedCity;
  const cur = data.current || {};
  const cls = data.classification || {};
  const cpcb = data.cpcb_indicative || {};
  const trend = data.trend_analysis || {};
  const isDemo = Boolean(data.is_demo);

  $("aq-city-heading").textContent = [c.name, c.admin1, c.country].filter(Boolean).join(", ");
  const typeBadge = $("aq-data-type-badge");
  typeBadge.textContent = data.data_type_label || (isDemo ? "Demo Sample Data" : "Model-Based Estimate");
  typeBadge.classList.toggle("demo", isDemo);

  $("aq-updated-text").textContent = isDemo
    ? `Demo scenario timestamp: ${data.last_updated} • Coordinates: ${Number(c.latitude).toFixed(2)}, ${Number(c.longitude).toFixed(2)}`
    : `Source timestamp: ${data.last_updated} (${data.timezone}) • Coordinates: ${Number(c.latitude).toFixed(2)}, ${Number(c.longitude).toFixed(2)}`;

  const sourcePill = $("aq-source-pill");
  sourcePill.textContent = data.data_source || "Open-Meteo / CAMS";
  sourcePill.classList.toggle("demo", isDemo);
  $("aq-stale-warning").classList.toggle("hidden", !data.is_stale);

  const aqiVal = cur.us_aqi;
  $("aq-score-value").textContent = aqiVal !== null && aqiVal !== undefined ? aqiVal : "Unavailable";
  const meterPct = aqiVal !== null && aqiVal !== undefined ? Math.min(100, Math.round((aqiVal / 350) * 100)) : 0;
  $("aq-meter-fill").style.width = `${meterPct}%`;

  const badge = $("aq-badge");
  badge.style.background = cls.bg || "#f1f5f3";
  badge.style.color = cls.color || "#111c18";

  $("aq-category-name").textContent = cls.category || "Unavailable";
  $("aq-summary-text").textContent = cls.summary || "";
  $("aq-guidance-text").textContent = cls.guidance || "";
  $("aq-attribution-text").textContent = data.provider_attribution || "";

  const fmtVal = (v, unit = " µg/m³") =>
    v !== null && v !== undefined ? `${v}${unit}` : "Unavailable";

  $("val-pm25").textContent = fmtVal(cur.pm2_5);
  $("val-pm10").textContent = fmtVal(cur.pm10);
  $("val-o3").textContent = fmtVal(cur.ozone);
  $("val-no2").textContent = fmtVal(cur.nitrogen_dioxide);
  $("val-co").textContent = fmtVal(cur.carbon_monoxide);
  $("val-so2").textContent = fmtVal(cur.sulphur_dioxide);
  $("val-euaqi").textContent =
    cur.european_aqi !== null && cur.european_aqi !== undefined ? cur.european_aqi : "Unavailable";

  if (cpcb.value !== null && cpcb.value !== undefined) {
    $("val-cpcb").textContent = `${cpcb.value} (${cpcb.category}, prominent: ${cpcb.prominent_pollutant})`;
  } else {
    $("val-cpcb").textContent = "Unavailable";
  }
  $("cpcb-note").textContent = cpcb.note || "";

  $("trend-intelligence-text").textContent = trend.summary || "Hourly forecast loaded.";

  $("sidebar-city-name").textContent = c.name;
  $("sidebar-aqi-pill").textContent = aqiVal !== null && aqiVal !== undefined ? aqiVal : "N/A";
  $("sidebar-aqi-pill").style.background = cls.bg || "#e5ebe8";
  $("sidebar-aqi-pill").style.color = cls.color || "#111c18";

  renderHourlyChart(data.hourly || [], state.chartMetric);
  updateChatContextPills();
}

function renderHourlyChart(hourly, metric = "us_aqi") {
  const container = $("hourly-chart-container");
  const tooltip = $("chart-tooltip");
  tooltip.classList.add("hidden");

  const valid = hourly.filter((h) => h[metric] !== null && h[metric] !== undefined);
  if (!valid.length) {
    container.innerHTML = '<div class="empty-state">Hourly forecast points are unavailable for this metric.</div>';
    return;
  }

  const width = 760;
  const height = 220;
  const padLeft = 44;
  const padRight = 16;
  const padTop = 18;
  const padBottom = 34;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const baseFloor = metric === "pm2_5" ? 60 : 120;
  const maxVal = Math.max(baseFloor, ...valid.map((p) => p[metric])) * 1.12;
  const barGap = 4;
  const step = plotW / hourly.length;
  const barW = Math.max(10, step - barGap);

  const gridLevels =
    metric === "pm2_5"
      ? [15, 35, 60, 100, 150, 250].filter((l) => l <= maxVal + 15)
      : [50, 100, 150, 200, 300].filter((l) => l <= maxVal + 25);

  const svgParts = [
    `<svg class="chart-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="24-hour ${metric} forecast chart">`,
  ];

  for (const lvl of gridLevels) {
    const y = padTop + plotH - (lvl / maxVal) * plotH;
    svgParts.push(
      `<line x1="${padLeft}" y1="${y.toFixed(1)}" x2="${width - padRight}" y2="${y.toFixed(1)}" stroke="#dfe6e2" stroke-dasharray="4 4" />`,
      `<text x="${padLeft - 6}" y="${(y + 4).toFixed(1)}" text-anchor="end" font-size="11" fill="#64746e">${lvl}</text>`
    );
  }

  hourly.forEach((pt, idx) => {
    const val = pt[metric];
    const x = padLeft + idx * step + barGap / 2;
    if (val !== null && val !== undefined) {
      const h = Math.max(4, (val / maxVal) * plotH);
      const y = padTop + plotH - h;
      const color = metric === "pm2_5" ? getPm25Color(val) : getAqiColor(val);
      svgParts.push(
        `<rect class="chart-bar" data-idx="${idx}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="3" fill="${color}" />`
      );
    }
    if (idx % 3 === 0) {
      svgParts.push(
        `<text x="${(x + barW / 2).toFixed(1)}" y="${height - 10}" text-anchor="middle" font-size="11" fill="#42524c">${escapeHtml(pt.label)}</text>`
      );
    }
  });

  svgParts.push("</svg>");
  container.innerHTML = svgParts.join("");

  container.querySelectorAll(".chart-bar").forEach((bar) => {
    const idx = Number(bar.dataset.idx);
    const pt = hourly[idx];
    const showTip = (e) => {
      const aqiTxt = pt.us_aqi !== null && pt.us_aqi !== undefined ? `US AQI ${pt.us_aqi}` : "AQI N/A";
      const pmTxt = pt.pm2_5 !== null && pt.pm2_5 !== undefined ? ` • PM2.5: ${pt.pm2_5} µg/m³` : "";
      tooltip.innerHTML = `<strong>${escapeHtml(pt.label)}</strong>: ${aqiTxt}${pmTxt}`;
      const rect = container.getBoundingClientRect();
      const parentRect = container.closest(".chart-card").getBoundingClientRect();
      const clientX = e.clientX || rect.left + rect.width / 2;
      const clientY = e.clientY || rect.top + 60;
      tooltip.style.left = `${Math.max(12, Math.min(parentRect.width - 210, clientX - parentRect.left + 10))}px`;
      tooltip.style.top = `${Math.max(12, clientY - parentRect.top - 38)}px`;
      tooltip.classList.remove("hidden");
    };
    bar.addEventListener("mouseenter", showTip);
    bar.addEventListener("mousemove", showTip);
    bar.addEventListener("click", showTip);
    bar.addEventListener("mouseleave", () => tooltip.classList.add("hidden"));
  });
}

// --------------------------------------------------------------------------
// Your Plan for Today (Recommendations + Completion Tracking)
// --------------------------------------------------------------------------
async function generateDailyPlan(showFeedback = true) {
  if (!state.selectedCity) return;
  const errBox = $("routine-error");
  errBox.classList.add("hidden");

  const duration = Number($("routine-duration").value) || 30;
  if (duration < 5 || duration > 720) {
    errBox.textContent = "Outdoor duration must be between 5 and 720 minutes.";
    errBox.classList.remove("hidden");
    return;
  }

  const btn = $("generate-routine-btn");
  btn.disabled = true;

  try {
    const res = await apiJson("/api/routine", {
      method: "POST",
      body: JSON.stringify({
        city: state.selectedCity.name,
        lifestyle: $("routine-lifestyle").value,
        main_activity: $("routine-activity").value,
        transport: $("routine-transport").value,
        duration_minutes: duration,
        indoor_concerns: $("routine-concerns").value.trim(),
        is_demo: state.isDemo,
        air_quality: state.airQuality,
      }),
    });

    state.routine = res;
    $("routine-data-note").textContent = res.data_note;
    renderPlanItems(res.plan_items || []);
    updateChatContextPills();
    if (showFeedback) {
      showToast("Your Plan for Today has been updated.");
    }
  } catch (err) {
    errBox.textContent = err.message;
    errBox.classList.remove("hidden");
  } finally {
    btn.disabled = false;
  }
}

function renderPlanItems(items) {
  const grid = $("plan-items-list");
  if (!items.length) {
    grid.innerHTML = '<div class="empty-state">No plan recommendations available yet.</div>';
    return;
  }
  grid.innerHTML = "";

  items.forEach((item) => {
    const isDone = state.completedPlanIds.includes(item.id);
    const card = document.createElement("div");
    card.className = `plan-card${isDone ? " completed" : ""}`;
    card.innerHTML = `
      <div class="plan-card-top">
        <h4>${escapeHtml(item.title)}</h4>
        <span class="basis-badge">${escapeHtml(item.basis)}</span>
      </div>
      <p class="plan-what">${escapeHtml(item.what)}</p>
      <ul class="plan-meta-list">
        <li><strong>Why:</strong> ${escapeHtml(item.why)}</li>
        <li><strong>When useful:</strong> ${escapeHtml(item.when)}</li>
        <li><strong>Expected benefit:</strong> ${escapeHtml(item.benefit)}</li>
      </ul>
      <label class="plan-complete-label">
        <input type="checkbox" ${isDone ? "checked" : ""} />
        <span>${isDone ? "Completed today" : "Mark action as completed"}</span>
      </label>
    `;

    const cb = card.querySelector('input[type="checkbox"]');
    cb.addEventListener("change", async () => {
      if (cb.checked) {
        if (!state.completedPlanIds.includes(item.id)) {
          state.completedPlanIds.push(item.id);
        }
        await logTrackerAction(item.action_type || "indoor_air_protection", `Completed plan step: ${item.title}`, false);
        showToast(`Logged "${item.title}" to My Impact!`);
      } else {
        state.completedPlanIds = state.completedPlanIds.filter((x) => x !== item.id);
      }
      card.classList.toggle("completed", cb.checked);
      card.querySelector(".plan-complete-label span").textContent = cb.checked
        ? "Completed today"
        : "Mark action as completed";

      apiJson("/api/preferences", {
        method: "POST",
        body: JSON.stringify({ completed_plan_ids: state.completedPlanIds }),
      }).catch(() => {});
    });

    grid.appendChild(card);
  });
}

// --------------------------------------------------------------------------
// Indoor Air — Personalized Home Protection
// --------------------------------------------------------------------------
async function runIndoorAdvice(showFeedback = true) {
  const payload = {
    home_type: $("indoor-home-type").value,
    cooking_method: $("indoor-cooking").value,
    has_purifier: $("indoor-purifier").value,
    ventilation_type: $("indoor-ventilation").value,
    indoor_concerns: $("indoor-concern-input").value.trim() || $("routine-concerns").value.trim(),
    current_aqi: state.airQuality?.current?.us_aqi ?? null,
    is_demo: state.isDemo,
  };

  try {
    const res = await apiJson("/api/indoor-advice", {
      method: "POST",
      body: JSON.stringify(payload),
    });

    const city = state.selectedCity?.name;
    const aqi = state.airQuality?.current?.us_aqi;
    $("indoor-vent-title").textContent =
      city && aqi !== null && aqi !== undefined
        ? `Home Guidance for ${city} (US AQI ${aqi}${state.isDemo ? ", Demo" : ""})`
        : "Tailored Household Guidance";
    $("indoor-vent-advice").textContent = "Balanced around your home setup and current outdoor air quality.";

    const list = $("indoor-personalized-list");
    list.innerHTML = "";
    (res.recommendations || []).forEach((rec) => {
      const el = document.createElement("div");
      el.className = "indoor-rec-item";
      el.innerHTML = `
        <div class="indoor-rec-head">
          <h4>${escapeHtml(rec.title)}</h4>
          <span class="basis-badge">${escapeHtml(rec.basis)}</span>
        </div>
        <p>${escapeHtml(rec.recommendation)}</p>
        <div class="indoor-rec-when">When useful: ${escapeHtml(rec.when)}</div>
      `;
      list.appendChild(el);
    });

    $("indoor-evidence-note").textContent = res.evidence_note;
    if (showFeedback) {
      showToast("Indoor protection plan updated.");
    }
  } catch (err) {
    if (showFeedback) showToast(err.message);
  }
}

// --------------------------------------------------------------------------
// My Impact — Calculator, Tracker & Community Projection
// --------------------------------------------------------------------------
async function runImpactCalculation(event) {
  if (event) event.preventDefault();
  const errBox = $("calc-error");
  errBox.classList.add("hidden");

  const payload = {
    comparison: $("calc-comparison").value,
    distance_km: Number($("calc-distance").value),
    trips_per_week: Number($("calc-trips").value),
    emission_factors: {
      car: Number($("ef-car").value),
      bus: Number($("ef-bus").value),
      metro: Number($("ef-metro").value),
      two_wheeler: Number($("ef-two-wheeler").value),
      cycling: Number($("ef-cycling").value),
      walking: Number($("ef-walking").value),
      combined_reduction_pct: Number($("ef-combined").value),
    },
  };

  try {
    const res = await apiJson("/api/impact/calculate", {
      method: "POST",
      body: JSON.stringify(payload),
    });

    $("calc-per-trip").textContent = `${res.per_trip_saved_kg} kg CO₂e`;
    $("calc-weekly").textContent = `${res.weekly_saved_kg} kg CO₂e`;
    $("calc-monthly").textContent = `${res.monthly_saved_kg} kg CO₂e`;

    $("bar-base-label").textContent = res.baseline_label;
    $("bar-base-val").textContent = `${res.weekly_baseline_kg} kg CO₂e / wk`;
    $("bar-alt-label").textContent = res.alternative_label;
    $("bar-alt-val").textContent = `${res.weekly_chosen_kg} kg CO₂e / wk`;

    const altFillPct =
      res.weekly_baseline_kg > 0
        ? Math.max(3, Math.round((res.weekly_chosen_kg / res.weekly_baseline_kg) * 100))
        : 0;
    $("bar-base-fill").style.width = "100%";
    $("bar-alt-fill").style.width = `${res.weekly_chosen_kg === 0 ? 0 : altFillPct}%`;

    $("calc-reduction-badge").textContent =
      `Estimated ${res.reduction_pct}% CO₂e reduction per week compared to solo car travel.`;
    $("calc-assumptions-text").textContent = res.assumptions.explanation;
    $("calc-aqi-disclaimer").textContent = res.aqi_disclaimer;
  } catch (err) {
    errBox.textContent = err.message;
    errBox.classList.remove("hidden");
  }
}

function updateCommunityProjection() {
  const scale = Number($("community-scale-select").value) || 250;
  const userWeekly = state.trackerStats?.weekly_co2_kg || 0;
  const paceForProjection = userWeekly > 0 ? userWeekly : 5.0; // Clearly noted fallback illustrative pace
  const monthlyCollective = Math.round(paceForProjection * 4.33 * scale);

  $("comm-user-weekly").textContent = `${userWeekly} kg`;
  $("comm-projected-monthly").textContent = `~${monthlyCollective.toLocaleString()} kg CO₂e`;
  $("comm-scale-note").textContent =
    userWeekly > 0
      ? `Illustrative projection: ${scale.toLocaleString()} households matching your ${userWeekly} kg/wk pace`
      : `Illustrative projection: ${scale.toLocaleString()} households at a sample 5 kg/wk pace`;
  $("comm-smoke-free").textContent = `${scale.toLocaleString()} households`;
}

function renderTracker(data) {
  const stats = data.stats || {};
  state.trackerStats = stats;
  const actions = data.actions || [];

  $("tracker-weekly-count").textContent = `${stats.weekly_count || 0} / ${stats.weekly_goal || 7}`;
  $("tracker-monthly-count").textContent = `${stats.monthly_count || 0} / ${stats.monthly_goal || 25}`;
  $("tracker-weekly-co2").textContent = `${stats.weekly_co2_kg || 0} kg`;

  const wPct = stats.weekly_progress_pct || 0;
  $("tracker-progress-pct").textContent = `${wPct}%`;
  $("tracker-progress-fill").style.width = `${wPct}%`;
  $("tracker-progressbar").setAttribute("aria-valuenow", String(wPct));

  const mPct = stats.monthly_progress_pct || 0;
  $("tracker-monthly-pct").textContent = `${mPct}%`;
  $("tracker-monthly-fill").style.width = `${mPct}%`;
  $("tracker-active-days").textContent = `${stats.active_days_month || 0}`;

  // 7-day consistency strip
  const strip = $("tracker-consistency-chart");
  strip.innerHTML = "";
  (stats.daily_series || []).forEach((d) => {
    const cell = document.createElement("div");
    cell.className = `day-cell${d.count > 0 ? " active-day" : ""}`;
    cell.innerHTML = `<div>${escapeHtml(d.label)}</div><strong>${d.count}</strong>`;
    strip.appendChild(cell);
  });

  const breakdown = stats.weekly_breakdown || {};
  const breakdownLabels = {
    used_public_transport: "Public Transit",
    avoided_car_trip: "Avoided Vehicle",
    combined_errands: "Combined Errands",
    avoided_waste_burning: "No Waste Burning",
    reduced_indoor_sources: "Indoor Source Ctrl",
    cleaner_commute: "Cleaner Commute",
  };
  $("tracker-breakdown").innerHTML = Object.entries(breakdownLabels)
    .map(
      ([k, label]) =>
        `<span class="breakdown-chip">${escapeHtml(label)}: <strong>${breakdown[k] || 0}</strong></span>`
    )
    .join("");

  const list = $("tracker-history-list");
  if (!actions.length) {
    list.innerHTML = '<div class="empty-state">No actions logged yet. Record an action above to track your consistency.</div>';
  } else {
    list.innerHTML = "";
    actions.forEach((act) => {
      const item = document.createElement("div");
      item.className = "history-item";
      const dt = new Date(act.created_at);
      const dateStr = Number.isNaN(dt.getTime()) ? act.created_at : dt.toLocaleString();
      const co2Note = act.co2_saved_kg > 0 ? ` • ~${act.co2_saved_kg} kg CO₂e` : "";
      item.innerHTML = `
        <div>
          <div class="history-item-title">${escapeHtml(act.action_label)}</div>
          <div class="history-item-meta">${escapeHtml(dateStr)}${escapeHtml(co2Note)}${act.notes ? " • " + escapeHtml(act.notes) : ""}</div>
        </div>
        <button type="button" class="delete-entry-btn" aria-label="Remove action">Remove</button>
      `;
      item.querySelector(".delete-entry-btn").addEventListener("click", async () => {
        try {
          const updated = await apiJson(`/api/tracker/${act.id}`, { method: "DELETE" });
          renderTracker(updated);
          showToast("Action removed.");
        } catch (err) {
          showToast(err.message);
        }
      });
      list.appendChild(item);
    });
  }

  updateCommunityProjection();
}

async function logTrackerAction(actionType, notes = "", toast = true) {
  const errBox = $("tracker-error");
  errBox.classList.add("hidden");
  try {
    const updated = await apiJson("/api/tracker", {
      method: "POST",
      body: JSON.stringify({ action_type: actionType, notes }),
    });
    renderTracker(updated);
    if (toast) showToast("Clean-air action recorded.");
  } catch (err) {
    errBox.textContent = err.message;
    errBox.classList.remove("hidden");
  }
}

// --------------------------------------------------------------------------
// Ask VayuMithra Chat
// --------------------------------------------------------------------------
function updateChatContextPills() {
  const city = state.airQuality?.city?.name || state.selectedCity?.name || "Not selected";
  const aqi = state.airQuality?.current?.us_aqi;
  const demoTag = state.isDemo ? " (Demo)" : "";
  $("chat-city-pill").textContent =
    aqi !== null && aqi !== undefined
      ? `Location: ${city}${demoTag} • US AQI ${aqi}`
      : `Location: ${city}${demoTag}`;

  const aiPill = $("chat-ai-mode-pill");
  if (state.geminiConfigured) {
    aiPill.textContent = `Gemini (${state.geminiModel})`;
    aiPill.style.background = "#edf7f5";
    aiPill.style.color = "#14532d";
  } else {
    aiPill.textContent = "Offline Safety Fallback";
    aiPill.style.background = "#fef3c7";
    aiPill.style.color = "#92400e";
  }
}

function appendChatMessage(role, content, metaLabel) {
  const box = $("chat-messages");
  const bubble = document.createElement("div");
  bubble.className = `msg-bubble ${role}`;
  bubble.innerHTML = `
    <div class="msg-meta">${escapeHtml(metaLabel)}</div>
    <div class="msg-body">${role === "user" ? escapeHtml(content) : formatSimpleMarkdown(content)}</div>
  `;
  box.appendChild(bubble);
  box.scrollTop = box.scrollHeight;
}

async function sendChatMessage(messageText) {
  const errBox = $("chat-error");
  errBox.classList.add("hidden");
  const clean = messageText.trim();
  if (!clean) {
    errBox.textContent = "Please enter a question for Ask VayuMithra.";
    errBox.classList.remove("hidden");
    return;
  }

  appendChatMessage("user", clean, "You");
  $("chat-input").value = "";

  const btn = $("chat-send-btn");
  btn.disabled = true;
  btn.textContent = "Analyzing…";

  const contextPayload = {
    city: state.airQuality?.city?.name || state.selectedCity?.name || "",
    is_demo: state.isDemo,
    air_quality: state.airQuality,
    preferences: {
      lifestyle: $("routine-lifestyle").value,
      main_activity: $("routine-activity").value,
      transport: $("routine-transport").value,
      duration_minutes: Number($("routine-duration").value) || 30,
      indoor_concerns: $("routine-concerns").value.trim() || $("indoor-concern-input").value.trim(),
      home_type: $("indoor-home-type").value,
      cooking_method: $("indoor-cooking").value,
      has_purifier: $("indoor-purifier").value,
    },
    routine: state.routine,
    indoor_concerns: $("routine-concerns").value.trim() || $("indoor-concern-input").value.trim(),
  };

  try {
    const res = await apiJson("/api/chat", {
      method: "POST",
      body: JSON.stringify({
        message: clean,
        history: state.chatHistory,
        context: contextPayload,
      }),
    });

    state.chatHistory.push({ role: "user", content: clean });
    state.chatHistory.push({ role: "assistant", content: res.reply });
    if (state.chatHistory.length > 12) {
      state.chatHistory = state.chatHistory.slice(-12);
    }

    const label = res.is_demo_ai
      ? `Ask VayuMithra • ${res.model}`
      : `Ask VayuMithra • Gemini (${res.model})`;
    appendChatMessage("assistant", res.reply, label);
  } catch (err) {
    errBox.textContent = err.message;
    errBox.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    btn.textContent = "Ask VayuMithra";
  }
}

// --------------------------------------------------------------------------
// First-Time Onboarding
// --------------------------------------------------------------------------
function openOnboardingModal() {
  $("onboarding-modal").classList.remove("hidden");
}

function closeOnboardingModal() {
  $("onboarding-modal").classList.add("hidden");
}

function setOnboardingDraftCity(city) {
  state.onboardingCityDraft = city;
  const pill = $("onboard-selected-city");
  pill.textContent = `Selected: ${[city.name, city.admin1, city.country].filter(Boolean).join(", ")}`;
  pill.classList.remove("hidden");
}

// --------------------------------------------------------------------------
// Initialization
// --------------------------------------------------------------------------
async function initApp() {
  // 4-tab navigation
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchSection(btn.dataset.section));
  });

  $("mobile-menu-btn").addEventListener("click", () => {
    const open = $("sidebar").classList.toggle("open");
    $("sidebar-backdrop").classList.toggle("open", open);
    $("mobile-menu-btn").setAttribute("aria-expanded", open ? "true" : "false");
  });
  $("sidebar-backdrop").addEventListener("click", closeMobileSidebar);

  // About modal
  $("open-about-btn").addEventListener("click", () => $("about-modal").classList.remove("hidden"));
  $("close-about-btn").addEventListener("click", () => $("about-modal").classList.add("hidden"));

  // Demo mode switch
  $("demo-mode-switch").addEventListener("change", (e) => setDemoMode(e.target.checked, true));
  $("exit-demo-btn").addEventListener("click", () => setDemoMode(false, true));

  // Today location & search
  $("toggle-location-search-btn").addEventListener("click", () => {
    $("location-picker-panel").classList.toggle("hidden");
  });
  $("city-search-form").addEventListener("submit", handleCitySearch);
  $("refresh-aq-btn").addEventListener("click", loadAirQuality);

  $("use-geo-btn").addEventListener("click", () => {
    requestBrowserLocation(
      (loc) => {
        selectCityAndLoad(loc);
        showToast(`Location set to ${loc.name}`);
      },
      (msg, isErr) => setAqStatus(msg, isErr ? "error" : "info")
    );
  });

  document.querySelectorAll(".quick-cities .chip-btn[data-lat]").forEach((chip) => {
    chip.addEventListener("click", () => {
      $("geocode-results").classList.add("hidden");
      selectCityAndLoad({
        name: chip.dataset.name,
        admin1: chip.dataset.admin || "",
        country: chip.dataset.country || "",
        latitude: Number(chip.dataset.lat),
        longitude: Number(chip.dataset.lon),
      });
    });
  });

  $("quick-demo-city-btn").addEventListener("click", () => {
    state.selectedCity = {
      name: "New Delhi",
      admin1: "Delhi",
      country: "India",
      latitude: 28.6139,
      longitude: 77.2090,
    };
    $("location-picker-panel").classList.add("hidden");
    setDemoMode(true, true);
  });

  // Chart metric toggle (US AQI vs PM2.5)
  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.chartMetric = btn.dataset.metric;
      if (state.airQuality?.hourly) {
        renderHourlyChart(state.airQuality.hourly, state.chartMetric);
      }
    });
  });

  // Today Plan form & Ask AI shortcut
  $("routine-form").addEventListener("submit", (e) => {
    e.preventDefault();
    generateDailyPlan(true);
  });
  $("ask-ai-routine-btn").addEventListener("click", () => {
    switchSection("ask");
    sendChatMessage("Based on my plan for today and current air quality, what is the most practical step I should prioritize?");
  });

  // Indoor Air form
  $("indoor-form").addEventListener("submit", (e) => {
    e.preventDefault();
    runIndoorAdvice(true);
  });

  // My Impact calculator & community scale
  $("calc-form").addEventListener("submit", runImpactCalculation);
  $("reset-factors-btn").addEventListener("click", () => {
    $("ef-car").value = DEFAULT_FACTORS.car;
    $("ef-bus").value = DEFAULT_FACTORS.bus;
    $("ef-metro").value = DEFAULT_FACTORS.metro;
    $("ef-two-wheeler").value = DEFAULT_FACTORS.two_wheeler;
    $("ef-cycling").value = DEFAULT_FACTORS.cycling;
    $("ef-walking").value = DEFAULT_FACTORS.walking;
    $("ef-combined").value = DEFAULT_FACTORS.combined_reduction_pct;
    runImpactCalculation();
  });
  $("community-scale-select").addEventListener("change", updateCommunityProjection);

  // Tracker
  document.querySelectorAll(".quick-action-btn").forEach((btn) => {
    btn.addEventListener("click", () => logTrackerAction(btn.dataset.type, ""));
  });
  $("tracker-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const type = $("tracker-action-type").value;
    const notes = $("tracker-notes").value.trim();
    await logTrackerAction(type, notes);
    $("tracker-notes").value = "";
  });

  // Ask VayuMithra Chat
  $("chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    sendChatMessage($("chat-input").value);
  });
  document.querySelectorAll(".prompt-chip").forEach((chip) => {
    chip.addEventListener("click", () => sendChatMessage(chip.textContent));
  });

  // Onboarding modal events
  $("onboard-search-btn").addEventListener("click", async () => {
    try {
      await searchGeocode($("onboard-city-input").value, $("onboard-geo-results"), setOnboardingDraftCity);
    } catch (err) {
      showToast(err.message);
    }
  });
  $("onboard-geo-btn").addEventListener("click", () => {
    requestBrowserLocation(setOnboardingDraftCity, (msg) => showToast(msg));
  });
  $("onboard-skip-btn").addEventListener("click", async () => {
    closeOnboardingModal();
    await apiJson("/api/preferences", {
      method: "POST",
      body: JSON.stringify({ onboarding_completed: true }),
    }).catch(() => {});
  });
  $("onboarding-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const lifestyle = $("onboard-lifestyle").value;
    const activity = $("onboard-activity").value;
    const transport = $("onboard-transport").value;
    const concern = $("onboard-concern").value.trim();

    $("routine-lifestyle").value = lifestyle;
    $("routine-activity").value = activity;
    $("routine-transport").value = transport;
    $("routine-concerns").value = concern;
    $("indoor-concern-input").value = concern;

    const prefPayload = {
      lifestyle,
      main_activity: activity,
      transport,
      indoor_concerns: concern,
      onboarding_completed: true,
    };
    if (state.onboardingCityDraft) {
      prefPayload.city_name = state.onboardingCityDraft.name;
      prefPayload.city_admin = state.onboardingCityDraft.admin1;
      prefPayload.city_country = state.onboardingCityDraft.country;
      prefPayload.latitude = state.onboardingCityDraft.latitude;
      prefPayload.longitude = state.onboardingCityDraft.longitude;
    }

    await apiJson("/api/preferences", {
      method: "POST",
      body: JSON.stringify(prefPayload),
    }).catch(() => {});

    closeOnboardingModal();
    if (state.onboardingCityDraft) {
      selectCityAndLoad(state.onboardingCityDraft);
    }
  });

  // Load saved status & preferences from backend
  try {
    const status = await apiJson("/api/status");
    state.geminiConfigured = Boolean(status.gemini_configured);
    state.geminiModel = status.gemini_model || "";
    $("sidebar-gemini-status").textContent = state.geminiConfigured ? "Connected" : "Fallback Mode";

    const prefs = status.preferences || {};
    state.completedPlanIds = prefs.completed_plan_ids || [];

    if (prefs.lifestyle) $("routine-lifestyle").value = prefs.lifestyle;
    if (prefs.main_activity) $("routine-activity").value = prefs.main_activity;
    if (prefs.transport) $("routine-transport").value = prefs.transport;
    if (prefs.duration_minutes) $("routine-duration").value = prefs.duration_minutes;
    if (prefs.indoor_concerns) {
      $("routine-concerns").value = prefs.indoor_concerns;
      $("indoor-concern-input").value = prefs.indoor_concerns;
    }
    if (prefs.home_type) $("indoor-home-type").value = prefs.home_type;
    if (prefs.cooking_method) $("indoor-cooking").value = prefs.cooking_method;
    if (prefs.has_purifier) $("indoor-purifier").value = prefs.has_purifier;
    if (prefs.ventilation_type) $("indoor-ventilation").value = prefs.ventilation_type;

    if (prefs.city_name && prefs.latitude != null && prefs.longitude != null) {
      state.selectedCity = {
        name: prefs.city_name,
        admin1: prefs.city_admin || "",
        country: prefs.city_country || "",
        latitude: Number(prefs.latitude),
        longitude: Number(prefs.longitude),
      };
      $("location-picker-panel").classList.add("hidden");
    }

    if (!prefs.onboarding_completed) {
      openOnboardingModal();
    }
  } catch (err) {
    $("sidebar-gemini-status").textContent = "Offline";
  }

  updateChatContextPills();
  runImpactCalculation();
  runIndoorAdvice(false);

  try {
    const trackerData = await apiJson("/api/tracker");
    renderTracker(trackerData);
  } catch (err) {
    // Non-fatal
  }

  if (state.selectedCity) {
    loadAirQuality();
  }
}

document.addEventListener("DOMContentLoaded", initApp);
