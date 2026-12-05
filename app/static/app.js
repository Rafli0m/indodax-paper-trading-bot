const fmtNumber = new Intl.NumberFormat("en-US", {
  maximumFractionDigits: 8
});

const $ = (id) => document.getElementById(id);

function money(value, quoteAsset = "IDR") {
  const currency = quoteAsset === "IDR" ? "IDR" : "USD";
  const locale = quoteAsset === "IDR" ? "id-ID" : "en-US";
  const digits = quoteAsset === "IDR" ? 0 : 3;
  return new Intl.NumberFormat(locale, {
    style: "currency",
    currency,
    maximumFractionDigits: digits
  }).format(Number(value || 0));
}

function signed(value, suffix = "") {
  const num = Number(value || 0);
  const className = num >= 0 ? "positive" : "negative";
  const digits = suffix.includes("IDR") ? 0 : 4;
  return `<span class="${className}">${num.toFixed(digits)}${suffix}</span>`;
}

function reasonText(reasons) {
  if (Array.isArray(reasons)) {
    return reasons.slice(0, 2).join("; ");
  }
  return reasons || "";
}

async function post(path) {
  const response = await fetch(path, { method: "POST" });
  if (!response.ok) {
    throw new Error(`${path} failed: ${response.status}`);
  }
  return response.json();
}

async function loadStatus() {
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
  }
}

function render(data) {
  const quoteAsset = data.config.quote_asset || "IDR";
  $("mode").textContent = data.bot.mode.toUpperCase();
  $("balance").textContent = money(data.account.balance_quote, quoteAsset);
  $("equity").textContent = money(data.account.equity_quote, quoteAsset);
  $("dailyPnl").innerHTML = signed(data.stats_today.pnl, ` ${quoteAsset}`);
  $("winRate").textContent = `${Number(data.stats_today.win_rate || 0).toFixed(1)}%`;
  $("botStatus").textContent = data.bot.running ? `${data.bot.exchange.toUpperCase()} RUNNING` : "STOPPED";
  $("startBtn").disabled = data.bot.running;
  $("stopBtn").disabled = !data.bot.running;

  renderPositions(data.open_positions || [], quoteAsset);
  renderSignals(data.recent_signals || []);
  renderTrades(data.recent_trades || [], quoteAsset);
}

function renderPositions(positions, quoteAsset) {
  $("positionCount").textContent = positions.length;
  const body = $("positionsBody");
  if (!positions.length) {
    body.innerHTML = `<tr><td colspan="6" class="empty">Belum ada posisi aktif.</td></tr>`;
    return;
  }
  body.innerHTML = positions.map((position) => `
    <tr>
      <td><strong>${position.symbol}</strong></td>
      <td>${fmtNumber.format(position.quantity)}</td>
      <td>${money(position.entry_price, quoteAsset)}</td>
      <td>${money(position.last_price, quoteAsset)}</td>
      <td>${signed(position.unrealized_pnl, ` ${quoteAsset}`)}</td>
      <td class="muted">${position.hold_reason || "-"}</td>
    </tr>
  `).join("");
}

function renderSignals(signals) {
  $("signalCount").textContent = signals.length;
  const list = $("signalsList");
  if (!signals.length) {
    list.innerHTML = `<div class="empty">Belum ada sinyal.</div>`;
    return;
  }
  list.innerHTML = signals.slice(0, 30).map((signal) => `
    <article class="feed-item">
      <div class="feed-top">
        <span class="feed-symbol">${signal.symbol}</span>
        <span class="tag ${signal.action}">${signal.action}</span>
      </div>
      <div>Score ${Number(signal.score || 0).toFixed(2)}</div>
      <div class="muted">${reasonText(signal.reasons)}</div>
    </article>
  `).join("");
}

function renderTrades(trades, quoteAsset) {
  $("tradeCount").textContent = trades.length;
  const body = $("tradesBody");
  if (!trades.length) {
    body.innerHTML = `<tr><td colspan="7" class="empty">Belum ada trade.</td></tr>`;
    return;
  }
  body.innerHTML = trades.map((trade) => `
    <tr>
      <td>${new Date(trade.created_at).toLocaleString()}</td>
      <td><strong>${trade.symbol}</strong></td>
      <td>${trade.side.toUpperCase()}</td>
      <td>${money(trade.price, quoteAsset)}</td>
      <td>${money(trade.notional, quoteAsset)}</td>
      <td>${signed(trade.pnl, ` ${quoteAsset}`)}</td>
      <td class="muted">${trade.reason}</td>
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
