// MockTrading frontend logic
const $ = (id) => document.getElementById(id);

let selectedSymbol = null;
let selectedPrice = null;

const fmtMoney = (n) =>
  n == null ? "—" : "$" + Number(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

const fmtQty = (n) => Number(n).toLocaleString("en-US", { maximumFractionDigits: 6 });

async function api(path, opts) {
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

// ---------------------------------------------------------------- portfolio

async function refreshPortfolio() {
  try {
    const pf = await api("/api/portfolio");
    $("statTotal").textContent = fmtMoney(pf.total_value);
    $("statCash").textContent = fmtMoney(pf.cash);
    $("statInvested").textContent = fmtMoney(pf.invested_value);

    const pnlEl = $("statPnl");
    const sign = pf.total_pnl >= 0 ? "+" : "";
    pnlEl.textContent = `${sign}${fmtMoney(pf.total_pnl)} (${sign}${pf.total_pnl_pct}%)`;
    pnlEl.className = pf.total_pnl >= 0 ? "pos-text" : "neg-text";

    const tbody = $("positionsTable").querySelector("tbody");
    tbody.innerHTML = "";
    $("noPositions").classList.toggle("hidden", pf.positions.length > 0);

    for (const p of pf.positions) {
      const tr = document.createElement("tr");
      const pnlClass = p.unrealized_pnl == null ? "" : p.unrealized_pnl >= 0 ? "pos" : "neg";
      const sign2 = p.unrealized_pnl != null && p.unrealized_pnl >= 0 ? "+" : "";
      tr.innerHTML = `
        <td><strong>${p.symbol}</strong></td>
        <td>${fmtQty(p.qty)}</td>
        <td>${fmtMoney(p.avg_cost)}</td>
        <td>${fmtMoney(p.price)}</td>
        <td>${fmtMoney(p.value)}</td>
        <td class="${pnlClass}">${p.unrealized_pnl == null ? "—" : `${sign2}${fmtMoney(p.unrealized_pnl)} (${sign2}${p.unrealized_pnl_pct}%)`}</td>
        <td><button class="sell-mini" data-sym="${p.symbol}" data-qty="${p.qty}">Sell</button></td>`;
      tbody.appendChild(tr);
    }
    tbody.querySelectorAll(".sell-mini").forEach((btn) => {
      btn.onclick = () => {
        selectSymbol(btn.dataset.sym, null);
        $("qtyInput").value = btn.dataset.qty;
        window.scrollTo({ top: 0, behavior: "smooth" });
      };
    });
  } catch (e) {
    console.error(e);
  }
}

async function refreshHistory() {
  try {
    const { history } = await api("/api/history");
    const ul = $("historyList");
    ul.innerHTML = "";
    $("noHistory").classList.toggle("hidden", history.length > 0);
    for (const t of history.slice(0, 50)) {
      const li = document.createElement("li");
      const when = new Date(t.time * 1000).toLocaleString();
      const pnl = t.realized_pnl != null
        ? ` · realized <span class="${t.realized_pnl >= 0 ? "pos-text" : "neg-text"}">${t.realized_pnl >= 0 ? "+" : ""}${fmtMoney(t.realized_pnl)}</span>`
        : "";
      li.innerHTML = `
        <span class="tag ${t.action}">${t.action}</span>
        <span><strong>${fmtQty(t.qty)} ${t.symbol}</strong> @ ${fmtMoney(t.price)} = ${fmtMoney(t.total)}${pnl}</span>
        <span class="when">${when}</span>`;
      ul.appendChild(li);
    }
  } catch (e) {
    console.error(e);
  }
}

// ---------------------------------------------------------------- search

let searchTimer = null;
$("searchInput").addEventListener("input", () => {
  clearTimeout(searchTimer);
  const q = $("searchInput").value.trim();
  if (!q) { $("searchResults").classList.add("hidden"); return; }
  searchTimer = setTimeout(async () => {
    try {
      const { results } = await api("/api/search?q=" + encodeURIComponent(q));
      const ul = $("searchResults");
      ul.innerHTML = "";
      if (!results.length) { ul.classList.add("hidden"); return; }
      for (const r of results) {
        const li = document.createElement("li");
        li.innerHTML = `<span class="sym">${r.symbol}</span>
          <span>${r.name}</span>
          <span class="meta">${r.exchange || ""} ${r.type ? "· " + r.type : ""}</span>`;
        li.onclick = () => selectSymbol(r.symbol, r.name);
        ul.appendChild(li);
      }
      ul.classList.remove("hidden");
    } catch (e) { console.error(e); }
  }, 250);
});

document.addEventListener("click", (e) => {
  if (!e.target.closest(".search-row")) $("searchResults").classList.add("hidden");
});

async function selectSymbol(symbol, name) {
  selectedSymbol = symbol;
  selectedPrice = null;
  $("searchInput").value = symbol;
  $("searchResults").classList.add("hidden");
  const el = $("selectedQuote");
  el.classList.remove("hidden");
  el.innerHTML = `Loading price for <strong>${symbol}</strong>…`;
  try {
    const { quotes } = await api("/api/quote?symbols=" + encodeURIComponent(symbol));
    const q = quotes[0];
    if (q.error) throw new Error("no data");
    selectedPrice = q.price;
    el.innerHTML = `<strong>${symbol}</strong> ${name ? "· " + name : ""} — <strong>${fmtMoney(q.price)}</strong> ${q.currency || "USD"}`;
  } catch (e) {
    el.innerHTML = `⚠️ Could not load price for <strong>${symbol}</strong>`;
    selectedSymbol = null;
  }
}

// ---------------------------------------------------------------- trading

async function doTrade(action) {
  const msg = $("tradeMsg");
  msg.className = "msg";
  if (!selectedSymbol) { msg.textContent = "Search and pick a symbol first."; msg.classList.add("err"); return; }
  const qty = parseFloat($("qtyInput").value);
  if (!(qty > 0)) { msg.textContent = "Enter a quantity greater than zero."; msg.classList.add("err"); return; }

  try {
    const { trade } = await api("/api/trade", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, symbol: selectedSymbol, qty }),
    });
    msg.textContent = `✅ ${action === "buy" ? "Bought" : "Sold"} ${fmtQty(trade.qty)} ${trade.symbol} @ ${fmtMoney(trade.price)}`;
    msg.classList.add("ok");
    $("qtyInput").value = "";
    refreshPortfolio();
    refreshHistory();
  } catch (e) {
    msg.textContent = "❌ " + e.message;
    msg.classList.add("err");
  }
}

$("buyBtn").onclick = () => doTrade("buy");
$("sellBtn").onclick = () => doTrade("sell");
$("qtyInput").addEventListener("keydown", (e) => { if (e.key === "Enter") doTrade("buy"); });

$("resetBtn").onclick = async () => {
  if (!confirm("Reset portfolio back to $10,000 and clear all trades?")) return;
  await api("/api/reset", { method: "POST" });
  refreshPortfolio();
  refreshHistory();
};

// ---------------------------------------------------------------- boot

refreshPortfolio();
refreshHistory();
setInterval(refreshPortfolio, 10_000);