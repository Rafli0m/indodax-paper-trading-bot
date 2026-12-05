const fmtNumber = new Intl.NumberFormat("en-US", {
  maximumFractionDigits: 8
});

const ALLOWED_ACTIONS = new Set(["buy", "sell", "hold", "watch", "avoid"]);
const COIN_PALETTE = [
  "coin-emerald",
  "coin-cyan",
  "coin-amber",
  "coin-violet",
  "coin-rose",
  "coin-blue",
  "coin-teal",
  "coin-orange"
];
const DONUT_CIRCUMFERENCE = 2 * Math.PI * 17; // r = 17 -> ~106.81
const MAX_EQUITY_POINTS = 36;

const $ = (id) => document.getElementById(id);

const uiState = {
  signalFilter: "all",
  tradeSideFilter: "all",
  tradeSearch: "",
  lastData: null,
  equitySeries: [],
  inFlight: false
};

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function money(value, quoteAsset = "IDR") {
  const num = Number(value || 0);
  const abs = Math.abs(num);
  const currency = quoteAsset === "IDR" ? "IDR" : "USD";
  const locale = quoteAsset === "IDR" ? "id-ID" : "en-US";
  let digits = 3;
  if (quoteAsset === "IDR") {
    if (abs > 0 && abs < 1) {
      digits = 6;
    } else if (abs > 0 && abs < 100) {
      digits = 2;
    } else {
      digits = 0;
    }
  } else if (abs > 0 && abs < 1) {
    digits = 6;
  }
  return new Intl.NumberFormat(locale, {
    style: "currency",
    currency,
    maximumFractionDigits: digits
  }).format(num);
}

function formatSignedNumber(value, quoteAsset = "IDR") {
  const num = Number(value || 0);
  const locale = quoteAsset === "IDR" ? "id-ID" : "en-US";
  const digits = quoteAsset === "IDR" ? 0 : 4;
  const sign = num > 0 ? "+" : "";
  const formatted = new Intl.NumberFormat(locale, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits
  }).format(num);
  return `${sign}${formatted} ${quoteAsset}`;
}

function signed(value, quoteAsset = "IDR") {
  const num = Number(value || 0);
  const className = num >= 0 ? "positive" : "negative";
  return `<span class="${className} mono">${escapeHtml(formatSignedNumber(num, quoteAsset))}</span>`;
}

function baseTicker(symbol, quoteAsset = "IDR") {
  const clean = String(symbol || "").toUpperCase();
  if (quoteAsset && clean.endsWith(quoteAsset) && clean.length > quoteAsset.length) {
    return clean.slice(0, -quoteAsset.length);
  }
  return clean || "?";
}

function coinPaletteClass(base) {
  let hash = 0;
  for (let i = 0; i < base.length; i += 1) {
    hash = (hash * 31 + base.charCodeAt(i)) >>> 0;
  }
  return COIN_PALETTE[hash % COIN_PALETTE.length];
}

function coinAvatarHtml(symbol, quoteAsset = "IDR", small = false) {
  const base = baseTicker(symbol, quoteAsset);
  const badgeText = base.slice(0, 4);
  const cls = coinPaletteClass(base);
  const sizeCls = small ? "coin-avatar coin-avatar-sm" : "coin-avatar";
  return `<span class="${sizeCls} ${cls}" aria-hidden="true">${escapeHtml(badgeText)}</span>`;
}

function timeAgo(isoString) {
  if (!isoString) {
    return "-";
  }
  const ts = Date.parse(isoString);
  if (Number.isNaN(ts)) {
    return "-";
  }
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 60) {
    return `${diffSec}s lalu`;
  }
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) {
    return `${diffMin}m lalu`;
  }
  const diffHour = Math.floor(diffMin / 60);
  if (diffHour < 24) {
    return `${diffHour}j ${diffMin % 60}m lalu`;
  }
  return `${Math.floor(diffHour / 24)}h lalu`;
}

function reasonText(reasons) {
  if (Array.isArray(reasons)) {
    return reasons.slice(0, 2).join("; ");
  }
  return reasons || "";
}

function setErrorBanner(message) {
  const banner = $("errorBanner");
  const text = $("errorText");
  if (!message) {
    banner.classList.add("hidden");
    text.textContent = "";
    return;
  }
  text.textContent = message;
  banner.classList.remove("hidden");
}

async function post(path) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "X-Requested-With": "XMLHttpRequest" }
  });
  if (!response.ok) {
    throw new Error(`${path} failed (${response.status})`);
  }
  return response.json();
}

async function loadStatus(manual = false) {
  if (uiState.inFlight) {
    return;
  }
  uiState.inFlight = true;
  const refreshBtn = $("refreshBtn");
  if (manual && refreshBtn) {
    refreshBtn.classList.add("spinning");
  }
  try {
    const response = await fetch("/api/status");
    if (!response.ok) {
      throw new Error(`Gagal memuat status (${response.status})`);
    }
    const data = await response.json();
    uiState.lastData = data;
    recordEquityPoint(Number(data.account.equity_quote || 0));
    render(data);
    setErrorBanner(data.bot.last_error ? `Last error: ${data.bot.last_error}` : "");
    $("lastSync").textContent = new Date().toLocaleTimeString("id-ID", { hour12: false });
  } catch (err) {
    setErrorBanner(err.message);
  } finally {
    uiState.inFlight = false;
    if (refreshBtn) {
      refreshBtn.classList.remove("spinning");
    }
  }
}

function recordEquityPoint(equity) {
  if (!Number.isFinite(equity) || equity <= 0) {
    return;
  }
  uiState.equitySeries.push(equity);
  if (uiState.equitySeries.length > MAX_EQUITY_POINTS) {
    uiState.equitySeries.shift();
  }
}

function render(data) {
  const cfg = data.config || {};
  const quoteAsset = cfg.quote_asset || "IDR";
  const account = data.account || {};
  const bot = data.bot || {};
  const stats = data.stats_today || {};
  const positions = data.open_positions || [];
  const trades = data.recent_trades || [];
  const signals = data.recent_signals || [];

  const balance = Number(account.balance_quote || 0);
  const equity = Number(account.equity_quote || 0);
  const unrealized = Number(account.unrealized_pnl || 0);
  const realizedTotal = Number(account.realized_pnl || 0);
  const exposure = Math.max(0, equity - balance);
  const exposurePct = equity > 0 ? (exposure / equity) * 100 : 0;
  const cashPct = equity > 0 ? Math.max(0, Math.min(100, (balance / equity) * 100)) : 100;
  const maxExpPct = Number(cfg.max_total_exposure_percent || 35);
  const minCashPct = Number(cfg.min_available_cash_percent || 20);

  // Topbar badges & live status
  $("modeBadge").textContent = String(bot.mode || "paper").toUpperCase();
  $("exchangeBadge").textContent = String(bot.exchange || "indodax").toUpperCase();
  const isRunning = Boolean(bot.running);
  $("liveDot").className = `live-dot ${isRunning ? "running" : "stopped"}`;
  $("liveLabel").textContent = isRunning ? "LIVE SCAN" : "STOPPED";
  $("startBtn").disabled = isRunning;
  $("stopBtn").disabled = !isRunning;

  // Hero portfolio section
  $("heroEquity").textContent = money(equity, quoteAsset);
  const unrealBadge = $("heroUnrealizedBadge");
  unrealBadge.textContent = `${formatSignedNumber(unrealized, quoteAsset)} unrealized`;
  unrealBadge.className = `delta-pill ${unrealized > 0 ? "positive" : unrealized < 0 ? "negative" : "neutral"}`;
  $("heroRealized").innerHTML = signed(realizedTotal, quoteAsset);
  $("lastCycle").textContent = bot.last_cycle_at ? timeAgo(bot.last_cycle_at) : "Belum berjalan";
  $("scanInterval").textContent = `${Number(bot.scan_interval_seconds || 15)} detik`;

  // Allocation SVG bar (strict CSP-safe SVG attributes, left-to-right exposure -> cash)
  const expWidth = Math.round(Math.max(0, Math.min(100, exposurePct)) * 10);
  const cashWidth = Math.max(0, 1000 - expWidth);
  const limitX = Math.round(Math.max(0, Math.min(100, maxExpPct)) * 10);
  $("allocExpBar").setAttribute("x", "0");
  $("allocExpBar").setAttribute("width", String(expWidth));
  $("allocCashBar").setAttribute("x", String(expWidth));
  $("allocCashBar").setAttribute("width", String(cashWidth));
  $("allocLimitMark").setAttribute("x1", String(limitX));
  $("allocLimitMark").setAttribute("x2", String(limitX));
  $("maxExpLabel").textContent = `${maxExpPct.toFixed(0)}%`;
  $("allocationSummary").textContent = `Cash ${cashPct.toFixed(1)}% · Exposure ${exposurePct.toFixed(1)}%`;

  renderSparkline(quoteAsset, unrealized);

  // KPI cards
  $("balance").textContent = money(balance, quoteAsset);
  $("balanceMeta").textContent = `${cashPct.toFixed(1)}% equity · reserve min ${minCashPct}%`;

  $("unrealizedPnl").innerHTML = signed(unrealized, quoteAsset);
  $("unrealizedMeta").textContent = positions.length
    ? `${positions.length} posisi terbuka (net fee/slip)`
    : "Tidak ada posisi aktif";

  $("dailyPnl").innerHTML = signed(stats.pnl || 0, quoteAsset);
  $("dailyPnlMeta").textContent = `${Number(stats.trades || 0)} exit · ${cfg.daily_timezone || "Asia/Jakarta"}`;

  const winRate = Math.max(0, Math.min(100, Number(stats.win_rate || 0)));
  $("winRate").textContent = `${winRate.toFixed(1)}%`;
  $("winRateMeta").textContent = `${Number(stats.wins || 0)} win / ${Number(stats.trades || 0)} trade`;
  const offset = DONUT_CIRCUMFERENCE * (1 - winRate / 100);
  $("winRateArc").setAttribute("stroke-dasharray", DONUT_CIRCUMFERENCE.toFixed(2));
  $("winRateArc").setAttribute("stroke-dashoffset", offset.toFixed(2));

  $("slotUsage").textContent = `${positions.length} / ${Number(cfg.max_open_positions || 4)}`;
  $("exposureMeta").textContent = `Exposure ${exposurePct.toFixed(1)}% / ${maxExpPct}%`;

  $("botStatus").textContent = isRunning ? "RUNNING" : "STOPPED";
  $("engineMeta").textContent = `${String(bot.exchange || "indodax").toUpperCase()} · ${String(bot.mode || "paper").toUpperCase()}`;

  renderGuardrails(cfg);
  renderPositions(positions, quoteAsset, cfg);
  renderSignals(signals, quoteAsset);
  renderTrades(trades, quoteAsset);
  $("footerTz").textContent = `Timezone: ${cfg.daily_timezone || "Asia/Jakarta"}`;
}

function renderSparkline(quoteAsset, unrealized) {
  const svg = $("sparkSvg");
  const points = uiState.equitySeries.length >= 2
    ? uiState.equitySeries
    : uiState.equitySeries.length === 1
      ? [uiState.equitySeries[0], uiState.equitySeries[0]]
      : [];

  if (!points.length) {
    svg.innerHTML = "";
    $("sparkMin").textContent = "Low: -";
    $("sparkMax").textContent = "High: -";
    $("sparkRange").textContent = "-";
    return;
  }

  const min = Math.min(...points);
  const max = Math.max(...points);
  const span = max - min;
  const width = 320;
  const height = 108;
  const padX = 8;
  const padY = 14;
  const innerW = width - padX * 2;
  const innerH = height - padY * 2;

  const coords = points.map((val, idx) => {
    const x = padX + (points.length === 1 ? innerW : (idx / (points.length - 1)) * innerW);
    const ratio = span > 0 ? (val - min) / span : 0.5;
    const y = padY + innerH - ratio * innerH;
    return [x, y];
  });

  const linePath = coords.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)} ${y.toFixed(1)}`).join(" ");
  const last = coords[coords.length - 1];
  const first = coords[0];
  const areaPath = `${linePath} L${last[0].toFixed(1)} ${height} L${first[0].toFixed(1)} ${height} Z`;
  const delta = points[points.length - 1] - points[0];
  const tone = (delta !== 0 ? delta : unrealized) >= 0 ? "positive" : "negative";

  svg.innerHTML = `
    <line x1="0" y1="27" x2="320" y2="27" class="spark-grid-line"></line>
    <line x1="0" y1="54" x2="320" y2="54" class="spark-grid-line"></line>
    <line x1="0" y1="81" x2="320" y2="81" class="spark-grid-line"></line>
    <path d="${areaPath}" class="spark-area ${tone}"></path>
    <path d="${linePath}" class="spark-line ${tone}"></path>
    <circle cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="4.5" class="spark-dot ${tone}"></circle>
  `;

  $("sparkMin").textContent = `Low: ${money(min, quoteAsset)}`;
  $("sparkMax").textContent = `High: ${money(max, quoteAsset)}`;
  $("sparkRange").textContent = `${points.length} pts`;
}

function renderGuardrails(cfg) {
  const items = [
    ["Net TP", `+${Number(cfg.take_profit_net_percent ?? 1.2).toFixed(2)}%`],
    ["Trailing", `+${Number(cfg.trailing_activation_net_percent ?? 0.45).toFixed(2)}% / -${Number(cfg.trailing_net_giveback_percent ?? 0.2).toFixed(2)}%`],
    ["Hard SL", `-${Number(cfg.hard_stop_loss_net_percent ?? 1.0).toFixed(2)}%`],
    ["Max DD", `-${Number(cfg.hold_max_drawdown_net_percent ?? 1.8).toFixed(2)}%`],
    ["Time Stop", `${Number(cfg.max_hold_minutes ?? 60)}m`],
    ["Max Corr", Number(cfg.max_entry_correlation ?? 0.7).toFixed(2)],
    ["Max Impact", `${Number(cfg.max_market_impact_percent ?? 0.3).toFixed(2)}%`],
    ["Daily Cap", `-${Number(cfg.daily_max_loss_percent ?? 3.0).toFixed(1)}%`]
  ];
  $("guardrailsList").innerHTML = items
    .map(([label, val]) => `<span class="guard-chip">${escapeHtml(label)} <b>${escapeHtml(val)}</b></span>`)
    .join("");
}

function renderPositions(positions, quoteAsset, cfg) {
  $("positionCount").textContent = String(positions.length);
  const emptyWrap = $("positionsEmpty");
  const tableWrap = $("positionsTableWrap");
  const body = $("positionsBody");

  if (!positions.length) {
    emptyWrap.classList.remove("hidden");
    tableWrap.classList.add("hidden");
    body.innerHTML = "";
    return;
  }

  emptyWrap.classList.add("hidden");
  tableWrap.classList.remove("hidden");

  const tp = Math.max(0.1, Number(cfg.take_profit_net_percent || 1.2));
  const sl = Math.max(0.1, Number(cfg.hard_stop_loss_net_percent || 1.0));

  body.innerHTML = positions.map((pos) => {
    const entryNotional = Number(pos.entry_notional || 0);
    const unreal = Number(pos.unrealized_pnl || 0);
    const pnlPct = entryNotional > 0 ? (unreal / entryNotional) * 100 : 0;
    const isPos = pnlPct >= 0;
    const zeroX = 50;
    const barLen = isPos
      ? Math.min(50, (pnlPct / tp) * 50)
      : Math.min(50, (Math.abs(pnlPct) / sl) * 50);
    const barX = isPos ? zeroX : zeroX - barLen;
    const barClass = isPos ? "target-fill-pos" : "target-fill-neg";

    return `
      <tr>
        <td>
          <div class="coin-cell">
            ${coinAvatarHtml(pos.symbol, quoteAsset)}
            <div>
              <span class="coin-symbol">${escapeHtml(pos.symbol)}</span>
              <span class="cell-sub">Open ${escapeHtml(timeAgo(pos.opened_at))}</span>
            </div>
          </div>
        </td>
        <td class="mono">
          <span class="cell-primary">${escapeHtml(fmtNumber.format(Number(pos.quantity || 0)))}</span>
          <span class="cell-sub">${escapeHtml(money(entryNotional, quoteAsset))}</span>
        </td>
        <td class="mono">
          <span class="cell-primary">${escapeHtml(money(pos.last_price, quoteAsset))}</span>
          <span class="cell-sub">Entry ${escapeHtml(money(pos.entry_price, quoteAsset))}</span>
        </td>
        <td>
          <div class="pos-pnl-stack">
            <div class="pos-pnl-top">
              ${signed(unreal, quoteAsset)}
              <span class="pct-tag ${isPos ? "positive" : "negative"}">${isPos ? "+" : ""}${escapeHtml(pnlPct.toFixed(2))}%</span>
            </div>
            <svg class="target-svg" viewBox="0 0 100 7" preserveAspectRatio="none" aria-hidden="true">
              <rect x="0" y="1" width="100" height="5" rx="2.5" class="target-track"></rect>
              <rect x="${barX.toFixed(1)}" y="1" width="${barLen.toFixed(1)}" height="5" rx="2.5" class="${barClass}"></rect>
              <line x1="50" y1="0" x2="50" y2="7" class="target-zero"></line>
            </svg>
          </div>
        </td>
        <td>
          <span class="reason-pill">${escapeHtml(pos.hold_reason || "-")}</span>
        </td>
      </tr>
    `;
  }).join("");
}

function signalMetricChips(metrics) {
  if (!metrics || typeof metrics !== "object") {
    return "";
  }
  const chips = [];
  if (typeof metrics.spread_percent === "number" && metrics.spread_percent < 100) {
    chips.push(`Spread ${metrics.spread_percent.toFixed(2)}%`);
  }
  if (typeof metrics.order_book_imbalance === "number") {
    const sign = metrics.order_book_imbalance > 0 ? "+" : "";
    chips.push(`Imb ${sign}${metrics.order_book_imbalance.toFixed(2)}`);
  }
  if (typeof metrics.short_momentum_percent === "number") {
    const sign = metrics.short_momentum_percent > 0 ? "+" : "";
    chips.push(`Mom ${sign}${metrics.short_momentum_percent.toFixed(2)}%`);
  }
  if (typeof metrics.net_pnl_percent === "number") {
    const sign = metrics.net_pnl_percent > 0 ? "+" : "";
    chips.push(`Net ${sign}${metrics.net_pnl_percent.toFixed(2)}%`);
  }
  if (!chips.length) {
    return "";
  }
  return `<div class="metric-chips">${chips.slice(0, 4).map((c) => `<span class="m-chip">${escapeHtml(c)}</span>`).join("")}</div>`;
}

function renderSignals(signals, quoteAsset) {
  const filtered = uiState.signalFilter === "all"
    ? signals
    : signals.filter((s) => String(s.action || "").toLowerCase() === uiState.signalFilter);

  $("signalCount").textContent = String(filtered.length);
  const list = $("signalsList");
  if (!filtered.length) {
    list.innerHTML = `<div class="empty">Tidak ada sinyal untuk filter ini.</div>`;
    return;
  }

  list.innerHTML = filtered.slice(0, 30).map((signal) => {
    const rawAction = String(signal.action || "").toLowerCase();
    const safeAction = ALLOWED_ACTIONS.has(rawAction) ? rawAction : "watch";
    const score = Math.max(0, Math.min(100, Number(signal.score || 0)));
    const scoreClass = score >= 70 ? "score-high" : score >= 45 ? "score-mid" : "score-low";

    return `
      <article class="feed-item">
        <div class="feed-top">
          <div class="feed-pair">
            ${coinAvatarHtml(signal.symbol, quoteAsset, true)}
            <div>
              <span class="feed-symbol">${escapeHtml(signal.symbol)}</span>
              <span class="feed-time">${escapeHtml(timeAgo(signal.created_at))}</span>
            </div>
          </div>
          <span class="tag ${safeAction}">${escapeHtml(safeAction)}</span>
        </div>
        <div class="score-row">
          <svg class="score-svg" viewBox="0 0 100 7" preserveAspectRatio="none" aria-hidden="true">
            <rect x="0" y="1" width="100" height="5" rx="2.5" class="score-track"></rect>
            <rect x="0" y="1" width="${score.toFixed(1)}" height="5" rx="2.5" class="${scoreClass}"></rect>
          </svg>
          <span class="score-val">${escapeHtml(score.toFixed(1))} / 100</span>
        </div>
        ${signalMetricChips(signal.metrics)}
        <div class="feed-reason">${escapeHtml(reasonText(signal.reasons))}</div>
      </article>
    `;
  }).join("");
}

function renderTrades(trades, quoteAsset) {
  const query = uiState.tradeSearch.trim().toUpperCase();
  const filtered = trades.filter((trade) => {
    if (uiState.tradeSideFilter !== "all" && String(trade.side || "").toLowerCase() !== uiState.tradeSideFilter) {
      return false;
    }
    if (query && !String(trade.symbol || "").toUpperCase().includes(query)) {
      return false;
    }
    return true;
  });

  $("tradeCount").textContent = String(filtered.length);
  const body = $("tradesBody");
  if (!filtered.length) {
    body.innerHTML = `<tr><td colspan="9" class="empty">Belum ada eksekusi trade yang cocok.</td></tr>`;
    return;
  }

  body.innerHTML = filtered.map((trade) => {
    const side = String(trade.side || "").toLowerCase() === "sell" ? "sell" : "buy";
    return `
      <tr>
        <td class="mono">${escapeHtml(new Date(trade.created_at).toLocaleString("id-ID"))}</td>
        <td>
          <div class="coin-cell">
            ${coinAvatarHtml(trade.symbol, quoteAsset, true)}
            <span class="coin-symbol">${escapeHtml(trade.symbol)}</span>
          </div>
        </td>
        <td><span class="tag ${side}">${escapeHtml(side.toUpperCase())}</span></td>
        <td class="mono">${escapeHtml(money(trade.price, quoteAsset))}</td>
        <td class="mono">${escapeHtml(fmtNumber.format(Number(trade.quantity || 0)))}</td>
        <td class="mono">${escapeHtml(money(trade.notional, quoteAsset))}</td>
        <td class="mono muted">${escapeHtml(money(trade.fee || 0, quoteAsset))}</td>
        <td>${side === "sell" ? signed(trade.pnl, quoteAsset) : `<span class="muted mono">-</span>`}</td>
        <td class="muted">${escapeHtml(trade.reason || "")}</td>
      </tr>
    `;
  }).join("");
}

function applyTheme(theme) {
  const next = theme === "light" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  try {
    localStorage.setItem("bot_theme", next);
  } catch {
    // Ignore storage quota / privacy errors
  }
  const iconUse = $("themeIcon")?.querySelector("use");
  if (iconUse) {
    iconUse.setAttribute(
      "href",
      next === "dark" ? "/static/assets/icons.svg#icon-sun" : "/static/assets/icons.svg#icon-moon"
    );
  }
}

function initInteractions() {
  let savedTheme = "dark";
  try {
    savedTheme = localStorage.getItem("bot_theme") || "dark";
  } catch {
    savedTheme = "dark";
  }
  applyTheme(savedTheme);

  $("themeBtn").addEventListener("click", () => {
    const current = document.documentElement.getAttribute("data-theme") || "dark";
    applyTheme(current === "dark" ? "light" : "dark");
  });

  $("refreshBtn").addEventListener("click", () => {
    loadStatus(true);
  });

  $("startBtn").addEventListener("click", async () => {
    setErrorBanner("");
    try {
      await post("/api/bot/start");
      await loadStatus(true);
    } catch (err) {
      setErrorBanner(err.message);
    }
  });

  $("stopBtn").addEventListener("click", async () => {
    setErrorBanner("");
    try {
      await post("/api/bot/stop");
      await loadStatus(true);
    } catch (err) {
      setErrorBanner(err.message);
    }
  });

  $("signalFilters").addEventListener("click", (event) => {
    const btn = event.target.closest("[data-signal-filter]");
    if (!btn) {
      return;
    }
    uiState.signalFilter = btn.getAttribute("data-signal-filter") || "all";
    $("signalFilters").querySelectorAll(".filter-chip").forEach((el) => {
      el.classList.toggle("active", el === btn);
    });
    if (uiState.lastData) {
      renderSignals(uiState.lastData.recent_signals || [], uiState.lastData.config?.quote_asset || "IDR");
    }
  });

  $("tradeSideFilters").addEventListener("click", (event) => {
    const btn = event.target.closest("[data-side-filter]");
    if (!btn) {
      return;
    }
    uiState.tradeSideFilter = btn.getAttribute("data-side-filter") || "all";
    $("tradeSideFilters").querySelectorAll(".seg-btn").forEach((el) => {
      el.classList.toggle("active", el === btn);
    });
    if (uiState.lastData) {
      renderTrades(uiState.lastData.recent_trades || [], uiState.lastData.config?.quote_asset || "IDR");
    }
  });

  $("tradeSearch").addEventListener("input", (event) => {
    uiState.tradeSearch = event.target.value || "";
    if (uiState.lastData) {
      renderTrades(uiState.lastData.recent_trades || [], uiState.lastData.config?.quote_asset || "IDR");
    }
  });
}

initInteractions();
loadStatus();
setInterval(() => loadStatus(false), 3000);
