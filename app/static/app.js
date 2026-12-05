const fmtNumber = new Intl.NumberFormat("en-US", {
  maximumFractionDigits: 8
});

const ALLOWED_ACTIONS = new Set(["buy", "sell", "hold", "watch", "avoid"]);
const $ = (id) => document.getElementById(id);

let statusInFlight = false;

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

function signed(value, quoteAsset = "IDR") {
  const num = Number(value || 0);
  const className = num >= 0 ? "positive" : "negative";
  const locale = quoteAsset === "IDR" ? "id-ID" : "en-US";
  const digits = quoteAsset === "IDR" ? 0 : 4;
  const sign = num > 0 ? "+" : "";
  const formatted = new Intl.NumberFormat(locale, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits
  }).format(num);
  return `<span class="${className}">${sign}${escapeHtml(formatted)} ${escapeHtml(quoteAsset)}</span>`;
}

function reasonText(reasons) {
  if (Array.isArray(reasons)) {
    return reasons.slice(0, 2).join("; ");
  }
  return reasons || "";
}

async function post(path) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "X-Requested-With": "XMLHttpRequest" }
  });
  if (!response.ok) {
    throw new Error(`${path} failed: ${response.status}`);
  }
  return response.json();
}

async function loadStatus() {
  if (statusInFlight) {
    return;
  }
  statusInFlight = true;
  const error = $("error");
  try {
    const response = await fetch("/api/status");
    if (!response.ok) {
      throw new Error(`status failed: ${response.status}`);
    }
    const data = await response.json();
    render(data);
    error.textContent = data.bot.last_error ? `Last error: ${data.bot.last_error}` : "";
  } catch (err) {
    error.textContent = err.message;
  } finally {
    statusInFlight = false;
  }
}

function render(data) {
  const quoteAsset = data.config.quote_asset || "IDR";
  $("mode").textContent = String(data.bot.mode || "").toUpperCase();
  $("balance").textContent = money(data.account.balance_quote, quoteAsset);
  $("equity").textContent = money(data.account.equity_quote, quoteAsset);
  $("dailyPnl").innerHTML = signed(data.stats_today.pnl, quoteAsset);
  $("winRate").textContent = `${Number(data.stats_today.win_rate || 0).toFixed(1)}%`;
  $("botStatus").textContent = data.bot.running ? `${String(data.bot.exchange || "").toUpperCase()} RUNNING` : "STOPPED";
  $("startBtn").disabled = Boolean(data.bot.running);
  $("stopBtn").disabled = !data.bot.running;

  renderPositions(data.open_positions || [], quoteAsset);
  renderSignals(data.recent_signals || []);
  renderTrades(data.recent_trades || [], quoteAsset);
}

function renderPositions(positions, quoteAsset) {
  $("positionCount").textContent = String(positions.length);
  const body = $("positionsBody");
  if (!positions.length) {
    body.innerHTML = `<tr><td colspan="6" class="empty">Belum ada posisi aktif.</td></tr>`;
    return;
  }
  body.innerHTML = positions.map((position) => `
    <tr>
      <td><strong>${escapeHtml(position.symbol)}</strong></td>
      <td>${escapeHtml(fmtNumber.format(Number(position.quantity || 0)))}</td>
      <td>${escapeHtml(money(position.entry_price, quoteAsset))}</td>
      <td>${escapeHtml(money(position.last_price, quoteAsset))}</td>
      <td>${signed(position.unrealized_pnl, quoteAsset)}</td>
      <td class="muted">${escapeHtml(position.hold_reason || "-")}</td>
    </tr>
  `).join("");
}

function renderSignals(signals) {
  $("signalCount").textContent = String(signals.length);
  const list = $("signalsList");
  if (!signals.length) {
    list.innerHTML = `<div class="empty">Belum ada sinyal.</div>`;
    return;
  }
  list.innerHTML = signals.slice(0, 30).map((signal) => {
    const rawAction = String(signal.action || "").toLowerCase();
    const safeAction = ALLOWED_ACTIONS.has(rawAction) ? rawAction : "watch";
    return `
      <article class="feed-item">
        <div class="feed-top">
          <span class="feed-symbol">${escapeHtml(signal.symbol)}</span>
          <span class="tag ${safeAction}">${escapeHtml(safeAction)}</span>
        </div>
        <div>Score ${escapeHtml(Number(signal.score || 0).toFixed(2))}</div>
        <div class="muted">${escapeHtml(reasonText(signal.reasons))}</div>
      </article>
    `;
  }).join("");
}

function renderTrades(trades, quoteAsset) {
  $("tradeCount").textContent = String(trades.length);
  const body = $("tradesBody");
  if (!trades.length) {
    body.innerHTML = `<tr><td colspan="7" class="empty">Belum ada trade.</td></tr>`;
    return;
  }
  body.innerHTML = trades.map((trade) => `
    <tr>
      <td>${escapeHtml(new Date(trade.created_at).toLocaleString())}</td>
      <td><strong>${escapeHtml(trade.symbol)}</strong></td>
      <td>${escapeHtml(String(trade.side || "").toUpperCase())}</td>
      <td>${escapeHtml(money(trade.price, quoteAsset))}</td>
      <td>${escapeHtml(money(trade.notional, quoteAsset))}</td>
      <td>${signed(trade.pnl, quoteAsset)}</td>
      <td class="muted">${escapeHtml(trade.reason || "")}</td>
    </tr>
  `).join("");
}

$("startBtn").addEventListener("click", async () => {
  $("error").textContent = "";
  try {
    await post("/api/bot/start");
    await loadStatus();
  } catch (err) {
    $("error").textContent = err.message;
  }
});

$("stopBtn").addEventListener("click", async () => {
  $("error").textContent = "";
  try {
    await post("/api/bot/stop");
    await loadStatus();
  } catch (err) {
    $("error").textContent = err.message;
  }
});

loadStatus();
setInterval(loadStatus, 3000);
