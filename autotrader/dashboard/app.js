"use strict";

const TOKEN = document.querySelector('meta[name="dashboard-token"]').content;
const $ = id => document.getElementById(id);
const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const num = (value, digits = 2) => value == null || Number.isNaN(Number(value)) ? "—" : Number(value).toLocaleString(undefined, {minimumFractionDigits: digits, maximumFractionDigits: digits});
const price = value => num(value, Number(value) < 1 ? 5 : 2);
const signed = (value, suffix = "") => value == null ? "—" : `${Number(value) >= 0 ? "+" : ""}${num(value)}${suffix}`;
const tone = value => Number(value) >= 0 ? "positive" : "negative";
const base = symbol => String(symbol || "").replace("USDT", "");
const time = ms => ms ? new Date(ms).toLocaleString([], {month:"short", day:"numeric", hour:"2-digit", minute:"2-digit"}) : "—";
const clockTime = ms => ms ? new Date(ms).toLocaleTimeString([], {hour:"2-digit", minute:"2-digit"}) : "—";
const ago = ms => {
  if (!ms) return "never";
  const minutes = Math.max(0, Math.round((Date.now() - ms) / 60000));
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m ago`;
  if (minutes < 1440) return `${Math.round(minutes / 60)}h ago`;
  return `${Math.round(minutes / 1440)}d ago`;
};
const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
const empty = message => `<div class="empty">${esc(message)}</div>`;

const pageMeta = {
  command: ["01", "Command Center", "Live autonomous operations"],
  markets: ["02", "Markets", "Signals, structure and intelligence"],
  positions: ["03", "Positions", "Risk, protection and execution"],
  brain: ["04", "AI Brain", "Decisions, hypotheses and memory"],
  research: ["05", "Research Lab", "Measured strategy evidence"],
  performance: ["06", "Performance", "Journal, calibration and review"],
  system: ["07", "System & Safety", "Operational health and permissions"],
  strategies: ["08", "Strategies", "Claude's own strategies and code proposals"]
};

let state = null;
let firstLoad = true;
let activePage = "command";
let selectedChartSymbol = null;
let selectedTimeframe = "4h";
let lastFetchAt = 0;
let modalAction = null;
let previousPrices = {};

function navigate(route, push = true) {
  if (!pageMeta[route]) route = "command";
  activePage = route;
  document.querySelectorAll(".page").forEach(p => p.classList.toggle("active", p.dataset.page === route));
  document.querySelectorAll("[data-route]").forEach(a => a.classList.toggle("active", a.dataset.route === route));
  const meta = pageMeta[route];
  $("page-index").textContent = meta[0];
  $("page-title").textContent = meta[1];
  $("page-subtitle").textContent = meta[2];
  if (push && location.pathname !== `/${route}`) history.pushState({route}, "", `/${route}`);
  $("sidebar").classList.remove("open");
  window.scrollTo({top: 0, behavior: "smooth"});
  if (state) renderPage(state, route);
}

document.addEventListener("click", event => {
  const link = event.target.closest("[data-route]");
  if (!link) return;
  event.preventDefault();
  navigate(link.dataset.route);
});
window.addEventListener("popstate", () => navigate(location.pathname.slice(1) || "command", false));
$("nav-collapse").onclick = () => $("sidebar").closest(".shell").classList.toggle("collapsed");
$("mobile-menu").onclick = () => $("sidebar").classList.toggle("open");

function toast(title, copy = "", error = false) {
  const node = document.createElement("div");
  node.className = `toast${error ? " error" : ""}`;
  node.innerHTML = `<b>${esc(title)}</b><p>${esc(copy)}</p>`;
  $("toasts").appendChild(node);
  setTimeout(() => node.remove(), 5000);
}

function confirmAction(title, copy, label, action, danger = true) {
  $("modal-title").textContent = title;
  $("modal-copy").textContent = copy;
  $("modal-confirm").textContent = label;
  $("modal-confirm").className = danger ? "danger-action" : "primary-action";
  modalAction = action;
  returnFocus = document.activeElement;
  $("modal-backdrop").classList.add("open");
  $("confirm-modal").classList.add("open");
  setTimeout(() => $("modal-cancel").focus(), 0);      // the safe choice gets the focus
}
let returnFocus = null;
function closeModal() {
  $("modal-backdrop").classList.remove("open");
  $("confirm-modal").classList.remove("open");
  modalAction = null;
  if (returnFocus) { returnFocus.focus?.(); returnFocus = null; }
}
const focusables = root => [...root.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')].filter(el => !el.disabled && el.offsetParent !== null);
document.addEventListener("keydown", event => {
  const modalOpen = $("confirm-modal").classList.contains("open");
  const drawerOpen = $("control-drawer").classList.contains("open");
  if (event.key === "Escape") {
    if (modalOpen) { event.preventDefault(); closeModal(); }
    else if (drawerOpen) { event.preventDefault(); closeDrawer(); }
    return;
  }
  if (event.key !== "Tab" || !(modalOpen || drawerOpen)) return;
  const items = focusables(modalOpen ? $("confirm-modal") : $("control-drawer"));
  if (!items.length) return;
  const first = items[0], last = items[items.length - 1];
  if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
  else if (!event.shiftKey && (document.activeElement === last || !items.includes(document.activeElement))) { event.preventDefault(); first.focus(); }
});
$("modal-cancel").onclick = closeModal;
$("modal-backdrop").onclick = closeModal;
$("modal-confirm").onclick = async () => {
  const action = modalAction;
  closeModal();
  if (action) await action();
};

let drawerReturn = null;
function openDrawer() {
  drawerReturn = document.activeElement;
  $("control-drawer").classList.add("open");
  $("drawer-backdrop").classList.add("open");
  $("control-drawer").setAttribute("aria-hidden", "false");
  setTimeout(() => $("drawer-close").focus(), 0);
}
function closeDrawer() {
  $("control-drawer").classList.remove("open");
  $("drawer-backdrop").classList.remove("open");
  $("control-drawer").setAttribute("aria-hidden", "true");
  if (drawerReturn) { drawerReturn.focus?.(); drawerReturn = null; }
}
$("control-button").onclick = openDrawer;
$("drawer-close").onclick = closeDrawer;
$("drawer-backdrop").onclick = closeDrawer;

async function post(path, body = {}) {
  try {
    const response = await fetch(path, {method:"POST", headers:{"Content-Type":"application/json", "X-Token":TOKEN}, body:JSON.stringify(body)});
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = result.missing ? result.missing.join(" · ") : result.error || "Request failed";
      toast("Action refused", detail, true);
      return null;
    }
    toast("Command accepted", result.started ? "The background task has started." : "The trading desk has been updated.");
    await refresh();
    return result;
  } catch (error) {
    toast("Connection error", error.message, true);
    return null;
  }
}

function askAI() {
  if (state?.claude_busy) return;
  confirmAction("Start an AI inspection?", "Claude will inspect the current market, account and open positions. This may use your Claude plan.", "Start inspection", () => post("/api/session"), false);
}
function reviewAI() {
  if (state?.claude_busy) return;
  confirmAction("Run self-review?", "Claude will study completed trades and may rewrite its playbook. It will not place a trade during the review.", "Run review", () => post("/api/review"), false);
}
function emergencyStop() {
  confirmAction("Emergency stop", "This turns trading off, cancels pending entries and closes every open position at market. This action can create slippage.", "STOP AND FLATTEN", () => post("/api/emergency"));
}
$("ask-ai").onclick = askAI;
$("brain-run").onclick = askAI;
$("brain-review").onclick = reviewAI;
$("performance-review").onclick = reviewAI;
$("emergency-button").onclick = emergencyStop;

const span = ms => {
  const total = Math.max(0, Math.round(ms / 1000)), h = Math.floor(total / 3600), m = Math.floor(total % 3600 / 60), sec = total % 60;
  return h ? `${h}h ${String(m).padStart(2,"0")}m` : `${m}m ${String(sec).padStart(2,"0")}s`;
};
function tickTimer() {
  const c = state?.claude;
  if (!c) return;
  const now = Date.now();
  let next;
  if (state.claude_busy) next = state.busy_with === "review" ? "self-review running" : "Claude is looking now";
  else if (c.paused_until > now) next = `usage limit · resumes in ${span(c.paused_until - now)}`;
  else if (c.next_check_at) next = c.next_check_at > now ? `Next Look in ${span(c.next_check_at - now)}` : "Next Look due now";
  else next = "Next Look: on the next trigger";
  $("timer-next").textContent = next;
  $("timer-last").textContent = c.last_session_at ? `last look ${span(now - c.last_session_at)} ago` : "no look yet";
}

function tickClock() {
  $("clock-ist").textContent = new Intl.DateTimeFormat("en-IN", {timeZone:"Asia/Kolkata", hour:"2-digit", minute:"2-digit", second:"2-digit", hour12:false}).format(new Date());
  if (lastFetchAt) {
    const seconds = Math.round((Date.now() - lastFetchAt) / 1000);
    $("data-age").textContent = seconds < 3 ? "Telemetry live" : `Updated ${seconds}s ago`;
  }
}
setInterval(() => { tickClock(); tickTimer(); }, 1000);
tickClock();

function renderTop(d) {
  const permission = d.permission || {account:"demo", trading:false};
  const acct = $("account-chip");
  acct.className = `status-chip ${permission.account === "live" ? "live" : "demo"}`;
  acct.querySelector("span").textContent = permission.account.toUpperCase();
  $("practice-chip").classList.toggle("hidden", !d.practice);
  const perm = $("permission-chip");
  perm.className = `status-chip ${permission.trading ? "on" : "off"}`;
  perm.querySelector("span").textContent = permission.trading ? "TRADING ON" : permission.manage_open ? "MANAGE ONLY" : "TRADING OFF";
  const prices = (d.prices || []).slice(0, 8);
  const items = prices.map(p => `<span>${esc(base(p.symbol))}<b>${price(p.price)}</b><em class="${tone(p.change_pct)}">${signed(p.change_pct, "%")}</em></span>`).join("");
  $("ticker").innerHTML = items ? `<div class="ticker-track">${items}${items}</div>` : "";
  if (d.account_error) {
    $("global-notice").textContent = `Binance telemetry warning: ${d.account_error}. Showing the last complete account snapshot.`;
    $("global-notice").classList.remove("hidden");
  } else if ((d.unprotected || []).length) {
    $("global-notice").textContent = `Protection warning: ${d.unprotected.join(" · ")}`;
    $("global-notice").classList.remove("hidden");
  } else $("global-notice").classList.add("hidden");
}

function renderCommand(d) {
  renderModes(d);
  renderHeroChart(d);
  renderAccount(d);
  renderAI(d);
  renderMiniPositions(d);
  renderRegime(d);
  $("command-events").innerHTML = eventRows(d.events || [], 18);
  const hits = d.scanner?.hits || [];
  $("scan-count").textContent = hits.length;
  $("command-scanner").innerHTML = hits.slice(0, 12).map(h => `<div class="scan-hit"><b>${esc(base(h.symbol))}</b><span>${esc(String(h.setup).replaceAll("_", " "))}</span><em class="${h.side === "long" ? "positive" : "negative"}">${esc(h.side)}</em></div>`).join("") || empty("Scanner is preparing its first pass");
}

const RIGHT_PAD = 6, MAX_RIGHT = 40;   // empty candle slots right of the newest bar (initial, maximum)

class InteractiveCandles {
  constructor(canvas, tooltip, emptyNode) {
    this.canvas = canvas; this.tooltip = tooltip; this.emptyNode = emptyNode;
    this.bars = []; this.levels = []; this.visible = 90; this.offset = -RIGHT_PAD;
    this.key = null; this.loadedAt = 0; this.drag = null; this.crosshair = null;
    this.resize = new ResizeObserver(() => this.draw()); this.resize.observe(canvas.parentElement);
    canvas.addEventListener("wheel", event => this.zoom(event), {passive:false});
    canvas.addEventListener("pointerdown", event => this.startDrag(event));
    canvas.addEventListener("pointermove", event => this.move(event));
    canvas.addEventListener("pointerup", () => this.stopDrag());
    canvas.addEventListener("pointerleave", () => { this.stopDrag(); this.crosshair=null; this.tooltip.classList.add("hidden"); this.draw(); });
  }
  async set(symbol, interval) {
    const key = `${symbol}:${interval}`;
    const same = this.key === key;
    if (same && (this.loading || Date.now() - this.loadedAt < 15000)) return;   // live candle refreshes every 15 s
    this.key = key; this.loading = true;
    if (!same) { this.bars = []; this.emptyNode.classList.remove("hidden"); this.emptyNode.textContent = "Loading Binance bars…"; }
    try {
      const response = await fetch(`/api/bars?symbol=${encodeURIComponent(symbol)}&interval=${encodeURIComponent(interval)}&market=perp&limit=420`, {cache:"no-store"});
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "chart data failed");
      if (this.key !== key) return;
      this.bars = data.bars || []; this.levels = data.levels || []; this.loadedAt = Date.now(); this.failedAt = 0;
      if (!same) { this.offset = -RIGHT_PAD; this.visible = Math.min(this.bars.length + RIGHT_PAD, interval === "15m" ? 120 : interval === "1d" ? 80 : 100); }
      else this.offset = clamp(this.offset, -MAX_RIGHT, this.maxOffset());   // keep the view the user dragged to
      this.emptyNode.classList.toggle("hidden", !!this.bars.length);
      if (!this.bars.length) this.emptyNode.textContent = "No closed bars returned";
      this.draw();
    } catch (error) {
      if (!same) { this.emptyNode.classList.remove("hidden"); this.emptyNode.textContent = error.message; this.bars=[]; this.draw(); }
      else { this.failedAt = Date.now(); this.draw(); }      // keep the old candles, but say they are stale
    } finally { this.loading = false; }
  }
  maxOffset() { return Math.max(0, this.bars.length - this.visible); }
  range() {   // offset < 0 leaves empty space right of the newest candle
    const end = Math.max(1, this.bars.length - this.offset);
    const start = Math.max(0, end - this.visible);
    return {start,end,slots:end-start,bars:this.bars.slice(start,Math.min(end,this.bars.length))};
  }
  ema(values, n) {
    if (!values.length) return [];
    const alpha=2/(n+1), out=[values[0]];
    for(let i=1;i<values.length;i++) out.push(alpha*values[i]+(1-alpha)*out[i-1]);
    return out;
  }
  zoom(event) {
    event.preventDefault();
    const old=this.visible; this.visible=clamp(this.visible+(event.deltaY>0?10:-10),30,Math.min(240,this.bars.length||240));
    const rect=this.canvas.getBoundingClientRect(), ratio=clamp((event.clientX-rect.left)/rect.width,0,1);
    this.offset=clamp(this.offset+Math.round((this.visible-old)*(1-ratio)),-MAX_RIGHT,this.maxOffset()); this.draw();
  }
  startDrag(event) { this.canvas.setPointerCapture(event.pointerId); this.drag={x:event.clientX,offset:this.offset}; }
  stopDrag() { this.drag=null; }
  move(event) {
    const rect=this.canvas.getBoundingClientRect();
    if(this.drag){ const pixels=(rect.width-70)/Math.max(this.visible,1); this.offset=clamp(this.drag.offset+Math.round((event.clientX-this.drag.x)/pixels),-MAX_RIGHT,this.maxOffset()); }
    this.crosshair={x:event.clientX-rect.left,y:event.clientY-rect.top}; this.draw();
  }
  draw() {
    const canvas=this.canvas, rect=canvas.getBoundingClientRect(), ratio=Math.min(devicePixelRatio||1,2), w=rect.width, h=rect.height;
    if(!w||!h)return; canvas.width=w*ratio;canvas.height=h*ratio;const ctx=canvas.getContext("2d");ctx.setTransform(ratio,0,0,ratio,0,0);ctx.clearRect(0,0,w,h);
    const {start,bars,slots}=this.range(); if(!bars.length)return;
    const left=8,right=67,top=10,volumeH=55,bottom=21,priceBottom=h-bottom-volumeH,gap=(w-left-right)/slots;
    const lows=bars.map(b=>b.l),highs=bars.map(b=>b.h); const keep=this.levels.filter(l=>["entry","stop","target"].includes(l.kind)).map(l=>Number(l.price)).filter(Number.isFinite);let lo=Math.min(...lows,...keep),hi=Math.max(...highs,...keep); const pad=(hi-lo)*.08||hi*.005;lo-=pad;hi+=pad;
    const x=i=>left+(i+.5)*gap, y=v=>top+(hi-v)/(hi-lo)*(priceBottom-top), vy=v=>h-bottom-v/Math.max(...bars.map(b=>b.v),1)*volumeH;
    ctx.font="11px DM Mono";ctx.textAlign="right";ctx.textBaseline="middle";
    for(let i=0;i<6;i++){const py=top+i*(priceBottom-top)/5,pv=hi-i*(hi-lo)/5;ctx.strokeStyle="rgba(151,167,206,.10)";ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(left,py);ctx.lineTo(w-right,py);ctx.stroke();ctx.fillStyle="#7f8ba3";ctx.fillText(formatAxis(pv),w-5,py);}
    for(let i=0;i<bars.length;i++){const b=bars[i],color=b.c>=b.o?"#45e6a8":"#ff607d",cx=x(i),body=Math.max(1,Math.min(8,gap*.66));ctx.strokeStyle=color;ctx.beginPath();ctx.moveTo(cx,y(b.h));ctx.lineTo(cx,y(b.l));ctx.stroke();ctx.fillStyle=color;ctx.fillRect(cx-body/2,Math.min(y(b.o),y(b.c)),body,Math.max(1,Math.abs(y(b.o)-y(b.c))));ctx.globalAlpha=.22;ctx.fillRect(cx-body/2,vy(b.v),body,h-bottom-vy(b.v));ctx.globalAlpha=1;}
    ctx.save();ctx.beginPath();ctx.rect(left,top,w-right-left,priceBottom-top);ctx.clip();
    const closes=this.bars.map(b=>b.c); [[20,"#62e1ff"],[50,"#8c7dff"],[200,"#7f8ba3"]].forEach(([n,color])=>{const values=this.ema(closes,n).slice(start,start+bars.length);ctx.strokeStyle=color;ctx.lineWidth=n===20?1.4:1;ctx.beginPath();values.forEach((v,i)=>i?ctx.lineTo(x(i),y(v)):ctx.moveTo(x(i),y(v)));ctx.stroke();});
    const usedLabelY=[];
    for(const level of this.levels){if(level.price==null)continue;const out=level.price<lo||level.price>hi;const colors={stop:"#ff607d",target:"#45e6a8",entry:"#8c7dff",liquidation:"#ffc65a"},color=colors[level.kind]||"#62e1ff",py=out?(level.price>hi?top+9:priceBottom-9):y(level.price);if(!out){ctx.setLineDash([5,4]);ctx.strokeStyle=color;ctx.beginPath();ctx.moveTo(left,py);ctx.lineTo(w-right,py);ctx.stroke();ctx.setLineDash([]);}ctx.fillStyle=color;ctx.textAlign="left";let ly=py-7;while(usedLabelY.some(u=>Math.abs(u-ly)<11))ly+=12;usedLabelY.push(ly);ctx.fillText(`${out?(level.price>hi?"↑ ":"↓ "):""}${level.label} ${formatAxis(level.price)}${out?" (off chart)":""}`,left+4,ly);ctx.textAlign="right";}
    ctx.restore();
    const lastBar=this.bars[this.bars.length-1];
    if(lastBar&&lastBar.c>=lo&&lastBar.c<=hi){const py=y(lastBar.c),col=lastBar.c>=lastBar.o?"#45e6a8":"#ff607d";ctx.setLineDash([2,3]);ctx.strokeStyle=col;ctx.beginPath();ctx.moveTo(left,py);ctx.lineTo(w-right,py);ctx.stroke();ctx.setLineDash([]);ctx.fillStyle=col;ctx.fillRect(w-right+1,py-8,right-2,16);ctx.fillStyle="#07090d";ctx.textAlign="right";ctx.textBaseline="middle";ctx.fillText(formatAxis(lastBar.c),w-5,py);}
    if(this.failedAt||Date.now()-this.loadedAt>60000){ctx.fillStyle="#ffc65a";ctx.textAlign="left";ctx.textBaseline="top";ctx.font="600 11px DM Mono";ctx.fillText(`STALE · last update ${new Date(this.loadedAt).toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"})}`,left+4,top+2);ctx.font="11px DM Mono";}
    const labelEvery=Math.max(1,Math.ceil(bars.length/6));ctx.fillStyle="#7f8ba3";ctx.textAlign="center";ctx.textBaseline="bottom";for(let i=0;i<bars.length;i+=labelEvery){const dt=new Date(bars[i].t);ctx.fillText(["4h","1d"].includes(selectedTimeframe)?dt.toLocaleDateString([],{month:"short",day:"numeric"}):dt.toLocaleString([],{day:"numeric",hour:"2-digit",minute:"2-digit"}),x(i),h-2);}
    if(this.crosshair){const ix=clamp(Math.floor((this.crosshair.x-left)/gap),0,bars.length-1),b=bars[ix],cx=x(ix),cy=clamp(this.crosshair.y,top,priceBottom);ctx.setLineDash([3,3]);ctx.strokeStyle="rgba(238,244,255,.35)";ctx.beginPath();ctx.moveTo(cx,top);ctx.lineTo(cx,h-bottom);ctx.moveTo(left,cy);ctx.lineTo(w-right,cy);ctx.stroke();ctx.setLineDash([]);this.tooltip.classList.remove("hidden");this.tooltip.innerHTML=`<b>${new Date(b.t).toLocaleString()}</b> O ${formatAxis(b.o)} &nbsp; H <span class="up">${formatAxis(b.h)}</span> &nbsp; L <span class="down">${formatAxis(b.l)}</span> &nbsp; C ${formatAxis(b.c)} &nbsp; V ${num(b.v,0)}`;}
  }
}

function formatAxis(value){const v=Number(value);return v<1?v.toFixed(5):v<100?v.toFixed(3):v.toLocaleString(undefined,{maximumFractionDigits:2});}
const candleChart = new InteractiveCandles($("candle-chart"), $("chart-tooltip"), $("chart-empty"));

function renderHeroChart(d) {
  const symbols = [...new Set([...(d.account?.perp?.positions || []).map(p=>p.symbol), ...(d.prices || []).map(p=>p.symbol)])].filter(sym=>/^[A-Z0-9]{2,16}USDT$/.test(sym)).slice(0,7);
  if (!symbols.length) { $("chart-tabs").innerHTML=""; $("chart-empty").classList.remove("hidden"); return; }
  if (!selectedChartSymbol || !symbols.includes(selectedChartSymbol)) selectedChartSymbol=symbols[0];
  const quote=(d.prices||[]).find(p=>p.symbol===selectedChartSymbol);
  $("hero-symbol").textContent=`${base(selectedChartSymbol)} / USDT`;
  $("hero-price").textContent=quote?price(quote.price):"—";$("hero-change").textContent=quote?signed(quote.change_pct,"%"):"—";$("hero-change").className=quote?tone(quote.change_pct):"";
  $("chart-tabs").innerHTML=symbols.map(symbol=>`<button class="${symbol===selectedChartSymbol?"active":""}" data-symbol="${esc(symbol)}">${esc(base(symbol))}</button>`).join("");
  $("chart-tabs").querySelectorAll("button").forEach(button=>button.onclick=()=>{selectedChartSymbol=button.dataset.symbol;candleChart.loadedAt=0;renderHeroChart(state);});
  $("timeframe-tabs").innerHTML=["15m","1h","4h","1d"].map(tf=>`<button class="${tf===selectedTimeframe?"active":""}" data-timeframe="${tf}">${tf}</button>`).join("");
  $("timeframe-tabs").querySelectorAll("button").forEach(button=>button.onclick=()=>{selectedTimeframe=button.dataset.timeframe;candleChart.loadedAt=0;renderHeroChart(state);});
  candleChart.set(selectedChartSymbol,selectedTimeframe);
  const regime=(d.regimes||[]).find(r=>r.symbol===selectedChartSymbol);
  $("chart-context").innerHTML=`<span>TIMEFRAME <b>${selectedTimeframe.toUpperCase()}</b></span><span>INTERACTION <b>SCROLL TO ZOOM · DRAG TO PAN</b></span><span>REGIME <b class="${regime?.on?"positive":"negative"}">${regime?(regime.on?"UP":"DOWN"):"—"}</b></span><span>VS 200D <b>${regime?signed(regime.distance_pct,"%"):"—"}</b></span>`;
}

function drawLine(canvas, series, color, secondary = null) {
  if (!canvas) return;
  const ratio = window.devicePixelRatio || 1;
  const width = canvas.clientWidth || 500, height = canvas.clientHeight || Number(canvas.getAttribute("height")) || 120;
  canvas.width = width * ratio; canvas.height = height * ratio;
  const ctx = canvas.getContext("2d"); ctx.scale(ratio, ratio); ctx.clearRect(0,0,width,height);
  const groups = secondary ? [series, secondary] : [series];
  const all = groups.flat().filter(Number.isFinite);
  if (all.length < 2) return;
  const lo = Math.min(...all), hi = Math.max(...all), pad = Math.max((hi - lo) * .15, .01);
  const line = (values, stroke, fill) => {
    ctx.beginPath(); values.forEach((v,i) => { const x = i * width / Math.max(values.length - 1, 1); const y = height - 8 - ((v - lo + pad) / (hi - lo + pad * 2)) * (height - 16); i ? ctx.lineTo(x,y) : ctx.moveTo(x,y); });
    ctx.strokeStyle = stroke; ctx.lineWidth = 1.8; ctx.stroke();
    if (fill) { ctx.lineTo(width,height); ctx.lineTo(0,height); ctx.closePath(); const g=ctx.createLinearGradient(0,0,0,height); g.addColorStop(0,fill); g.addColorStop(1,"transparent"); ctx.fillStyle=g; ctx.fill(); }
  };
  if (secondary) line(secondary, "rgba(127,139,163,.55)");
  line(series, color, "rgba(140,125,255,.18)");
}

function renderAccount(d) {
  const a = d.account || {};
  const equity = a.equity_usdt;
  const start = d.claude?.start_equity;
  const change = equity && start ? 100 * (equity / start - 1) : null;
  $("equity").textContent = equity == null ? "—" : `${num(equity)} USDT`;
  $("equity-delta").textContent = change == null ? "NO BASELINE" : signed(change, "%");
  $("equity-delta").className = `delta ${change == null ? "" : tone(change)}`;
  const history = (d.equity || []).filter(x => Number.isFinite(Number(x.equity))).map(x => Number(x.equity));
  drawLine($("equity-spark"), history, "#8c7dff");
  const metrics = [
    ["Spot USDT", num(a.spot?.usdt)], ["Futures wallet", num(a.perp?.wallet_usdt)],
    ["Available", num(a.perp?.available_usdt)], ["Unrealized P&L", signed(a.perp?.unrealized_pnl, " USDT"), tone(a.perp?.unrealized_pnl)]
  ];
  $("account-metrics").innerHTML = metrics.map(([label,value,cls]) => `<div class="metric"><small>${label}</small><b class="${cls || ""}">${value}</b></div>`).join("");
  const risk = d.risk?.total || {};
  const pct = Math.abs(Number(risk.give_back_pct || risk.at_stop_pct || 0));
  $("risk-ring").style.setProperty("--risk", `${clamp(pct * 3.6, 0, 360)}deg`);
  $("risk-value").textContent = `${num(pct)}%`;
  $("risk-copy").innerHTML = `<b>${risk.positions || 0} protected position${risk.positions === 1 ? "" : "s"}</b>At stops: <span class="${tone(risk.at_stop_usdt)}">${signed(risk.at_stop_usdt, " USDT")}</span><br>Give-back: ${num(risk.give_back_usdt)} USDT`;
}

function renderAI(d) {
  const busy = !!d.claude_busy;
  const paused = d.claude?.paused_until > Date.now();
  const orb = $("ai-orb");
  orb.classList.toggle("busy", busy);
  $("brain-orb").classList.toggle("busy", busy);
  const label = paused ? "PAUSED" : busy ? (d.busy_with === "review" ? "REVIEWING" : "ANALYSING") : "WATCHING";
  $("ai-state").textContent = label;
  $("brain-status").textContent = label;
  const next = d.claude?.next_check_at;
  const nextText = paused ? `Usage resumes ${clockTime(d.claude.paused_until)}` : busy ? "Tools are active now" : next ? `Next inspection in ${Math.max(0, Math.round((next - Date.now()) / 60000))} minutes` : "Awaiting next trigger";
  $("ai-next").textContent = nextText;
  $("brain-timing").textContent = `Last session ${ago(d.claude?.last_session_at)} · ${nextText}`;
  $("ai-summary").textContent = d.last_session?.summary || "No completed AI session has been loaded yet.";
  const tools = d.last_session?.tools || [];
  $("active-tools").innerHTML = tools.slice(0, 8).map(t => `<span class="tag">${esc(t.tool)}</span>`).join("") || `<span class="tag">market watcher armed</span>`;
  for (const id of ["ask-ai", "brain-run", "brain-review", "performance-review"]) $(id).disabled = busy || paused;
}

function positionStops(d, symbol) {
  return (d.account?.perp?.stops_and_targets || []).filter(o => o.symbol === symbol);
}
function renderMiniPositions(d) {
  const positions = d.account?.perp?.positions || [];
  $("positions-mini").innerHTML = positions.slice(0, 4).map(p => {
    const orders = positionStops(d, p.symbol);
    const stop = orders.find(o => String(o.type).includes("STOP") && !String(o.type).includes("TAKE"));
    const target = orders.find(o => String(o.type).includes("TAKE"));
    const progress = stop && target ? clamp(100 * (p.mark - Number(stop.trigger)) / Math.max(Number(target.trigger) - Number(stop.trigger), .00001), 0, 100) : 50;
    return `<div class="mini-position"><div class="line"><h3>${esc(base(p.symbol))}<span class="${p.side === "long" ? "positive" : "negative"}">${esc(p.side.toUpperCase())} · ${p.leverage}X</span></h3><b class="pnl ${tone(p.pnl_usdt)}">${signed(p.pnl_usdt, " USDT")}</b></div><div class="bar"><i style="width:${progress}%"></i></div><small><span>STOP ${stop ? price(stop.trigger) : "—"}</span><span>MARK ${price(p.mark)}</span><span>TARGET ${target ? price(target.trigger) : "—"}</span></small></div>`;
  }).join("") || empty("No open positions. The desk is flat.");
}

function renderRegime(d) {
  const regimes = d.regimes || [];
  const btc = regimes.find(r => r.symbol === "BTCUSDT") || regimes[0];
  if (!btc) { $("regime-pulse").innerHTML = empty("Regime model is loading"); return; }
  const max = Math.max(5, ...regimes.map(r => Math.abs(r.distance_pct || 0)));
  $("regime-pulse").innerHTML = `<div class="regime-hero"><div class="regime-glyph ${btc.on ? "up" : ""}">${btc.on ? "↗" : "↘"}</div><div><h3 class="${btc.on ? "positive" : "negative"}">${btc.on ? "Risk-on trend" : "Risk-off trend"}</h3><p>BTC is ${Math.abs(btc.distance_pct)}% ${btc.distance_pct >= 0 ? "above" : "below"} its 200-day average</p></div></div><div class="regime-bars">${regimes.slice(0,5).map(r => `<div class="regime-bar"><b>${esc(base(r.symbol))}</b><i style="--width:${clamp(Math.abs(r.distance_pct) / max * 100, 3, 100)}%;--color:${r.distance_pct >= 0 ? "var(--up)" : "var(--down)"}"></i><span class="${tone(r.distance_pct)}">${signed(r.distance_pct, "%")}</span></div>`).join("")}</div>`;
}

function eventRows(events, limit = 50) {
  return events.slice(0, limit).map(e => `<div class="event-row"><time>${clockTime(e.ts)}</time><span class="event-icon ${esc(e.kind)}">${eventIcon(e.kind)}</span><div><b>${esc(e.kind || "event")}</b><p>${esc(e.text || e.detail || e.reason || "")}</p></div></div>`).join("") || empty("No operational events yet");
}
function eventIcon(kind) {
  return ({order:"↗",closed:"✓",error:"!",emergency:"!",permission:"⌁",session:"◉",start:"▶",stop:"■",housekeeping:"◇",benchmark:"∿"})[kind] || "·";
}

function renderMarkets(d) {
  const quotes = d.prices || [];
  $("market-grid").innerHTML = quotes.slice(0, 24).map(q => {
    const old = previousPrices[q.symbol];
    const movement = old == null ? "" : q.price > old ? "positive" : q.price < old ? "negative" : "";
    return `<article class="market-tile" style="--tile:${q.change_pct >= 0 ? "var(--up)" : "var(--down)"}"><header><h3>${esc(base(q.symbol))}</h3><span class="${tone(q.change_pct)}">${signed(q.change_pct, "%")}</span></header><strong class="${movement}">${price(q.price)}</strong><small>${num(q.volume_musd, 0)}M USDT volume</small></article>`;
  }).join("") || empty("Market telemetry is loading");
  $("market-updated").textContent = `Updated ${ago(d.now)}`;

  const patterns = d.patterns || [];
  $("patterns-table").innerHTML = patterns.length ? `<table><thead><tr><th>Market</th><th>Frame</th><th>Structure</th><th>Recent pattern</th><th>Candles</th></tr></thead><tbody>${patterns.map(r => {
    const pattern = (r.chart || [])[0];
    return `<tr><td><b>${esc(base(r.symbol))}</b></td><td>${esc(r.tf)}</td><td class="${String(r.structure).startsWith("up") ? "positive" : String(r.structure).startsWith("down") ? "negative" : ""}">${esc(r.structure)}</td><td>${pattern ? `<span class="${pattern.side === "long" ? "positive" : "negative"}">${esc(pattern.label)}</span><br><span class="muted">${esc(pattern.status)}</span>` : "—"}</td><td>${(r.candles || []).slice(0,2).map(esc).join("<br>") || "—"}</td></tr>`;
  }).join("")}</tbody></table>` : empty("Pattern engine is loading");

  const whales = Object.fromEntries((d.whales || []).map(w => [w.symbol, w]));
  $("crowding-list").innerHTML = (d.analyst || []).map(r => {
    const w = whales[r.symbol] || {};
    const buy = Number(w.buy_musd || 0), sell = Number(w.sell_musd || 0), buyPct = buy + sell ? 100 * buy / (buy + sell) : 50;
    return `<div class="crowd-row"><header><h3>${esc(base(r.symbol))}</h3><span>Funding ${num(r.funding_pct_8h, 4)}%</span></header><div class="flow-bar"><i style="width:${buyPct}%"></i></div><p>${num(buy)}M taker buys · ${num(sell)}M sells · ${w.prints || 0} whale prints<br>${esc(r.oi_read || "")}</p></div>`;
  }).join("") || empty("Derivatives positioning is loading");

  const hits = d.scanner?.hits || [];
  $("scanner-board").innerHTML = hits.length ? `<table><thead><tr><th>Market</th><th>Setup</th><th>Direction</th><th class="num">Close</th></tr></thead><tbody>${hits.map(h => `<tr><td><b>${esc(base(h.symbol))}</b></td><td>${esc(String(h.setup).replaceAll("_", " "))}</td><td class="${h.side === "long" ? "positive" : "negative"}">${esc(h.side)}</td><td class="num">${price(h.close)}</td></tr>`).join("")}</tbody></table>` : empty("No scanner setups currently match");

  $("news-feed").innerHTML = (d.news || []).slice(0, 20).map(n => `<a class="news-card" href="${esc(n.link)}" target="_blank" rel="noopener"><b>${esc(n.title)}</b><small>${esc(n.source)} · ${ago(n.ts)} ${(n.tags || []).map(t => ` · ${esc(t)}`).join("")}</small></a>`).join("") || empty("News feeds are loading");
  previousPrices = Object.fromEntries(quotes.map(q => [q.symbol, q.price]));
}

function renderPositions(d) {
  const risk = d.risk?.total || {};
  $("risk-banner").innerHTML = `<div class="risk-copy"><span class="eyebrow">COMBINED EXPOSURE</span><h2>${risk.positions || 0} open position${risk.positions === 1 ? "" : "s"}</h2><p>${esc(d.risk?.text || "No open position risk is currently recorded.")}</p></div><div class="risk-stats"><div class="risk-stat"><small>Notional</small><b>${num(risk.notional,0)} USDT</b></div><div class="risk-stat"><small>At stops</small><b class="${tone(risk.at_stop_usdt)}">${signed(risk.at_stop_usdt," USDT")}</b></div><div class="risk-stat"><small>Give-back</small><b class="negative">${num(risk.give_back_usdt)} USDT</b></div></div>`;
  const positions = d.account?.perp?.positions || [];
  const holdings = (d.account?.spot?.holdings || []).filter(h => h.value_usdt >= 10);
  const positionCards = positions.map(p => positionCard(d, p)).join("") + holdings.map(h => spotCard(h)).join("");
  $("position-cards").innerHTML = positionCards || `<article class="panel span-12">${empty("The desk is flat. There are no open positions.")}</article>`;

  const orders = d.account?.perp?.stops_and_targets || [];
  const pending = d.pending || [];
  const orderRows = orders.map(o => `<tr><td><b>${esc(base(o.symbol))}</b></td><td>${esc(o.type)}</td><td class="${o.side === "BUY" ? "positive" : "negative"}">${esc(o.side)}</td><td class="num">${price(o.trigger)}</td><td><span class="positive">Exchange-side</span></td><td></td></tr>`).join("");
  const pendingRows = pending.map(p => `<tr><td><b>${esc(base(p.symbol))}</b></td><td>LIMIT ENTRY<br><span class="muted">stop ${price(p.stop)} · target ${price(p.target)}</span></td><td class="${p.side === "long" ? "positive" : "negative"}">${esc(p.side)}</td><td class="num">${price(p.limit)}</td><td>${Math.floor(p.minutes_left/60)}h ${p.minutes_left%60}m</td><td><button class="secondary-action compact cancel-pending" data-symbol="${esc(p.symbol)}">Cancel</button></td></tr>`).join("");
  $("protection-table").innerHTML = orderRows || pendingRows ? `<table><thead><tr><th>Market</th><th>Order</th><th>Side</th><th class="num">Trigger / limit</th><th>Status</th><th></th></tr></thead><tbody>${orderRows}${pendingRows}</tbody></table>` : empty("No protection or pending orders");
  $("protection-table").querySelectorAll(".cancel-pending").forEach(button => button.onclick = () => confirmAction("Cancel pending entry?", `Cancel the resting ${button.dataset.symbol} limit entry?`, "Cancel entry", () => post("/api/cancel", {symbol:button.dataset.symbol})));

  const recent = (d.events || []).find(e => ["order","closed"].includes(e.kind));
  $("execution-path").innerHTML = [
    ["1","Setup inspected", !!d.last_session], ["2","Risk and pre-trade validation", !!d.last_session?.ideas?.length],
    ["3","Order submitted to Binance", !!recent], ["4","Entry acknowledged", positions.length > 0],
    ["5","Protection verified", positions.length > 0 && !(d.unprotected || []).length]
  ].map(([n,label,done]) => `<div class="execution-step ${done ? "done" : ""}"><i>${done ? "✓" : n}</i><div><b>${label}</b><small>${done ? "Completed and recorded" : "Awaiting the next qualifying trade"}</small></div></div>`).join("");
}

function positionCard(d, p) {
  const orders = positionStops(d, p.symbol);
  const stop = orders.find(o => String(o.type).includes("STOP") && !String(o.type).includes("TAKE"));
  const target = orders.find(o => String(o.type).includes("TAKE"));
  const points = [[p.liquidation, "liquidation", "--amber"], [stop?.trigger, "stop", "--down"], [p.entry, "entry", "--violet"], [p.mark, "mark", "--cyan"], [target?.trigger, "target", "--up"]]
    .filter(([v]) => v != null && Number.isFinite(Number(v)) && Number(v) > 0);
  const values = points.map(([v]) => Number(v));
  const low = Math.min(...values), high = Math.max(...values), at = v => clamp(100 * (Number(v) - low) / Math.max(high-low,.00001), 3, 97);
  const missing = [!stop && "no stop", !target && "no target"].filter(Boolean).join(" · ");
  return `<article class="position-card"><header><h2>${esc(base(p.symbol))}<span class="${p.side === "long" ? "positive" : "negative"}">${esc(p.side.toUpperCase())} · ${p.leverage}X</span></h2><div class="position-pnl ${tone(p.pnl_usdt)}">${signed(p.pnl_usdt," USDT")}<small>UNREALIZED P&L</small></div></header><div class="level-track">${points.map(([v, label, color]) => `<span class="level-point" style="left:${at(v)}%;--point:var(${color})"><i></i><b>${price(v)}</b><small>${label}</small></span>`).join("")}</div>${missing ? `<p class="negative">${missing} on Binance</p>` : ""}<div class="position-meta"><div><small>Quantity</small><b>${num(p.qty,4)}</b></div><div><small>Notional</small><b>${num(Math.abs(p.qty*p.mark),0)}</b></div><div><small>Liquidation</small><b>${price(p.liquidation)}</b></div><div><small>Protection</small><b class="${stop ? "positive" : "negative"}">${stop ? "ACTIVE" : "MISSING"}</b></div></div></article>`;
}
function spotCard(h) {
  return `<article class="position-card"><header><h2>${esc(h.asset)}<span class="positive">SPOT LONG</span></h2><div class="position-pnl">${num(h.value_usdt)} USDT<small>MARKET VALUE</small></div></header><div class="position-meta" style="margin-top:25px"><div><small>Quantity</small><b>${num(h.qty,6)}</b></div><div><small>Mark</small><b>${price(h.price)}</b></div><div><small>Market</small><b>SPOT</b></div><div><small>Value</small><b>${num(h.value_usdt)}</b></div></div></article>`;
}

function renderBrain(d) {
  const session = d.last_session;
  if (!session) $("decision-narrative").innerHTML = empty("No AI session has completed yet");
  else {
    const actions = (session.actions || []).map(a => `<span class="tag ${a.side === "long" ? "positive" : a.side === "short" ? "negative" : ""}">${esc(a.type)} ${esc(base(a.symbol))} ${esc(a.side || "")}</span>`).join("");
    $("decision-narrative").innerHTML = `<div class="narrative-meta"><span class="tag">${time(session.ts)}</span><span class="tag">${session.seconds || "—"} seconds</span>${actions}</div><div class="narrative-view"><p>${esc(session.summary || "No narrative recorded.")}</p></div><div class="narrative-view" style="margin-top:9px"><span class="eyebrow">MARKET VIEW</span><p>${esc(session.market_view || "No market view recorded.")}</p></div>${openReviews(session)}`;
  }
  const ideas = session?.ideas || [];
  const watch = d.claude?.watch || [];
  $("ideas-list").innerHTML = ideas.map(i => `<article class="idea-card"><header><h3>${esc(base(i.symbol))} <span class="${i.side === "long" ? "positive" : "negative"}">${esc(i.side)}</span></h3><span class="tag ${i.taken ? "positive" : ""}">${i.taken ? "TAKEN" : `PASSED${i.skip_reason && i.skip_reason !== "taken" ? ": " + esc(String(i.skip_reason).replaceAll("_", " ")) : ""}`}</span></header><p>${esc(i.why || i.setup || "")}</p><div class="idea-levels"><span>ENTRY ${price(i.entry)}</span><span>STOP ${price(i.stop)}</span><span>TARGET ${price(i.target)}</span><span class="${tone(i.expected_r)}">EV ${signed(i.expected_r,"R")}</span></div></article>`).join("") + watch.map(w => `<article class="idea-card"><header><h3>${esc(base(w.symbol))} WATCH LEVEL</h3><span class="tag">ARMED</span></header><p>${esc(w.why || "Price trigger")}</p><div class="idea-levels"><span>${w.above ? `ABOVE ${price(w.above)}` : `BELOW ${price(w.below)}`}</span></div></article>`).join("") || empty("No active hypotheses or watch levels");
  $("lessons-list").innerHTML = (d.claude?.lessons || []).slice().reverse().map(l => `<div class="lesson"><span class="tag ${l.status === "established" ? "positive" : ""}">${esc((l.status || "hypothesis").toUpperCase())} · ${(l.supports || []).length} for / ${(l.contradicts || []).length} against</span> ${esc(l.lesson || l)}</div>`).join("") || empty("Lessons appear after completed-trade reviews");
  $("session-timeline").innerHTML = (d.sessions || []).map(s => `<article class="session-card"><time>${time(s.ts)}</time><h3>${esc((s.actions || []).map(a => `${a.type} ${base(a.symbol)}`).join(", ") || "No trade")}</h3><p>${esc((s.summary || s.reason || "").slice(0,180))}</p></article>`).join("") || empty("No sessions recorded");
}

function openReviews(session) {
  const reviews = session.open_reviews || [];
  if (!reviews.length) return "";
  return `<div class="narrative-view" style="margin-top:9px"><span class="eyebrow">OPEN TRADES AND ORDERS: DECISIONS</span><table><tbody>${reviews.map(v => `<tr><td><b>${esc(base(v.symbol))}</b> <span class="muted">${esc(v.kind)}</span></td><td class="${v.decision === "close" ? "negative" : v.decision === "adjust" ? "warning" : "positive"}">${esc(v.decision)}</td><td>${v.idea_still_valid ? "idea valid" : `<span class="negative">idea broken</span>`}${v.new_time_limit_hours ? `, +${esc(v.new_time_limit_hours)}h` : ""}</td><td>${esc(v.note)}</td></tr>`).join("")}</tbody></table>${(session.review_problems || []).map(p => `<p class="negative">⚠ ${esc(p)}</p>`).join("")}</div>`;
}

function renderResearch(d) {
  const findings = d.research?.findings || [];
  $("research-findings").innerHTML = findings.map((finding,index) => `<div class="finding"><i>${String(index+1).padStart(2,"0")}</i><p>${esc(finding)}</p></div>`).join("") || empty("Research cards have not been generated");
  $("setup-tests").innerHTML = (d.setup_tests || []).map(t => `<article class="test-card"><header><h3>${esc(base(t.symbol))} · ${esc(t.tf)} · ${esc(t.trigger)}</h3><span class="expectancy ${tone(t.expectancy_r)}">${signed(t.expectancy_r,"R")}</span></header><p>${t.trades || 0} trades · ${t.random_entries ? `beats ${t.random_entries.beats_random_pct}% of random entries` : "no null comparison"}</p></article>`).join("") || empty("No recent setup tests");
  const usage = d.tool_usage || {tools:[],sessions:0};
  $("tool-session-count").textContent = `${usage.sessions || 0} sessions`;
  const max = Math.max(1, ...usage.tools.map(t => t.sessions || 0));
  $("tool-grid").innerHTML = usage.tools.map(t => `<article class="tool-card"><header><h3>${esc(t.tool)}</h3><span>${t.sessions || 0}</span></header><div class="tool-meter"><i style="width:${Math.max(3,100*(t.sessions||0)/max)}%"></i></div><small>${t.auto ? "AUTO-FED EACH SESSION" : `${t.calls || 0} calls · last ${ago(t.last)}`}</small></article>`).join("") || empty("Tool usage has not been recorded");
}

function renderPerformance(d) {
  const rows = (d.equity || []).filter(x => x.equity && x.btc);
  const startEquity = d.claude?.start_equity || rows[0]?.equity;
  const startBtc = d.claude?.start_btc || rows[0]?.btc;
  const mine = rows.map(x => 100 * (x.equity / startEquity - 1));
  const btc = rows.map(x => 100 * (x.btc / startBtc - 1));
  drawLine($("performance-chart"), mine, "#8c7dff", btc);
  const track = d.track_record || {};
  const all = track.all || {};
  $("scorecard").innerHTML = `<div class="score-hero"><div class="score-big"><small>Closed trades</small><b>${track.closed || 0}</b></div><div class="score-big"><small>Win rate</small><b>${num(all.win_rate_pct || 0,1)}%</b></div><div class="score-big"><small>Average R</small><b class="${tone(all.avg_r)}">${signed(all.avg_r,"R")}</b></div><div class="score-big"><small>Net P&L</small><b class="${tone(all.pnl_usdt)}">${signed(all.pnl_usdt," USDT")}</b></div></div><p class="score-summary">${all.targets || 0} targets · ${all.stops || 0} stops · ${all.trailed_stops || 0} trailed stops · ${track.open || 0} currently open</p>${groupTable("By intent", track.by_intent)}${groupTable("By setup type", track.by_setup_type)}${calibrationTable(track.calibration)}${excursionTable(track.excursions)}${skippedTable(track.skipped_ideas)}`;
  const recent = track.recent || [];
  $("trade-journal").innerHTML = recent.length ? `<table><thead><tr><th>Closed</th><th>Market</th><th>Direction</th><th>Intent</th><th>Outcome</th><th class="num">R</th><th class="num">P&L</th><th class="num">Hours</th></tr></thead><tbody>${recent.map(t => `<tr><td>${time(t.closed)}</td><td><b>${esc(base(t.symbol))}</b></td><td class="${t.side === "long" ? "positive" : "negative"}">${esc(t.side)}</td><td>${esc(t.intent || "—")}</td><td>${esc(t.how || "—")}</td><td class="num ${tone(t.r)}">${signed(t.r,"R")}</td><td class="num ${tone(t.pnl_usdt)}">${signed(t.pnl_usdt)}</td><td class="num">${num(t.hours,1)}</td></tr>`).join("")}</tbody></table>` : empty("Completed trades will appear here");
  const verdicts = d.review?.verdicts || [];
  const verdictHtml = verdicts.length ? `<table><thead><tr><th>Setup</th><th>Verdict</th><th>When</th><th>Evidence</th></tr></thead><tbody>${verdicts.map(v => `<tr><td><b>${esc(v.setup_type)}</b></td><td class="${v.verdict === "conviction" ? "positive" : v.verdict === "drop" ? "negative" : ""}">${esc(String(v.verdict).replace("_", " "))}</td><td>${esc(v.conditions)}</td><td>${esc(v.evidence)}</td></tr>`).join("")}</tbody></table>` : "";
  const r = d.review || {};
  const reviewNote = `<p class="muted">Last self-review: ${r.last_at ? `${time(r.last_at)} (${ago(r.last_at)})` : "never"} · ${r.closed_since || 0} trades finished since then · ${r.due ? `<b class="warning">review due now: ${esc(r.due)}</b>` : "next review: weekly with 5+ new finished trades, or at 20"}</p>`;
  $("playbook").innerHTML = reviewNote + verdictHtml + `<div>${esc(d.playbook ? d.playbook.replace(/^<!--.*-->\n/, "") : "The playbook will be written after enough completed trades are available for review.")}</div>`;
}

function groupTable(title, groups) {
  const rows = Object.entries(groups || {});
  if (!rows.length) return "";
  return `<div class="score-group"><span class="eyebrow">${esc(title)}</span><table><thead><tr><th></th><th class="num">Trades</th><th class="num">Win</th><th class="num">Avg R</th><th class="num">USDT</th></tr></thead><tbody>${rows.map(([key, g]) => `<tr><td>${esc(base(key))}</td><td class="num">${g.trades}</td><td class="num">${g.win_rate_pct}%</td><td class="num ${tone(g.avg_r)}">${signed(g.avg_r, "R")}</td><td class="num ${tone(g.pnl_usdt)}">${signed(g.pnl_usdt)}</td></tr>`).join("")}</tbody></table></div>`;
}
function calibrationTable(rows) {
  if (!(rows || []).length) return "";
  return `<div class="score-group"><span class="eyebrow">Are Claude's odds honest?</span><table><thead><tr><th>It said</th><th class="num">Target hit</th><th class="num">Trades</th></tr></thead><tbody>${rows.map(c => `<tr><td>${c.avg_said_pct}%</td><td class="num">${c.target_hit_pct}%</td><td class="num">${c.trades}</td></tr>`).join("")}</tbody></table></div>`;
}

function excursionTable(x) {
  if (!x || !x.trades) return "";
  return `<div class="score-group"><span class="eyebrow">How far trades went while open</span><table><tbody><tr><td>Best point in favour (avg)</td><td class="num positive">+${num(x.avg_mfe_r,2)}R</td></tr><tr><td>Worst point against (avg)</td><td class="num negative">-${num(x.avg_mae_r,2)}R</td></tr><tr><td>Were ahead by 1R at some point</td><td class="num">${x.reached_1r} of ${x.trades}</td></tr><tr><td>Got 80% of the way to target</td><td class="num">${x.got_80pct_to_target} of ${x.trades}</td></tr><tr><td>Losers that were first ahead 0.5R+</td><td class="num">${x.losers_first_up_half_r} of ${x.losers}</td></tr></tbody></table></div>`;
}
function skippedTable(groups) {
  const rows = Object.entries(groups || {});
  if (!rows.length) return "";
  return `<div class="score-group"><span class="eyebrow">Skipped ideas in hindsight (24h, after costs)</span><table><thead><tr><th>Skip reason</th><th class="num">Ideas</th><th class="num">Filled</th><th class="num">Target 1st</th><th class="num">Stop 1st</th><th class="num">Avg R</th></tr></thead><tbody>${rows.map(([k, g]) => `<tr><td>${esc(String(k).replaceAll("_", " "))}</td><td class="num">${g.ideas}</td><td class="num">${g.filled}</td><td class="num">${g.target_first}</td><td class="num">${g.stop_first}</td><td class="num ${tone(g.avg_r)}">${g.avg_r == null ? "—" : signed(g.avg_r, "R")}</td></tr>`).join("")}</tbody></table></div>`;
}

function renderSystem(d) {
  const accountOk = !!d.account && !d.account_error && !(d.account.errors || []).length;
  const accountFresh = !!d.last?.account && (d.now || Date.now()) - d.last.account < 180000;   // read in the last 3 min
  const verified = accountOk && accountFresh;          // protection is only "verified" on a fresh, complete read
  const warnings = d.unprotected || [];
  const protectedOk = verified && !warnings.length;
  const protectionText = !verified ? "NOT VERIFIED: account not read" : warnings.length ? `${warnings.length} warning(s)` : "All protected";
  const paused = d.claude?.paused_until > Date.now();
  const items = [
    ["Binance API", accountOk ? "Connected" : "Degraded", accountOk ? "ok" : "bad", "B"],
    ["Market data", d.prices?.length ? `${d.prices.length} markets live` : "Waiting", d.prices?.length ? "ok" : "warn", "M"],
    ["Claude runtime", paused ? "Usage paused" : d.claude_busy ? "Active session" : "Available", paused ? "warn" : "ok", "A"],
    ["Position protection", protectionText, protectedOk ? "ok" : "bad", "S"],
    ["Dashboard engine", d.status === "running" ? "Running" : "Starting", d.status === "running" ? "ok" : "warn", "E"],
    (() => { const age = d.last?.prices && d.now ? Math.max(0, Math.round((d.now - d.last.prices) / 1000)) : null;
             return ["Price data", age == null ? "Waiting" : `updated ${age}s ago`, age == null || age > 120 ? "warn" : "ok", "T"]; })()
  ];
  $("health-grid").innerHTML = items.map(([name,status,kind,icon]) => `<div class="health-item ${kind === "ok" ? "" : kind}"><span class="health-icon">${icon}</span><div><b>${name}</b><small>${status}</small></div></div>`).join("");
  $("safety-title").textContent = protectedOk ? "Protection verified" : verified ? "Protection warning" : "Protection not verified";
  $("safety-copy").textContent = protectedOk ? "Every position has its stop on Binance (checked on the latest account read)."
    : verified ? warnings.join(" · ")
    : `The Binance account could not be read ${d.last?.account ? "since " + ago(d.last.account) : "yet"}${d.account_error ? ` (${d.account_error})` : ""}: protection cannot be confirmed right now. Stops already on Binance still work.`;
  $("system-events").innerHTML = eventRows(d.events || [], 80);
  renderPermissionControls(d);
  const missing = d.live_missing || [];
  $("live-readiness").innerHTML = missing.map((item,index) => `<div class="readiness-item"><i>${index+1}</i><p>${esc(item)}</p></div>`).join("") || `<div class="readiness-item"><i class="positive">✓</i><p>All configured live-readiness gates are satisfied.</p></div>`;
}

function permissionMarkup(d, drawer = false) {
  const p = d.permission || {};
  const hasOpen = !!((d.account?.perp?.positions || []).length || (d.pending || []).length || (d.account?.spot?.holdings || []).some(h => h.value_usdt >= 10));
  return `<div class="control-block"><header><div><h3>Autonomous trading</h3><p>${p.trading ? `Claude may open and manage ${esc(p.account)} trades.` : "Suggestions only. No new orders may be placed."}</p></div><button class="toggle ${p.trading ? "on" : ""}" data-control="trading" aria-label="Toggle autonomous trading"></button></header></div><div class="control-block"><header><div><h3>Manage open positions</h3><p>Allow closes and protection changes while new trading is off.</p></div><button class="toggle ${p.manage_open ? "on" : ""}" data-control="manage" ${!hasOpen ? "disabled" : ""}></button></header></div><div class="control-block"><header><div><h3>Account environment</h3><p>Current execution account: <b>${esc(String(p.account || "demo").toUpperCase())}</b></p></div><button class="secondary-action compact" data-control="account">${p.account === "live" ? "Use demo" : "Request live"}</button></header></div>${drawer ? `<div class="drawer-actions"><button class="primary-action" data-control="session">Run market inspection <span>↗</span></button><button class="secondary-action" data-control="review">Run self-review</button><button class="danger-action" data-control="emergency">Emergency stop and flatten</button></div>` : ""}`;
}
function wireControls(root, d) {
  root.querySelectorAll("[data-control]").forEach(button => button.onclick = () => {
    const p = d.permission || {};
    const control = button.dataset.control;
    if (control === "trading") {
      if (p.trading) return post("/api/permission", {trading:false, account:p.account});
      confirmAction("Enable autonomous trading?", `Claude will be allowed to place trades on the ${String(p.account).toUpperCase()} account without per-order confirmation.`, "Enable trading", () => post("/api/permission", {trading:true, account:p.account}));
    } else if (control === "manage") {
      if (p.manage_open) return post("/api/permission", {manage_open:false, account:p.account});
      confirmAction("Allow position management?", "Claude may close open positions and move their stops or targets, but may not open new trades.", "Allow management", () => post("/api/permission", {manage_open:true, account:p.account}), false);
    } else if (control === "account") {
      if (p.account === "live") return post("/api/permission", {trading:false,account:"demo"});
      const typed = prompt("Switching to the LIVE account means real money.\nType LIVE to confirm:");
      if (typed === "LIVE") post("/api/permission", {trading:false, account:"live", confirm:"LIVE"});
      else if (typed !== null) toast("Not switched", "You must type LIVE exactly to switch to real money.", true);
    } else if (control === "session") askAI();
    else if (control === "review") reviewAI();
    else if (control === "emergency") emergencyStop();
  });
}
function renderPermissionControls(d) {
  $("permission-controls").innerHTML = permissionMarkup(d);
  wireControls($("permission-controls"), d);
  $("drawer-content").innerHTML = permissionMarkup(d, true);
  wireControls($("drawer-content"), d);
}

function renderPage(d, page = activePage) {
  if (page === "command") renderCommand(d);
  else if (page === "markets") renderMarkets(d);
  else if (page === "positions") renderPositions(d);
  else if (page === "brain") renderBrain(d);
  else if (page === "research") renderResearch(d);
  else if (page === "performance") renderPerformance(d);
  else if (page === "system") renderSystem(d);
  else if (page === "strategies") renderStrategies(d);
}

function renderModes(d) {
  const c = d.controls || {claude_pace: "normal", strategies: {}};
  const trading = d.permission?.trading;
  const live = (d.strategies?.list || []).filter(x => String(x.status).startsWith("live") && !x.owner_paused);
  const lim = c.strategies || {};
  $("mode-note").textContent = trading ? "Trading ON (demo)" : "Trading OFF: Claude only suggests until you switch it on";
  $("mode-cards").className = "mode-cards two";
  $("mode-cards").innerHTML = `<div class="mode-card active"><b>Claude, the trader</b><small>Reads the market, picks entries, stops and targets, chooses or invents the strategy for each trade, and manages open trades. How often it looks:</small><span class="pace">${["normal", "fast"].map(p => `<button data-pace="${p}" class="${c.claude_pace === p ? "on" : ""}">${p === "normal" ? "Normal (15-60 min)" : "Fast (≤15 min)"}</button>`).join("")}</span></div>`
    + `<div class="mode-card ${live.length && lim.enabled ? "active" : ""}" role="button" tabindex="0" data-route="strategies"><b>Claude's own strategies</b><small>Strategies Claude wrote as code, tested and deployed. They trade by themselves on every new bar, within your limits.</small><div class="mode-state">${lim.enabled === false ? "SWITCHED OFF BY YOU" : live.length ? `${live.length} LIVE: ${live.map(x => esc(x.name)).join(", ")}` : "NONE LIVE YET"} · open the Strategies page →</div></div>`;
  $("mode-cards").querySelectorAll("[data-pace]").forEach(b => b.onclick = event => {
    event.stopPropagation();
    if (b.dataset.pace === c.claude_pace) return;
    if (b.dataset.pace === "fast") confirmAction("Fast pace for Claude?", "Claude looks at least every 15 minutes instead of 15-60. That uses your Claude plan's limit much faster: when the limit is reached Claude pauses until it resets.", "Use fast pace", () => post("/api/pace", {pace: "fast"}), false);
    else post("/api/pace", {pace: "normal"});
  });
}

const LIMIT_LABELS = {enabled: "Strategies may trade", max_risk_pct: "Max risk per trade (% of equity)", daily_loss_pct: "Daily loss stop, all strategies (% of equity)", max_open: "Max open strategy positions", max_live: "Max live strategies", max_leverage: "Max leverage"};
let limitsSig = "";

function recentTrades(rows) {
  if (!(rows || []).length) return empty("No finished strategy trades yet");
  return `<div class="score-group"><table><thead><tr><th>Strategy</th><th>Coin</th><th>Side</th><th>How</th><th class="num">R</th><th class="num">USDT</th><th class="num">When</th></tr></thead><tbody>${rows.map(o => `<tr><td>${esc(o.setup_type)}</td><td>${esc(base(o.symbol))}</td><td class="${o.side === "long" ? "positive" : "negative"}">${esc(o.side)}</td><td>${esc(o.how)}</td><td class="num ${tone(o.r)}">${o.r == null ? "—" : signed(o.r, "R")}</td><td class="num ${tone(o.pnl_usdt)}">${signed(o.pnl_usdt)}</td><td class="num">${time(o.closed)}</td></tr>`).join("")}</tbody></table></div>`;
}

function strategyCard(x) {
  const bt = x.backtest || {}, t = bt.total || {}, oos = bt.out_of_sample || {}, lv = x.live || {};
  const isLive = String(x.status).startsWith("live");
  const gate = !x.backtest ? `<span class="muted">not backtested yet</span>` : bt.passes ? `<span class="gate-ok">passes the gate</span>${bt.current ? "" : " <span class='gate-no'>(file changed since)</span>"}` : `<span class="gate-no">fails the gate: ${esc((bt.gate_failures || []).join("; "))}</span>`;
  const btLine = x.backtest ? `Backtest ${time(bt.ts)}: ${t.trades || 0} trades, ${signed(t.avg_r, "R")} avg after costs (${signed(t.gross_avg_r, "R")} before), win ${t.win_pct ?? "—"}%, profit factor ${t.profit_factor ?? "—"}, beats ${t.beats_random_pct ?? "—"}% of random timings, out of sample ${oos.trades || 0} trades ${signed(oos.avg_r, "R")}, positive on ${t.coins_positive ?? 0}/${t.coins ?? 0} coins. Backtests run so far: ${x.backtests_run || 0}${(x.backtests_run || 0) > 10 ? " (many attempts: a pass may be luck)" : ""}.` : "";
  const ho = x.holdout || {}, hl = x.holdout_last;
  const holdoutLine = `<br>Hidden holdout (latest 20%, never shown to Claude): ${hl ? `${hl.passed ? '<b class="gate-ok">passed</b>' : '<b class="gate-no">failed</b>'} on ${time(hl.ts)}${hl.total ? ` · ${hl.total.trades || 0} trades, ${signed(hl.total.avg_r, "R")} avg, profit factor ${hl.total.profit_factor ?? "—"}` : ""}${hl.error ? ` · ${esc(hl.error)}` : ""}` : "not tested yet"} · checks used ${ho.checks || 0}/${ho.max || 3}`;
  const h = x.health;
  const healthLine = h ? `<br>Decay monitor: <b class="${h.state === "paused" ? "gate-no" : h.state === "reduced" ? "gate-no" : "gate-ok"}">${esc(h.state.toUpperCase())}</b> · ${esc(h.reason || "")}${h.size_factor != null && h.size_factor < 1 && h.size_factor > 0 ? " · trading at half size" : ""}` : "";
  const actions = isLive ? `<button class="secondary-action compact" data-strat="${esc(x.name)}" data-act="${x.owner_paused || h?.state === "paused" ? "resume" : "pause"}">${x.owner_paused || h?.state === "paused" ? "Resume" : "Pause"}</button><button class="secondary-action compact" data-strat="${esc(x.name)}" data-act="retire">Retire</button>` : "";
  return `<div class="strategy-card"><header><div><h3>${esc(x.name)} <span class="tag">${esc(x.owner_paused ? "PAUSED BY YOU" : String(x.status).toUpperCase())}</span></h3><div class="meta">${esc(x.description || "")}<br>${esc(x.timeframe || "")} · ${esc((x.coins || []).map(base).join(", "))}${x.risk_pct ? ` · ${x.risk_pct}% risk per trade` : ""}${x.deploy_why ? `<br>Why deployed: ${esc(x.deploy_why)}` : ""}${x.retire_why ? `<br>Why retired: ${esc(x.retire_why)}` : ""}${x.last_error ? `<br><span class="gate-no">Last error: ${esc(x.last_error)}</span>` : ""}</div></div><div class="card-actions">${actions}</div></header><div class="meta">${btLine} ${gate}${lv.trades ? `<br>Live: ${lv.trades} trades, win ${lv.win_rate_pct}%, ${signed(lv.avg_r, "R")} avg, ${signed(lv.pnl_usdt, " USDT")}` : ""}${holdoutLine}${healthLine}</div>${x.code ? `<details><summary>Show the code</summary><div class="code-view">${esc(x.code)}</div></details>` : ""}</div>`;
}

function diffHtml(diff) {
  return esc(diff || "").split("\n").map(l => l.startsWith("+") && !l.startsWith("+++") ? `<span class="add">${l}</span>` : l.startsWith("-") && !l.startsWith("---") ? `<span class="del">${l}</span>` : l).join("\n");
}

function proposalCard(p) {
  const waiting = p.status === "waiting";
  return `<div class="proposal-card"><header><div><h3>${esc(p.title)} <span class="tag">${esc(p.status.toUpperCase())}</span></h3><div class="meta">${time(p.ts)} · ${esc((p.files || []).join(", "))} · tests <b class="${p.tests_passed ? "gate-ok" : "gate-no"}">${p.tests_passed ? "pass" : "FAIL"}</b>${(p.changes_tests || []).length ? ` · <b class="gate-no">CHANGES TESTS: ${esc(p.changes_tests.join(", "))} (check the tests were not weakened)</b>` : ""}${p.note ? ` · your note: ${esc(p.note)}` : ""}</div></div><div class="card-actions">${waiting ? `<button class="secondary-action compact" data-prop="${esc(p.id)}" data-act="approve">Approve</button><button class="secondary-action compact" data-prop="${esc(p.id)}" data-act="reject">Reject</button>` : ""}</div></header><div class="meta">${esc(p.why)}</div>${p.diff ? `<details><summary>Show the change</summary><div class="code-view">${diffHtml(p.diff)}</div></details>` : ""}<details><summary>Test output</summary><div class="code-view">${esc(p.test_output || "")}</div></details></div>`;
}

function renderStrategies(d) {
  const s = d.strategies || {}, lim = d.controls?.strategies || {}, trading = d.permission?.trading;
  const list = s.list || [];
  $("runner-status").textContent = lim.enabled === false ? "SWITCHED OFF" : s.stopped_today ? "STOPPED FOR TODAY (daily loss)" : trading ? "RUNNING" : "TRADING OFF";
  const sc = s.scorecard?.all || {};
  $("runner-panel").innerHTML = `<div class="bot-stats"><div><small>Strategies</small><b>${list.length}</b></div><div><small>Live</small><b>${list.filter(x => String(x.status).startsWith("live")).length}</b></div><div><small>Open positions</small><b>${(s.open || []).length}</b></div><div><small>Today</small><b class="${tone(s.today_usdt)}">${signed(s.today_usdt, " USDT")}</b></div></div><p class="bot-copy">Claude writes strategies as code, backtests them (after costs, against random timings, with an out-of-sample check) and deploys the ones that pass your gate: ${esc(Object.entries(s.gate || {}).map(([k, v]) => `${k.replaceAll("_", " ")} ${v}`).join(", "))}. All strategy trades together: ${s.scorecard?.closed || 0} closed, ${signed(sc.pnl_usdt, " USDT")}.</p>`;
  const hostS = $("strategy-list");
  if (!hostS.querySelector("details[open]")) hostS.innerHTML = list.map(strategyCard).join("") || empty("Claude has not written a strategy yet. It writes one when it sees a repeatable edge.");
  hostS.querySelectorAll("[data-strat]").forEach(b => b.onclick = () => {
    const name = b.dataset.strat, act = b.dataset.act;
    if (act === "retire") confirmAction(`Retire ${name}?`, "It stops opening trades. Open trades keep their stops and targets and close as planned.", "Retire", () => post("/api/strategy", {name, action: "retire"}));
    else post("/api/strategy", {name, action: act});
  });
  const props = d.proposals || [];
  $("proposal-count").textContent = props.filter(p => p.status === "waiting").length;
  const hostP = $("proposal-list");
  if (!hostP.querySelector("details[open]")) hostP.innerHTML = props.map(proposalCard).join("") || empty("No code changes proposed yet.");
  hostP.querySelectorAll("[data-prop]").forEach(b => b.onclick = () => {
    const id = b.dataset.prop;
    if (b.dataset.act === "approve") confirmAction("Approve this code change?", "The changed files are written into the tool now. Restart the dashboard to load them. Check the diff and the test result first.", "Approve and apply", () => post("/api/proposal", {id, action: "approve"}), false);
    else { const note = prompt("Why reject it? (optional, Claude sees this)") || ""; post("/api/proposal", {id, action: "reject", note}); }
  });
  $("strategy-trades").innerHTML = recentTrades(s.recent);
  const sig = JSON.stringify(lim), host = $("strategy-limits");
  if (sig !== limitsSig && !host.contains(document.activeElement)) {
    limitsSig = sig;
    const b = s.bounds || {};
    host.innerHTML = `<form class="bot-form">${Object.entries(lim).map(([k, v]) => k === "enabled" ? `<label>${LIMIT_LABELS[k]}<select name="${k}"><option value="true" ${v ? "selected" : ""}>Yes</option><option value="false" ${!v ? "selected" : ""}>No (all strategies stop opening trades)</option></select></label>` : `<label>${LIMIT_LABELS[k] || k}${b[k] ? ` (${b[k][0]}-${b[k][1]})` : ""}<input name="${k}" type="number" step="any" value="${esc(v)}"></label>`).join("")}<button class="secondary-action" type="submit">Save limits</button></form>`;
    host.querySelector("form").onsubmit = async event => {
      event.preventDefault();
      const settings = {};
      new FormData(event.target).forEach((v, k) => { settings[k] = k === "enabled" ? v === "true" : v; });
      if (await post("/api/strategy-limits", {settings})) limitsSig = "";
    };
  }
}

async function refresh() {
  try {
    const response = await fetch("/api/state", {cache:"no-store"});
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const next = await response.json();
    state = next;
    lastFetchAt = Date.now();
    $("connection-dot").className = "signal-dot online";
    $("connection-label").textContent = "Desk online";
    renderTop(next);
    tickTimer();
    renderAI(next);
    renderPermissionControls(next);
    renderPage(next);
    if (firstLoad) {
      firstLoad = false;
      $("loader").classList.add("done");
    }
  } catch (error) {
    $("connection-dot").className = "signal-dot offline";
    $("connection-label").textContent = "Connection lost";
    $("data-age").textContent = "Is the dashboard running?";
    if (firstLoad) $("loader").querySelector("p").textContent = "Waiting for the trading engine";
  }
}

function marketField() {
  const canvas = $("market-field");
  const ctx = canvas.getContext("2d");
  let points = [];
  function resize() {
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = innerWidth * ratio; canvas.height = innerHeight * ratio;
    ctx.setTransform(ratio,0,0,ratio,0,0);
    points = Array.from({length:Math.min(55,Math.floor(innerWidth/24))}, () => ({x:Math.random()*innerWidth,y:Math.random()*innerHeight,vx:(Math.random()-.5)*.08,vy:(Math.random()-.5)*.08}));
  }
  let last = 0;
  function frame(now = 0) {
    requestAnimationFrame(frame);
    if (document.hidden || now - last < 50) return;   // ~20 fps, nothing while the tab is hidden
    last = now;
    ctx.clearRect(0,0,innerWidth,innerHeight);
    for (const p of points) { p.x+=p.vx; p.y+=p.vy; if(p.x<0||p.x>innerWidth)p.vx*=-1; if(p.y<0||p.y>innerHeight)p.vy*=-1; }
    for(let i=0;i<points.length;i++) for(let j=i+1;j<points.length;j++) { const a=points[i],b=points[j],dx=a.x-b.x,dy=a.y-b.y,dist=Math.hypot(dx,dy); if(dist<135){ctx.beginPath();ctx.moveTo(a.x,a.y);ctx.lineTo(b.x,b.y);ctx.strokeStyle=`rgba(98,225,255,${.055*(1-dist/135)})`;ctx.stroke();} }
    for(const p of points){ctx.beginPath();ctx.arc(p.x,p.y,1,0,Math.PI*2);ctx.fillStyle="rgba(140,125,255,.15)";ctx.fill();}
  }
  addEventListener("resize",resize); resize();
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  frame();
}

navigate(location.pathname.slice(1) || "command", false);
marketField();
refresh();
setInterval(refresh, 5000);
