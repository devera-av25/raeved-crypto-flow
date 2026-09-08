from fastapi.responses import HTMLResponse


def dashboard_html() -> HTMLResponse:
    return HTMLResponse(r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Raeved Signal Intelligence</title>
<script src="https://s3.tradingview.com/tv.js"></script>
<style>
:root{color-scheme:dark;--bg:#070a12;--panel:#0d1422;--panel2:#111b2e;--line:#24314a;--text:#edf3ff;--muted:#8393ad;--accent:#7481ff;--good:#45d6a4;--bad:#ff6a80;--warn:#f1c45c}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(circle at 15% -10%,rgba(116,129,255,.16),transparent 32%),var(--bg);color:var(--text);font:14px/1.4 Inter,system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}button,input,select,textarea{font:inherit}.app{max-width:1680px;margin:auto;padding:18px 22px 50px}.top{display:flex;justify-content:space-between;gap:16px;align-items:center;border-bottom:1px solid var(--line);padding-bottom:15px}.brand{display:flex;gap:11px;align-items:center}.logo{width:42px;height:42px;border-radius:12px;background:linear-gradient(145deg,#7d89ff,#4858d4);display:grid;place-items:center;font-weight:900}.brand h1{font-size:18px;margin:0}.sub{color:var(--muted);font-size:12px;margin-top:2px}.health{display:flex;gap:8px;align-items:center;border:1px solid var(--line);border-radius:999px;padding:8px 11px;color:var(--muted);font-size:12px}.dot{width:8px;height:8px;border-radius:50%;background:var(--good)}.dot.bad{background:var(--bad)}
.nav{display:flex;gap:5px;overflow:auto;margin:14px 0 11px}.tab{border:0;background:transparent;color:var(--muted);padding:9px 12px;border-radius:8px;cursor:pointer;white-space:nowrap}.tab.active{background:rgba(116,129,255,.14);box-shadow:inset 0 0 0 1px rgba(116,129,255,.28);color:#fff}.count{font-size:10px;margin-left:4px;color:#9ca8ff}.toolbar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;background:rgba(13,20,34,.72);border:1px solid var(--line);padding:9px;border-radius:11px;margin-bottom:12px}.label{font-size:10px;text-transform:uppercase;letter-spacing:.07em;color:var(--muted)}.seg{display:flex;border:1px solid var(--line);padding:3px;border-radius:8px;background:#080e19}.seg button{border:0;background:transparent;color:var(--muted);padding:6px 8px;border-radius:6px;cursor:pointer}.seg button.active{background:#1a253b;color:#fff}.control{height:34px;background:#080e19;color:var(--text);border:1px solid var(--line);border-radius:8px;padding:0 9px}.grow{flex:1}.updated{color:var(--muted);font-size:11px}.page{display:none}.page.active{display:block}.card,.kpi{background:linear-gradient(180deg,rgba(17,27,46,.95),rgba(12,18,31,.97));border:1px solid var(--line);border-radius:12px}.card{margin-bottom:11px}.head{display:flex;justify-content:space-between;gap:12px;align-items:flex-start;padding:13px 14px 8px}.title{font-weight:750}.desc{color:var(--muted);font-size:11px;margin-top:2px}.tablewrap{overflow:auto;max-height:clamp(380px,62vh,660px);border-top:1px solid rgba(36,49,74,.65);scrollbar-width:thin;scrollbar-color:rgba(116,129,255,.35) rgba(8,14,26,.6)}.tablewrap::-webkit-scrollbar{width:6px;height:6px}.tablewrap::-webkit-scrollbar-track{background:rgba(8,14,26,.6)}.tablewrap::-webkit-scrollbar-thumb{background:rgba(116,129,255,.35);border-radius:4px}.tablewrap::-webkit-scrollbar-thumb:hover{background:rgba(116,129,255,.6)}.grid2 .tablewrap{max-height:380px}.date-range-wrap{display:inline-flex;gap:5px;align-items:center}.control[type="date"]{min-width:125px;padding:0 7px;color-scheme:dark}table{border-collapse:collapse;width:100%;min-width:1040px}th,td{padding:9px 10px;border-bottom:1px solid rgba(36,49,74,.48);text-align:left;vertical-align:middle}th{position:sticky;top:0;background:#10192a;color:#7788a5;text-transform:uppercase;letter-spacing:.06em;font-size:10px;z-index:3;box-shadow:0 1px 0 rgba(36,49,74,.65)}th.sortable{cursor:pointer;user-select:none;transition:background .15s,color .15s;white-space:nowrap}th.sortable:hover{background:#16243b;color:#fff}th.sortable.sorted{color:#c2cbff;background:#131e33}.sort-icon{display:inline-block;margin-left:4px;font-size:9px;opacity:.28;transition:opacity .15s,color .15s;vertical-align:middle}th.sortable:hover .sort-icon{opacity:.75}th.sortable.sorted .sort-icon{opacity:1;color:var(--accent)}td{font-size:12px;color:#dbe5f4}tr.clickable-row{cursor:pointer}tr:hover td{background:rgba(255,255,255,.025)}tr.row-selected td{background:rgba(116,129,255,.12)!important}.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}.bold{font-weight:750}.source{color:#a7b1ff}.side{display:inline-flex;padding:3px 7px;border-radius:6px;font-size:10px;font-weight:850}.LONG{background:rgba(69,214,164,.12);color:var(--good)}.SHORT{background:rgba(255,106,128,.12);color:var(--bad)}.NONE{background:rgba(131,147,173,.12);color:#9aa8bc}.classbadge{display:inline-grid;place-items:center;width:26px;height:24px;border-radius:7px;background:rgba(116,129,255,.13);color:#aeb7ff;font-weight:850}.good{color:var(--good)}.bad{color:var(--bad)}.warn{color:var(--warn)}.statusSelect,.reasonSelect,.stateSelect{background:#08101c;color:var(--text);border:1px solid var(--line);border-radius:7px;padding:6px 7px}.statusSelect.traded,.stateSelect.closed{border-color:rgba(69,214,164,.35)}.statusSelect.ignored{border-color:rgba(255,106,128,.3)}.evidence{font-size:10px;color:#aab5c8;white-space:nowrap}.verify{color:var(--warn);font-size:10px}.empty{padding:36px;color:var(--muted);text-align:center}.kpis{display:grid;grid-template-columns:repeat(6,minmax(130px,1fr));gap:9px;margin-bottom:11px}.kpi{padding:12px}.klabel{text-transform:uppercase;letter-spacing:.06em;font-size:10px;color:var(--muted)}.kvalue{font-size:21px;font-weight:800;margin-top:4px}.grid2{display:grid;grid-template-columns:1fr 1fr;gap:11px}.settings{padding:15px}.formgrid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:11px}.field.full{grid-column:1/-1}.field label{display:block;color:#9eacc2;font-size:11px;margin-bottom:5px}.field input,.field textarea,.field select{width:100%;background:#080e19;color:var(--text);border:1px solid var(--line);border-radius:8px;padding:9px}.field textarea{min-height:115px;resize:vertical}.help{font-size:10px;color:#687a96;margin-top:4px}.ageRow{display:grid;grid-template-columns:1fr 130px;gap:7px}.btn{border:1px solid var(--line);background:#101a2c;color:var(--text);padding:9px 12px;border-radius:8px;cursor:pointer}.btn.primary{border:0;background:linear-gradient(135deg,#7481ff,#5261d7);font-weight:750}.actions{display:flex;gap:8px;align-items:center;margin-top:13px}.saveStatus{font-size:11px;color:var(--muted)}a{color:inherit;text-decoration:none}a:hover{text-decoration:underline}.hidden{display:none!important}
.trade-btn-sm{padding:4px 9px;font-size:10px;border-radius:6px;background:rgba(116,129,255,.18);color:#b2bdff;border:1px solid rgba(116,129,255,.35);cursor:pointer;font-weight:750;transition:all .15s}
.trade-btn-sm:hover{background:var(--accent);color:#fff;border-color:var(--accent)}
.drawer-overlay{position:fixed;inset:0;background:rgba(0,0,0,.68);backdrop-filter:blur(3px);opacity:0;pointer-events:none;transition:opacity .25s ease;z-index:900}
.drawer-overlay.active{opacity:1;pointer-events:auto}
.trade-drawer{position:fixed;top:0;right:0;bottom:0;width:560px;max-width:100vw;background:#0b111e;border-left:1px solid var(--line);box-shadow:-10px 0 40px rgba(0,0,0,.7);transform:translateX(100%);transition:transform .28s cubic-bezier(.16,1,.3,1),width .25s ease;z-index:1000;display:flex;flex-direction:column}
.trade-drawer.active{transform:translateX(0)}
.trade-drawer.expanded{width:min(1240px,96vw);border-left:1px solid rgba(116,129,255,.4);box-shadow:0 0 60px rgba(116,129,255,.18)}
.drawer-header{display:flex;justify-content:space-between;align-items:center;padding:14px 18px;border-bottom:1px solid var(--line);background:#0d1422}
.drawer-title-group{display:flex;align-items:center;gap:10px}
.drawer-title-group h2{margin:0;font-size:17px;letter-spacing:.02em}
.drawer-actions{display:flex;gap:6px;align-items:center}
.btn-icon{width:32px;height:32px;border-radius:8px;border:1px solid var(--line);background:#101a2c;color:var(--text);display:grid;place-items:center;cursor:pointer;font-size:13px;transition:background .15s}
.btn-icon:hover{background:#1a2842;color:#fff}
.drawer-body{flex:1;overflow-y:auto;padding:16px;display:flex;flex-direction:column;gap:14px}
.drawer-chart-card{background:#0e1626;border:1px solid var(--line);border-radius:12px;overflow:hidden;display:flex;flex-direction:column}
.chart-header{display:flex;justify-content:space-between;align-items:center;padding:10px 14px;border-bottom:1px solid rgba(36,49,74,.6);font-size:11px}
.chart-wrapper{height:340px;width:100%;position:relative;background:#080d16}
.trade-drawer.expanded .chart-wrapper{height:460px}
.drawer-section{background:linear-gradient(180deg,rgba(17,27,46,.85),rgba(12,18,31,.9));border:1px solid var(--line);border-radius:12px;padding:14px}
.drawer-section-title{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin-bottom:11px;font-weight:750}
.stat-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.stat-box{background:#080e1a;border:1px solid rgba(36,49,74,.6);border-radius:8px;padding:9px 10px}
.stat-label{font-size:10px;text-transform:uppercase;color:var(--muted);letter-spacing:.05em}
.stat-val{font-size:13px;font-weight:700;margin-top:3px}
.tp-ladder-wrap{margin-top:10px;padding-top:10px;border-top:1px solid rgba(36,49,74,.6)}
.tp-ladder{display:flex;flex-wrap:wrap;gap:6px}
.tp-badge{background:rgba(69,214,164,.12);border:1px solid rgba(69,214,164,.3);color:var(--good);padding:4px 8px;border-radius:6px;font-size:11px}
.provenance-card{background:#080e19;border:1px solid rgba(36,49,74,.6);border-radius:8px;padding:11px;font-size:12px}
.prov-header{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;font-size:11px}
.prov-time{color:var(--muted)}
.prov-ext-link{color:var(--accent);font-size:11px}
.prov-text{white-space:pre-wrap;color:#c9d6e8;line-height:1.45;max-height:120px;overflow-y:auto;background:rgba(0,0,0,.3);padding:9px;border-radius:6px;font-size:12px}
.prov-images{display:flex;gap:7px;margin-top:8px;flex-wrap:wrap}
.prov-thumb{max-height:85px;border-radius:6px;border:1px solid var(--line);cursor:pointer;transition:transform .15s}
.prov-thumb:hover{transform:scale(1.05)}
.slip-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.slip-field label{display:block;font-size:10px;color:var(--muted);text-transform:uppercase;margin-bottom:4px;letter-spacing:.05em}
.slip-seg{display:flex;gap:2px}
.slip-seg button{flex:1;padding:5px 6px;font-size:11px}
.slip-summary{background:#080e1a;border:1px solid rgba(36,49,74,.6);border-radius:8px;padding:10px 12px;margin-top:10px;display:flex;flex-direction:column;gap:5px;font-size:11px}
.slip-summary-row{display:flex;justify-content:space-between}
.slip-actions{display:flex;gap:8px;margin-top:12px}
.slip-actions .btn{flex:1;text-align:center}
.binance-btn{background:#f3ba2f;color:#0b0e14;border:0;font-weight:750;display:inline-flex;align-items:center;justify-content:center;border-radius:8px;padding:9px 12px}
.binance-btn:hover{background:#dfa724;color:#000;text-decoration:none}
.price-live{display:inline-flex;align-items:center;gap:5px;font-variant-numeric:tabular-nums}
.live-dot{width:6px;height:6px;border-radius:50%;background:var(--good);animation:pulseDot 1.8s infinite}
@keyframes pulseDot{0%{opacity:.3;transform:scale(.8)}50%{opacity:1;transform:scale(1.2)}100%{opacity:.3;transform:scale(.8)}}
.price-up{color:var(--good);transition:color .4s ease}
.price-down{color:var(--bad);transition:color .4s ease}
.pill-btn{border:1px solid var(--line);background:#0d1627;color:#9ca8ff;padding:4px 9px;border-radius:6px;font-size:11px;cursor:pointer;transition:all .15s;font-weight:600}
.pill-btn:hover{background:rgba(116,129,255,.18);color:#fff;border-color:var(--accent)}
.highlight-box{background:rgba(255,255,255,.02);border:1px solid rgba(116,129,255,.2);border-radius:10px;padding:12px;margin-top:4px}
@media(max-width:1050px){.kpis{grid-template-columns:repeat(3,1fr)}.grid2{grid-template-columns:1fr}}
@media(max-width:720px){.app{padding:11px 9px 35px}.sub{display:none}.kpis{grid-template-columns:repeat(2,1fr)}.formgrid{grid-template-columns:1fr}.field.full{grid-column:auto}.grow{display:none}.trade-drawer{width:100vw}}
</style>
</head>
<body>
<div class="app">
<header class="top">
  <div class="brand"><div class="logo">R</div><div><h1>Raeved Signal Intelligence</h1><div class="sub">Threads text + screenshots · Gemini Vision · DeepSeek · Binance USD-M · manual trade journal</div></div></div>
  <div class="health"><span id="healthDot" class="dot"></span><span id="healthText">Connecting…</span></div>
</header>
<nav class="nav">
  <button class="tab active" data-view="all">All Signals</button>
  <button class="tab" data-view="A">Class A <span id="countA" class="count"></span></button>
  <button class="tab" data-view="B">Class B <span id="countB" class="count"></span></button>
  <button class="tab" data-view="C">Class C <span id="countC" class="count"></span></button>
  <button class="tab" data-view="D">Class D <span id="countD" class="count"></span></button>
  <button class="tab" data-view="E">Class E <span id="countE" class="count"></span></button>
  <button class="tab" data-view="traded">Traded</button>
  <button class="tab" data-view="paper">Paper Trading <span id="countPaper" class="count"></span></button>
  <button class="tab" data-view="statistics">Statistics</button>
  <button class="tab" data-view="settings">Settings</button>
</nav>
<div id="toolbar" class="toolbar">
  <span class="label">Window</span>
  <div id="windowSeg" class="seg"><button data-hours="1">1H</button><button data-hours="6">6H</button><button data-hours="24">24H</button><button data-hours="168">7D</button><button data-hours="720">30D</button><button class="active" data-hours="0">All</button></div>
  <span class="label">Date Range</span>
  <div class="date-range-wrap"><input type="date" id="startDate" class="control" title="From Date"><span style="color:var(--muted);font-size:11px">to</span><input type="date" id="endDate" class="control" title="To Date"><button id="clearDateBtn" class="pill-btn" style="padding:4px 8px;font-size:11px" title="Clear date range filter">Clear</button></div>
  <span class="label signalOnly">Side</span><select id="sideFilter" class="control signalOnly"><option value="">All</option><option>LONG</option><option>SHORT</option><option>NONE</option></select>
  <span class="label signalOnly">Status</span><select id="statusFilter" class="control signalOnly"><option value="">All</option><option value="unreviewed">Unreviewed</option><option value="traded">Traded</option><option value="ignored">Ignored</option></select>
  <span class="label">Source</span><select id="sourceFilter" class="control"><option value="">All sources</option></select>
  <div class="grow"></div><span id="updatedAt" class="updated">Waiting for data…</span><button id="refreshBtn" class="btn">↻ Refresh</button>
</div>

<section id="signalsPage" class="page active">
  <div class="card"><div class="head"><div><div id="signalTitle" class="title">All Signals</div><div id="signalDesc" class="desc">Fresh Threads signals classified by source-provided completeness. Click any row to inspect & trade.</div></div><div id="signalCount" class="label">0 signals</div></div>
    <div class="tablewrap"><table><thead><tr>
      <th class="sortable" data-table="signals" data-key="post_created_at">Time<span class="sort-icon"></span></th>
      <th class="sortable" data-table="signals" data-key="username">Source<span class="sort-icon"></span></th>
      <th class="sortable" data-table="signals" data-key="signal_class">Class<span class="sort-icon"></span></th>
      <th class="sortable" data-table="signals" data-key="symbol">Asset<span class="sort-icon"></span></th>
      <th class="sortable" data-table="signals" data-key="side">Side<span class="sort-icon"></span></th>
      <th class="sortable" data-table="signals" data-key="entry">Entry<span class="sort-icon"></span></th>
      <th class="sortable" data-table="signals" data-key="targets">TP<span class="sort-icon"></span></th>
      <th class="sortable" data-table="signals" data-key="stop_loss">SL<span class="sort-icon"></span></th>
      <th class="sortable" data-table="signals" data-key="current_price">Binance<span class="sort-icon"></span></th>
      <th class="sortable" data-table="signals" data-key="directional_since_signal_pct">Since signal<span class="sort-icon"></span></th>
      <th class="sortable" data-table="signals" data-key="evidence">Evidence<span class="sort-icon"></span></th>
      <th class="sortable" data-table="signals" data-key="requires_verification">Review<span class="sort-icon"></span></th>
      <th class="sortable" data-table="signals" data-key="review_status">Status<span class="sort-icon"></span></th>
      <th>Trade</th>
    </tr></thead><tbody id="signalsBody"></tbody></table></div>
  </div>
</section>

<section id="tradedPage" class="page">
  <div class="card"><div class="head"><div><div class="title">Traded Signals</div><div class="desc">Manual journal only. Raeved never submits an order. Click any row to inspect chart.</div></div><div id="tradeCount" class="label">0 trades</div></div>
    <div class="tablewrap"><table><thead><tr>
      <th class="sortable" data-table="trades" data-key="traded_at">Traded at<span class="sort-icon"></span></th>
      <th class="sortable" data-table="trades" data-key="username">Source<span class="sort-icon"></span></th>
      <th class="sortable" data-table="trades" data-key="signal_class">Class<span class="sort-icon"></span></th>
      <th class="sortable" data-table="trades" data-key="symbol">Asset<span class="sort-icon"></span></th>
      <th class="sortable" data-table="trades" data-key="side">Side<span class="sort-icon"></span></th>
      <th class="sortable" data-table="trades" data-key="entry">Signal entry<span class="sort-icon"></span></th>
      <th class="sortable" data-table="trades" data-key="open_price">Recorded trade price<span class="sort-icon"></span></th>
      <th class="sortable" data-table="trades" data-key="display_price">Current / close<span class="sort-icon"></span></th>
      <th class="sortable" data-table="trades" data-key="ret">Return<span class="sort-icon"></span></th>
      <th class="sortable" data-table="trades" data-key="state">State<span class="sort-icon"></span></th>
      <th class="sortable" data-table="trades" data-key="close_reason">Reason for close<span class="sort-icon"></span></th>
    </tr></thead><tbody id="tradesBody"></tbody></table></div>
  </div>
</section>

<section id="paperPage" class="page">
  <div class="kpis" style="grid-template-columns:repeat(7,minmax(120px,1fr))">
    <div class="kpi"><div class="klabel">Paper Balance</div><div id="kpBalance" class="kvalue mono good">$20.00</div></div>
    <div class="kpi"><div class="klabel">Unrealized PnL</div><div id="kpUnrealizedPnL" class="kvalue mono">$0.00</div></div>
    <div class="kpi"><div class="klabel">Realized PnL</div><div id="kpPnL" class="kvalue mono">$0.00</div></div>
    <div class="kpi"><div class="klabel">Win Rate</div><div id="kpWinRate" class="kvalue">—</div></div>
    <div class="kpi"><div class="klabel">Locked Margin</div><div id="kpLocked" class="kvalue mono">$0.00</div></div>
    <div class="kpi"><div class="klabel">Avail. Exposure</div><div id="kpAvail" class="kvalue mono">$10.00</div></div>
    <div class="kpi"><div id="kpNextMarginLabel" class="klabel">Next Margin (5%)</div><div id="kpNextMargin" class="kvalue mono">$1.00</div></div>
  </div>

  <div class="card">
    <div class="head">
      <div>
        <div class="title">Active Paper Positions (Auto & Manual)</div>
        <div class="desc">Automated compounding margin (5%) & max portfolio exposure (50%). Automatically exits on TP or SL hits. Click any row to inspect details.</div>
      </div>
      <div id="paperOpenCount" class="label">0 open</div>
    </div>
    <div class="tablewrap">
      <table>
        <thead>
          <tr>
            <th class="sortable" data-table="paperOpen" data-key="opened_at">Opened<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperOpen" data-key="username">Source<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperOpen" data-key="symbol">Asset<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperOpen" data-key="side">Side<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperOpen" data-key="signal_class">Class<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperOpen" data-key="mode">Mode<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperOpen" data-key="margin_usdt">Margin / Lev<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperOpen" data-key="entry_price">Entry<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperOpen" data-key="current_price">Live Market (Binance)<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperOpen" data-key="tp_price">TP<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperOpen" data-key="sl_price">SL<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperOpen" data-key="live_return_pct">Unrealized Return<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperOpen" data-key="live_pnl_usdt">Unrealized PnL<span class="sort-icon"></span></th>
            <th>Action</th>
          </tr>
        </thead>
        <tbody id="paperOpenBody"></tbody>
      </table>
    </div>
  </div>

  <div class="card">
    <div class="head">
      <div>
        <div class="title">Signal Provider Performance & Profitability</div>
        <div class="desc">Track which authors generate real net profits versus who results in drawdowns.</div>
      </div>
      <div id="paperSourceCount" class="label">0 providers</div>
    </div>
    <div class="tablewrap">
      <table>
        <thead>
          <tr>
            <th class="sortable" data-table="paperSources" data-key="username">Signal Provider<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperSources" data-key="total_trades">Total Traded<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperSources" data-key="open_trades">Open<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperSources" data-key="closed_trades">Closed<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperSources" data-key="win_rate">Win Rate<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperSources" data-key="avg_return">Avg Return<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperSources" data-key="unrealized_pnl">Unrealized PnL<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperSources" data-key="realized_pnl">Realized PnL (Net)<span class="sort-icon"></span></th>
          </tr>
        </thead>
        <tbody id="paperSourcesBody"></tbody>
      </table>
    </div>
  </div>

  <div class="card">
    <div class="head">
      <div>
        <div class="title">Paper Trading History</div>
        <div class="desc">Closed paper positions with net realized PnL and return percentages.</div>
      </div>
      <div id="paperClosedCount" class="label">0 closed</div>
    </div>
    <div class="tablewrap">
      <table>
        <thead>
          <tr>
            <th class="sortable" data-table="paperClosed" data-key="closed_at">Closed<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperClosed" data-key="username">Source<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperClosed" data-key="symbol">Asset<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperClosed" data-key="side">Side<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperClosed" data-key="signal_class">Class<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperClosed" data-key="margin_usdt">Margin / Lev<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperClosed" data-key="entry_price">Entry<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperClosed" data-key="close_price">Exit<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperClosed" data-key="close_reason">Exit Reason<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperClosed" data-key="return_pct">Return<span class="sort-icon"></span></th>
            <th class="sortable" data-table="paperClosed" data-key="pnl_usdt">Realized PnL<span class="sort-icon"></span></th>
          </tr>
        </thead>
        <tbody id="paperClosedBody"></tbody>
      </table>
    </div>
  </div>
</section>

<section id="statisticsPage" class="page">
  <div class="kpis"><div class="kpi"><div class="klabel">Signals</div><div id="kSignals" class="kvalue">—</div></div><div class="kpi"><div class="klabel">Traded</div><div id="kTraded" class="kvalue">—</div></div><div class="kpi"><div class="klabel">Open</div><div id="kOpen" class="kvalue">—</div></div><div class="kpi"><div class="klabel">Closed</div><div id="kClosed" class="kvalue">—</div></div><div class="kpi"><div class="klabel">Win rate</div><div id="kWin" class="kvalue">—</div></div><div class="kpi"><div class="klabel">Avg trade return</div><div id="kReturn" class="kvalue">—</div></div></div>
  <div class="grid2">
    <div class="card"><div class="head"><div><div class="title">Signal classes</div><div class="desc">Completeness and your review decisions.</div></div></div><div class="tablewrap"><table><thead><tr>
      <th class="sortable" data-table="classStats" data-key="signal_class">Class<span class="sort-icon"></span></th>
      <th class="sortable" data-table="classStats" data-key="total">Signals<span class="sort-icon"></span></th>
      <th class="sortable" data-table="classStats" data-key="traded">Traded<span class="sort-icon"></span></th>
      <th class="sortable" data-table="classStats" data-key="ignored">Ignored<span class="sort-icon"></span></th>
      <th class="sortable" data-table="classStats" data-key="unreviewed">Unreviewed<span class="sort-icon"></span></th>
    </tr></thead><tbody id="classStatsBody"></tbody></table></div></div>
    <div class="card"><div class="head"><div><div class="title">Market reaction by class</div><div class="desc">Direction-adjusted Binance returns after Raeved detects the signal.</div></div></div><div class="tablewrap"><table><thead><tr>
      <th class="sortable" data-table="horizons" data-key="signal_class">Class<span class="sort-icon"></span></th>
      <th class="sortable" data-table="horizons" data-key="avg_1m">1m<span class="sort-icon"></span></th>
      <th class="sortable" data-table="horizons" data-key="avg_5m">5m<span class="sort-icon"></span></th>
      <th class="sortable" data-table="horizons" data-key="avg_15m">15m<span class="sort-icon"></span></th>
      <th class="sortable" data-table="horizons" data-key="avg_30m">30m<span class="sort-icon"></span></th>
    </tr></thead><tbody id="horizonBody"></tbody></table></div></div>
  </div>
  <div class="grid2">
    <div class="card"><div class="head"><div><div class="title">Sources</div><div class="desc">All calls versus the subset you traded.</div></div></div><div class="tablewrap"><table><thead><tr>
      <th class="sortable" data-table="sources" data-key="username">Source<span class="sort-icon"></span></th>
      <th class="sortable" data-table="sources" data-key="signals">Signals<span class="sort-icon"></span></th>
      <th class="sortable" data-table="sources" data-key="traded">Traded<span class="sort-icon"></span></th>
      <th class="sortable" data-table="sources" data-key="avg_5m">Avg 5m<span class="sort-icon"></span></th>
      <th class="sortable" data-table="sources" data-key="avg_15m">Avg 15m<span class="sort-icon"></span></th>
      <th class="sortable" data-table="sources" data-key="avg_30m">Avg 30m<span class="sort-icon"></span></th>
    </tr></thead><tbody id="sourceStatsBody"></tbody></table></div></div>
    <div class="card"><div class="head"><div><div class="title">Close reasons</div><div class="desc">How closed manual journal entries were exited.</div></div></div><div class="tablewrap"><table><thead><tr>
      <th class="sortable" data-table="reasons" data-key="close_reason">Reason<span class="sort-icon"></span></th>
      <th class="sortable" data-table="reasons" data-key="total">Trades<span class="sort-icon"></span></th>
      <th class="sortable" data-table="reasons" data-key="avg_return">Avg return<span class="sort-icon"></span></th>
    </tr></thead><tbody id="reasonBody"></tbody></table></div></div>
  </div>
</section>

<section id="settingsPage" class="page">
  <div class="card settings"><div class="title">Threads ingestion</div><div class="desc" style="margin-bottom:14px">Maximum post age controls what newly discovered Threads posts are accepted. It never deletes stored history.</div>
    <div class="formgrid">
      <div class="field"><label>Maximum accepted post age</label><div class="ageRow"><input id="maxAgeValue" type="number" min="0" step="1"><select id="maxAgeUnit"><option value="60">Minutes</option><option value="3600">Hours</option></select></div><div class="help">Use 0 to disable the age gate.</div></div>
      <div class="field"><label>Poll every (seconds)</label><input id="pollSeconds" type="number" min="5" max="3600"></div>
      <div class="field"><label>Poll concurrency</label><input id="pollConcurrency" type="number" min="1" max="12"></div>
      <div class="field"><label>Posts fetched per profile</label><input id="fetchLimit" type="number" min="1" max="50"></div>
      <div class="field full"><label>Threads watchlist</label><textarea id="watchlist" placeholder="trader_one, trader_two, trader_three"></textarea><div class="help">Comma or newline separated usernames. @ prefixes are optional.</div></div>
    </div>

    <div class="title" style="margin-top:24px">Paper Trading & Risk Controls</div>
    <div class="desc" style="margin-bottom:14px">Local paper trading simulation with compounding 5% margin, 50% max portfolio exposure cap, and low leverage.</div>
    <div class="formgrid">
      <div class="field">
        <label>Automated paper trading</label>
        <select id="paperEnabled"><option value="true">Enabled (Auto-trade Class A, B, C)</option><option value="false">Disabled</option></select>
        <div class="help">When enabled, confirmed Class A, B, and C signals enter automatically. Class D and E remain manual only.</div>
      </div>
      <div class="field">
        <label>Starting bankroll ($)</label>
        <input id="paperInitialBalance" type="number" min="1" max="100000" step="1">
        <div class="help">Default is $20.00. Compounding calculates from current balance = bankroll + realized PnL.</div>
      </div>
      <div class="field">
        <label>Position margin (%)</label>
        <input id="paperMarginPct" type="number" min="0.001" max="100" step="any">
        <div class="help">Percentage of your compounding balance allocated to each trade.</div>
      </div>
      <div class="field">
        <label>Max total exposure (%)</label>
        <input id="paperMaxExposurePct" type="number" min="10" max="100" step="5">
        <div class="help">Default 50% ($10 max locked at $20 balance; leaves remaining $10 as safety reserve).</div>
      </div>
      <div class="field">
        <label>Leverage (x)</label>
        <input id="paperLeverage" type="number" min="1" max="20" step="1">
        <div class="help">Default 5x low leverage. At $1.00 margin with 5x, notional is $5.00 USDT (meets Binance min).</div>
      </div>
      <div class="field">
        <label>Max simultaneous open positions</label>
        <input id="paperMaxOpen" type="number" min="0" max="1000" step="1" placeholder="10 (0 = Unlimited)">
        <div style="display:flex;gap:5px;flex-wrap:wrap;margin:6px 0">
          <button type="button" class="pill-btn" onclick="setPaperMaxOpen(0)">0 (Unlimited)</button>
          <button type="button" class="pill-btn" onclick="setPaperMaxOpen(5)">5</button>
          <button type="button" class="pill-btn" onclick="setPaperMaxOpen(10)">10</button>
          <button type="button" class="pill-btn" onclick="setPaperMaxOpen(20)">20</button>
        </div>
        <div class="help">Default 10 trades max. Set to <b>0</b> for unlimited positions (bounded only by Max Total Exposure).</div>
      </div>
      <div class="field">
        <label>Transaction fee per side (%)</label>
        <input id="paperFeeRatePct" type="number" min="0.0" max="2.0" step="0.01">
        <div class="help">Binance Futures VIP 0 taker fee is 0.05% (or 0.02% maker). Deducted on both entry and exit.</div>
      </div>
      <div class="field full highlight-box" style="grid-column:1 / -1;margin-top:4px">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px">
          <div>
            <div style="font-weight:750;font-size:13px;color:var(--text)">Force Take Profit (TP) Override</div>
            <div class="desc">Automatically exits open paper positions immediately once target is reached, overriding signal TP.</div>
          </div>
          <label style="display:flex;align-items:center;gap:7px;cursor:pointer;font-weight:750;font-size:12px;user-select:none">
            <input type="checkbox" id="paperForceTpEnabled" style="width:16px;height:16px;cursor:pointer">
            <span style="color:var(--good)">Enable Override</span>
          </label>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:11px;align-items:start">
          <div>
            <label>Force TP Target (%)</label>
            <input id="paperForceTpPct" type="number" min="0.1" max="1000" step="0.5" value="10.0">
            <div class="help">Default 10.0%. Any open paper trade reaching this profit closes immediately.</div>
          </div>
          <div>
            <label>Target Metric</label>
            <select id="paperForceTpMode">
              <option value="roe">Unrealized Return % (ROE on Margin)</option>
              <option value="price">Asset Price Movement % (from Entry)</option>
            </select>
            <div class="help">ROE uses actual position % gain shown in active table; Price uses raw underlying coin price move.</div>
          </div>
        </div>
      </div>
    </div>
    <div class="actions"><button id="saveSettings" class="btn primary">Save settings</button><span id="saveStatus" class="saveStatus"></span></div>
  </div>
</section>
</div>

<!-- Slide-over Trade & Inspection Drawer -->
<div id="drawerOverlay" class="drawer-overlay" onclick="closeDrawer()"></div>
<aside id="tradeDrawer" class="trade-drawer">
  <div class="drawer-header">
    <div class="drawer-title-group">
      <span id="drawerSideBadge" class="side LONG">LONG</span>
      <h2 id="drawerSymbol" class="mono">BTCUSDT</h2>
      <span id="drawerClassBadge" class="classbadge">A</span>
    </div>
    <div class="drawer-actions">
      <button id="drawerExpandBtn" class="btn-icon" title="Toggle Fullscreen / Modal" onclick="toggleDrawerExpand()">⛶</button>
      <button class="btn-icon" title="Close Drawer (Esc)" onclick="closeDrawer()">✕</button>
    </div>
  </div>

  <div class="drawer-body">
    <!-- Chart Section -->
    <div class="drawer-chart-card">
      <div class="chart-header">
        <span class="label">Binance Futures Candlestick Chart (15m)</span>
        <span id="drawerCurrentPrice" class="mono bold">—</span>
      </div>
      <div class="chart-wrapper">
        <div id="tradingview_chart" style="width:100%;height:100%"></div>
      </div>
    </div>

    <!-- Dedicated Paper Position Section (when inspecting paper trade or signal with active paper trade) -->
    <div id="drawerPaperSection" class="drawer-section hidden" style="border-left:3px solid var(--accent)">
      <div class="drawer-section-title" style="display:flex;justify-content:space-between;align-items:center">
        <span>Paper Position & Execution Info</span>
        <span id="drawerPaperBadge" class="tp-badge" style="font-size:10px">Auto Paper Trade</span>
      </div>
      <div class="stat-grid">
        <div class="stat-box">
          <div class="stat-label">Signal Provider</div>
          <div id="drawerPaperAuthor" class="stat-val source bold">@—</div>
        </div>
        <div class="stat-box">
          <div class="stat-label">Position Margin / Lev</div>
          <div id="drawerPaperMargin" class="stat-val mono">—</div>
        </div>
        <div class="stat-box">
          <div class="stat-label">Notional Size</div>
          <div id="drawerPaperNotional" class="stat-val mono">—</div>
        </div>
        <div class="stat-box">
          <div class="stat-label">Entry Price</div>
          <div id="drawerPaperEntry" class="stat-val mono">—</div>
        </div>
        <div class="stat-box">
          <div class="stat-label">Live Return (ROE)</div>
          <div id="drawerPaperReturn" class="stat-val mono">—</div>
        </div>
        <div class="stat-box">
          <div class="stat-label">PnL</div>
          <div id="drawerPaperPnl" class="stat-val mono">—</div>
        </div>
      </div>
      <div id="drawerPaperActionWrap" style="margin-top:10px;display:flex;gap:8px">
        <button id="drawerPaperCloseBtn" class="btn bad" style="flex:1;background:rgba(255,106,128,.15);border-color:rgba(255,106,128,.4);color:var(--bad);font-weight:750">
          ⚡ Close Paper Position Now
        </button>
      </div>
    </div>

    <!-- Essential Signal Analytics -->
    <div class="drawer-section">
      <div class="drawer-section-title">Signal Levels & Risk Analytics</div>
      <div class="stat-grid">
        <div class="stat-box">
          <div class="stat-label">Entry</div>
          <div id="statEntry" class="stat-val mono">—</div>
        </div>
        <div class="stat-box">
          <div class="stat-label">Dist. to Entry</div>
          <div id="statDistEntry" class="stat-val mono">—</div>
        </div>
        <div class="stat-box">
          <div class="stat-label">Stop Loss</div>
          <div id="statSL" class="stat-val mono bad">—</div>
        </div>
        <div class="stat-box">
          <div class="stat-label">Max Risk</div>
          <div id="statRiskPct" class="stat-val mono bad">—</div>
        </div>
        <div class="stat-box">
          <div class="stat-label">Primary TP</div>
          <div id="statTP1" class="stat-val mono good">—</div>
        </div>
        <div class="stat-box">
          <div class="stat-label">Risk/Reward</div>
          <div id="statRR" class="stat-val mono bold">—</div>
        </div>
      </div>

      <!-- Take Profit Ladder -->
      <div id="tpLadderWrap" class="tp-ladder-wrap">
        <div class="stat-label" style="margin-bottom:6px">Take Profit Ladder</div>
        <div id="tpLadder" class="tp-ladder"></div>
      </div>
    </div>

    <!-- Social Provenance & Raw Evidence -->
    <div class="drawer-section">
      <div class="drawer-section-title">Original Post & Evidence</div>
      <div class="provenance-card">
        <div class="prov-header">
          <span id="provAuthor" class="source bold">@author</span>
          <span id="provTime" class="prov-time">—</span>
          <a id="provLink" class="prov-ext-link" href="#" target="_blank" rel="noopener">Open Threads ↗</a>
        </div>
        <div id="provText" class="prov-text">—</div>
        <div id="provImages" class="prov-images"></div>
      </div>
    </div>

    <!-- Interactive Trade Slip -->
    <div class="drawer-section trade-slip">
      <div class="drawer-section-title">Trade Execution Slip</div>
      <div class="slip-grid">
        <div class="slip-field">
          <label>Order Execution</label>
          <div class="seg slip-seg">
            <button id="orderTypeMarket" class="active" onclick="setOrderType('market')">Market Now</button>
            <button id="orderTypeLimit" onclick="setOrderType('limit')">Signal Entry</button>
          </div>
        </div>
        <div class="slip-field">
          <label>Execution Price</label>
          <input id="slipExecPrice" class="control mono" type="number" step="any" placeholder="Price" oninput="updateSlipSummary()">
        </div>
        <div class="slip-field">
          <label>Leverage (<span id="slipLevVal">10</span>x)</label>
          <input id="slipLeverage" type="range" min="1" max="50" value="10" oninput="$('slipLevVal').textContent=this.value; updateSlipSummary()">
        </div>
        <div class="slip-field">
          <label>Position Margin (USDT)</label>
          <input id="slipMargin" class="control mono" type="number" min="1" step="1" value="100" oninput="updateSlipSummary()">
        </div>
      </div>

      <div class="slip-summary">
        <div class="slip-summary-row">
          <span class="stat-label">Notional Value:</span>
          <span id="slipNotional" class="mono bold">$1,000 USDT</span>
        </div>
        <div class="slip-summary-row">
          <span class="stat-label">Est. Gain at TP1:</span>
          <span id="slipEstPnl" class="mono good">+$0.00</span>
        </div>
        <div class="slip-summary-row">
          <span class="stat-label">Max Loss at SL:</span>
          <span id="slipEstLoss" class="mono bad">-$0.00</span>
        </div>
      </div>

      <div class="slip-actions">
        <button id="btnConfirmTrade" class="btn primary" onclick="submitTradeAction()">
          <span id="btnTradeLabel">⚡ Record as Traded</span>
        </button>
        <a id="btnBinanceLink" class="btn binance-btn" href="#" target="_blank" rel="noopener">
          Trade on Binance Futures ↗
        </a>
      </div>
      <div id="slipStatus" class="saveStatus" style="margin-top:6px;text-align:center"></div>
    </div>
  </div>
</aside>

<script>
const state={view:'all',hours:0,startDate:'',endDate:'',signalsData:[],tradesData:[],paperTradesData:[],paperSourcesData:[],paperAccount:null,statsData:null,activeSignal:null,activePaperTrade:null,slipType:'market'};
const closeReasons=[['TP','TP'],['SL','SL'],['manual_time','Manual - Time'],['manual_risk','Manual - Risk'],['manual_signal_invalidated','Manual - Signal Invalidated'],['manual_non_specified','Manual - Non-specified'],['manual_other','Manual - Other']];
const sortState={
  signals:{key:'post_created_at',dir:'desc'},
  trades:{key:'traded_at',dir:'desc'},
  classStats:{key:'signal_class',dir:'asc'},
  horizons:{key:'signal_class',dir:'asc'},
  sources:{key:'signals',dir:'desc'},
  paperOpen:{key:'opened_at',dir:'desc'},
  paperClosed:{key:'closed_at',dir:'desc'},
  paperSources:{key:'realized_pnl',dir:'desc'},
};

const tableExtractors={
  paperSources:{
    username:r=>r.username?.toLowerCase(),
    total_trades:r=>Number(r.total_trades||0),
    open_trades:r=>Number(r.open_trades||0),
    closed_trades:r=>Number(r.closed_trades||0),
    win_rate:r=>r.win_rate??null,
    avg_return:r=>r.avg_return??null,
    unrealized_pnl:r=>Number(r.unrealized_pnl||0),
    realized_pnl:r=>Number(r.realized_pnl||0),
  },
  paperOpen:{
    opened_at:r=>r.opened_at?new Date(r.opened_at).getTime():null,
    username:r=>r.username?.toLowerCase(),
    symbol:r=>r.symbol,
    side:r=>r.side,
    signal_class:r=>r.signal_class,
    mode:r=>r.target_label||'auto',
    margin_usdt:r=>Number(r.margin_usdt||0),
    entry_price:r=>Number(r.entry_price||0),
    current_price:r=>Number(r.current_price||0),
    tp_price:r=>r.tp_price??null,
    sl_price:r=>r.sl_price??null,
    live_return_pct:r=>Number(r.live_return_pct||0),
    live_pnl_usdt:r=>Number(r.live_pnl_usdt||0),
  },
  paperClosed:{
    closed_at:r=>r.closed_at?new Date(r.closed_at).getTime():null,
    username:r=>r.username?.toLowerCase(),
    symbol:r=>r.symbol,
    side:r=>r.side,
    signal_class:r=>r.signal_class,
    margin_usdt:r=>Number(r.margin_usdt||0),
    entry_price:r=>Number(r.entry_price||0),
    close_price:r=>Number(r.close_price||0),
    close_reason:r=>r.close_reason,
    return_pct:r=>Number(r.return_pct||0),
    pnl_usdt:r=>Number(r.pnl_usdt||0),
  },
  signals:{
    post_created_at:r=>r.post_created_at?new Date(r.post_created_at).getTime():null,
    username:r=>r.username?.toLowerCase(),
    signal_class:r=>r.signal_class,
    symbol:r=>r.symbol,
    side:r=>r.side,
    entry:r=>{if(r.entries?.length)return r.entries[0];if(r.entry_low!=null&&r.entry_high!=null)return(r.entry_low+r.entry_high)/2;return r.entry_low??r.entry_high??null;},
    targets:r=>r.targets?.[0]??null,
    stop_loss:r=>r.stop_loss??null,
    current_price:r=>r.current_price??null,
    directional_since_signal_pct:r=>r.directional_since_signal_pct??null,
    evidence:r=>evidenceText(r),
    requires_verification:r=>r.requires_verification?1:0,
    review_status:r=>r.review_status,
  },
  trades:{
    traded_at:r=>r.traded_at?new Date(r.traded_at).getTime():null,
    username:r=>r.username?.toLowerCase(),
    signal_class:r=>r.signal_class,
    symbol:r=>r.symbol,
    side:r=>r.side,
    entry:r=>{if(r.entries?.length)return r.entries[0];if(r.entry_low!=null&&r.entry_high!=null)return(r.entry_low+r.entry_high)/2;return r.entry_low??r.entry_high??null;},
    open_price:r=>r.open_price??null,
    display_price:r=>(r.state==='closed'?r.close_price:r.current_price)??null,
    ret:r=>r.state==='closed'?r.return_pct:(r.open_price&&r.current_price?(((r.current_price/r.open_price)-1)*100*(r.side==='SHORT'?-1:1)):null),
    state:r=>r.state,
    close_reason:r=>r.close_reason,
  },
  classStats:{
    signal_class:r=>r.signal_class,
    total:r=>Number(r.total||0),
    traded:r=>Number(r.traded||0),
    ignored:r=>Number(r.ignored||0),
    unreviewed:r=>Number(r.unreviewed||0),
  },
  horizons:{
    signal_class:r=>r.signal_class,
    avg_1m:r=>r.avg_1m??null,
    avg_5m:r=>r.avg_5m??null,
    avg_15m:r=>r.avg_15m??null,
    avg_30m:r=>r.avg_30m??null,
  },
  sources:{
    username:r=>r.username?.toLowerCase(),
    signals:r=>Number(r.signals||0),
    traded:r=>Number(r.traded||0),
    avg_5m:r=>r.avg_5m??null,
    avg_15m:r=>r.avg_15m??null,
    avg_30m:r=>r.avg_30m??null,
  },
  reasons:{
    close_reason:r=>r.close_reason,
    total:r=>Number(r.total||0),
    avg_return:r=>r.avg_return??null,
  },
};

function compareValues(a,b,dir='asc'){
  if(a==null&&b==null)return 0;
  if(a==null)return 1;
  if(b==null)return -1;
  let res=0;
  if(typeof a==='number'&&typeof b==='number'){
    res=a-b;
  }else{
    res=String(a).localeCompare(String(b),undefined,{numeric:true,sensitivity:'base'});
  }
  return dir==='desc'?-res:res;
}

function sortData(list,tbl){
  if(!Array.isArray(list)||!list.length)return[];
  const s=sortState[tbl];
  if(!s||!s.key)return[...list];
  const extractors=tableExtractors[tbl]||{};
  const fn=extractors[s.key]||(r=>r[s.key]);
  return[...list].sort((r1,r2)=>compareValues(fn(r1),fn(r2),s.dir));
}

function updateSortIcons(){
  document.querySelectorAll('th.sortable').forEach(th=>{
    const tbl=th.dataset.table;
    const key=th.dataset.key;
    const icon=th.querySelector('.sort-icon');
    const isCurrent=sortState[tbl]&&sortState[tbl].key===key;
    th.classList.toggle('sorted',Boolean(isCurrent));
    if(icon){
      icon.textContent=isCurrent?(sortState[tbl].dir==='asc'?'▲':'▼'):'↕';
    }
    if(isCurrent){
      th.setAttribute('aria-sort',sortState[tbl].dir==='asc'?'ascending':'descending');
    }else{
      th.removeAttribute('aria-sort');
    }
  });
}

const $=id=>document.getElementById(id);
const esc=v=>String(v??'').replace(/[&<>'"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[c]));
const num=(v,d)=>{
  if(v==null)return'—';
  const n=Number(v);
  if(isNaN(n))return'—';
  if(d!==undefined)return n.toLocaleString(undefined,{maximumFractionDigits:d});
  const abs=Math.abs(n);
  const maxDigits=abs<0.0001?8:abs<0.01?6:abs<1?5:abs<100?4:2;
  return n.toLocaleString(undefined,{maximumFractionDigits:maxDigits});
};
const pct=v=>v==null?'—':`${v>=0?'+':''}${Number(v).toFixed(2)}%`;
const time=v=>{if(!v)return'—';const d=new Date(v);return d.toLocaleString([], {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'});};
const clsPct=v=>v==null?'':v>0?'good':v<0?'bad':'';
function entryText(r){if(r.entry_kind==='market_now')return'MARKET';if(r.entries?.length)return r.entries.map(x=>num(x)).join(' / ');if(r.entry_low!=null&&r.entry_high!=null)return r.entry_low===r.entry_high?num(r.entry_low):`${num(r.entry_low)}–${num(r.entry_high)}`;return num(r.entry_low??r.entry_high);}
function entryNumeric(r){if(r.entries?.length)return r.entries[0];if(r.entry_low!=null&&r.entry_high!=null)return(r.entry_low+r.entry_high)/2;return r.entry_low??r.entry_high??null;}
function evidenceText(r){const e=r.evidence||{};const hasImg=Array.isArray(e.image)&&e.image.length;const hasText=(e.asset?.length||0)+(e.direction?.length||0)+(e.plan?.length||0)>0;return hasImg&&hasText?'T + IMG':hasImg?'IMG':hasText?'T':'—';}
function sourceLink(r){const name='@'+esc(r.username);return r.post_url?`<a class="source" href="${esc(r.post_url)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">${name}</a>`:`<span class="source">${name}</span>`;}
async function api(url,opts){const r=await fetch(url,opts);if(!r.ok){let msg=await r.text();try{msg=JSON.parse(msg).detail||msg}catch{}throw new Error(msg)}return r.json();}
function queryBase(){const p=new URLSearchParams();if(state.startDate)p.set('start_date',state.startDate);if(state.endDate)p.set('end_date',state.endDate);if(!state.startDate&&!state.endDate){p.set('hours',state.hours);}else{p.set('hours',0);}const src=$('sourceFilter').value;if(src)p.set('source',src);return p;}
function setSources(items){const select=$('sourceFilter'),current=select.value;const sources=[...new Set(items.map(x=>x.username).filter(Boolean))].sort((a,b)=>a.localeCompare(b));select.innerHTML='<option value="">All sources</option>'+sources.map(s=>`<option value="${esc(s)}">@${esc(s)}</option>`).join('');if(sources.includes(current))select.value=current;}

function renderSignals(){
  const sorted=sortData(state.signalsData,'signals');
  $('signalsBody').innerHTML=sorted.length?sorted.map(r=>{
    const isSelected=state.activeSignal&&String(state.activeSignal.id)===String(r.id);
    return`<tr class="clickable-row ${isSelected?'row-selected':''}" onclick="openTradeDrawer(${r.id})">
      <td>${time(r.post_created_at)}</td>
      <td>${sourceLink(r)}</td>
      <td><span class="classbadge">${esc(r.signal_class)}</span></td>
      <td class="mono bold">${esc(r.symbol)}</td>
      <td><span class="side ${esc(r.side)}">${esc(r.side)}</span></td>
      <td class="mono">${esc(entryText(r))}</td>
      <td class="mono">${esc((r.targets||[]).map(x=>num(x)).join(' / ')||'—')}</td>
      <td class="mono">${num(r.stop_loss)}</td>
      <td class="mono">${num(r.current_price)}</td>
      <td class="${clsPct(r.directional_since_signal_pct)}">${pct(r.directional_since_signal_pct)}</td>
      <td><span class="evidence">${evidenceText(r)}</span></td>
      <td>${r.requires_verification?'<span class="verify">⚠ Review</span>':'—'}</td>
      <td onclick="event.stopPropagation()"><select class="statusSelect ${esc(r.review_status)}" data-id="${r.id}"><option value="unreviewed" ${r.review_status==='unreviewed'?'selected':''}>Unreviewed</option><option value="traded" ${r.review_status==='traded'?'selected':''}>Traded</option><option value="ignored" ${r.review_status==='ignored'?'selected':''}>Ignored</option></select></td>
      <td onclick="event.stopPropagation()"><button class="trade-btn-sm" onclick="openTradeDrawer(${r.id})">⚡ Trade</button></td>
    </tr>`;
  }).join(''):`<tr><td colspan="14"><div class="empty">No signals for this view.</div></td></tr>`;
  document.querySelectorAll('.statusSelect').forEach(el=>el.onchange=async()=>{
    const before=[...el.options].find(o=>o.defaultSelected)?.value||'unreviewed';
    try{
      await api(`/api/signals/${el.dataset.id}/status`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({status:el.value})});
      el.className='statusSelect '+el.value;
      const item=state.signalsData.find(x=>String(x.id)===String(el.dataset.id));
      if(item)item.review_status=el.value;
      if(state.activeSignal&&String(state.activeSignal.id)===String(el.dataset.id)){
        state.activeSignal.review_status=el.value;
        updateSlipButton();
      }
      await loadCounts();
    }catch(e){
      alert(e.message);
      el.value=before;
    }
  });
}

async function loadSignals(){
  const p=queryBase();
  if(state.view!=='all')p.set('class',state.view);
  if($('sideFilter').value)p.set('side',$('sideFilter').value);
  if($('statusFilter').value)p.set('status',$('statusFilter').value);
  const data=await api('/api/signals?'+p);
  state.signalsData=data.items||[];
  setSources(state.signalsData);
  $('signalCount').textContent=`${data.count} signals`;
  $('signalTitle').textContent=state.view==='all'?'All Signals':`Class ${state.view}`;
  $('signalDesc').textContent=state.view==='A'?'Complete exact/discrete Entry + TP + SL.':state.view==='B'?'Complete continuous entry range/zone + TP + SL.':state.view==='C'?'Exactly one of Entry, TP or SL is missing.':state.view==='D'?'Two or more of Entry, TP or SL are missing.':state.view==='E'?'Explicit market-now instruction without numeric Entry/TP/SL.':'Fresh Threads signals classified by source-provided completeness. Click any row to inspect & trade.';
  renderSignals();
  updateSortIcons();
}

function renderTrades(){
  const sorted=sortData(state.tradesData,'trades');
  $('tradesBody').innerHTML=sorted.length?sorted.map(r=>{
    const reasonOpts='<option value="">—</option>'+closeReasons.map(([v,l])=>`<option value="${v}" ${r.close_reason===v?'selected':''}>${l}</option>`).join('');
    const displayPrice=r.state==='closed'?r.close_price:r.current_price;
    const ret=r.state==='closed'?r.return_pct:(r.open_price&&r.current_price?(((r.current_price/r.open_price)-1)*100*(r.side==='SHORT'?-1:1)):null);
    const isSelected=state.activeSignal&&(String(state.activeSignal.signal_id)===String(r.signal_id)||String(state.activeSignal.id)===String(r.signal_id));
    return`<tr class="clickable-row ${isSelected?'row-selected':''}" onclick="openTradeDrawer(${r.signal_id||r.id})">
      <td>${time(r.traded_at)}</td>
      <td>${sourceLink(r)}</td>
      <td><span class="classbadge">${esc(r.signal_class)}</span></td>
      <td class="mono bold">${esc(r.symbol)}</td>
      <td><span class="side ${esc(r.side)}">${esc(r.side)}</span></td>
      <td class="mono">${esc(entryText(r))}</td>
      <td class="mono">${num(r.open_price)}</td>
      <td class="mono">${num(displayPrice)}</td>
      <td class="${clsPct(ret)}">${pct(ret)}</td>
      <td onclick="event.stopPropagation()"><select class="stateSelect ${esc(r.state)}" data-id="${r.signal_id}"><option value="open" ${r.state==='open'?'selected':''}>Open</option><option value="closed" ${r.state==='closed'?'selected':''}>Closed</option></select></td>
      <td onclick="event.stopPropagation()"><select class="reasonSelect" data-id="${r.signal_id}" ${r.state==='open'?'disabled':''}>${reasonOpts}</select></td>
    </tr>`;
  }).join(''):`<tr><td colspan="11"><div class="empty">No traded signals yet.</div></td></tr>`;
  document.querySelectorAll('.stateSelect').forEach(el=>el.onchange=async()=>{
    const row=el.closest('tr'),reason=row.querySelector('.reasonSelect');
    if(el.value==='closed'){reason.disabled=false;if(!reason.value)reason.value='manual_non_specified';}
    else{reason.disabled=true;reason.value='';}
    try{
      await api(`/api/trades/${el.dataset.id}`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({state:el.value,close_reason:el.value==='closed'?reason.value:null})});
      await loadTrades();
      await loadCounts();
    }catch(e){alert(e.message);await loadTrades();}
  });
  document.querySelectorAll('.reasonSelect').forEach(el=>el.onchange=async()=>{
    if(el.disabled||!el.value)return;
    try{
      await api(`/api/trades/${el.dataset.id}`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({state:'closed',close_reason:el.value})});
      await loadTrades();
    }catch(e){alert(e.message);}
  });
}

async function loadTrades(){
  const p=queryBase();
  const data=await api('/api/trades?'+p);
  state.tradesData=data.items||[];
  setSources(state.tradesData);
  $('tradeCount').textContent=`${data.count} trades`;
  renderTrades();
  updateSortIcons();
}

function renderClassStats(){
  if(!state.statsData)return;
  const sorted=sortData(state.statsData.classes||[],'classStats');
  $('classStatsBody').innerHTML=sorted.map(r=>`<tr>
    <td><span class="classbadge">${r.signal_class}</span></td>
    <td>${r.total}</td>
    <td>${r.traded}</td>
    <td>${r.ignored}</td>
    <td>${r.unreviewed}</td>
  </tr>`).join('')||'<tr><td colspan="5"><div class="empty">No data.</div></td></tr>';
}

function renderHorizons(){
  if(!state.statsData)return;
  const sorted=sortData(state.statsData.horizons_by_class||[],'horizons');
  $('horizonBody').innerHTML=sorted.map(r=>`<tr>
    <td><span class="classbadge">${r.signal_class}</span></td>
    <td class="${clsPct(r.avg_1m)}">${pct(r.avg_1m)}</td>
    <td class="${clsPct(r.avg_5m)}">${pct(r.avg_5m)}</td>
    <td class="${clsPct(r.avg_15m)}">${pct(r.avg_15m)}</td>
    <td class="${clsPct(r.avg_30m)}">${pct(r.avg_30m)}</td>
  </tr>`).join('')||'<tr><td colspan="5"><div class="empty">No samples yet.</div></td></tr>';
}

function renderSourceStats(){
  if(!state.statsData)return;
  const sorted=sortData(state.statsData.sources||[],'sources');
  $('sourceStatsBody').innerHTML=sorted.map(r=>`<tr>
    <td class="source">@${esc(r.username)}</td>
    <td>${r.signals}</td>
    <td>${r.traded}</td>
    <td class="${clsPct(r.avg_5m)}">${pct(r.avg_5m)}</td>
    <td class="${clsPct(r.avg_15m)}">${pct(r.avg_15m)}</td>
    <td class="${clsPct(r.avg_30m)}">${pct(r.avg_30m)}</td>
  </tr>`).join('')||'<tr><td colspan="6"><div class="empty">No sources yet.</div></td></tr>';
}

function renderReasons(){
  if(!state.statsData)return;
  const sorted=sortData(state.statsData.close_reasons||[],'reasons');
  $('reasonBody').innerHTML=sorted.map(r=>`<tr>
    <td>${esc(closeReasons.find(x=>x[0]===r.close_reason)?.[1]||r.close_reason||'Unspecified')}</td>
    <td>${r.total}</td>
    <td class="${clsPct(r.avg_return)}">${pct(r.avg_return)}</td>
  </tr>`).join('')||'<tr><td colspan="3"><div class="empty">No closed trades yet.</div></td></tr>';
}

async function loadStats(){
  const p=queryBase();
  const data=await api('/api/statistics?'+p);
  state.statsData=data;
  const total=data.classes.reduce((n,r)=>n+Number(r.total||0),0);
  $('kSignals').textContent=total;
  $('kTraded').textContent=data.trades.total;
  $('kOpen').textContent=data.trades.open;
  $('kClosed').textContent=data.trades.closed;
  $('kWin').textContent=data.trades.win_rate==null?'—':Number(data.trades.win_rate).toFixed(1)+'%';
  $('kReturn').textContent=pct(data.trades.avg_return);
  renderClassStats();
  renderHorizons();
  renderSourceStats();
  renderReasons();
  updateSortIcons();
}

async function loadCounts(){
  const p=queryBase();
  const data=await api('/api/statistics?'+p);
  for(const c of ['A','B','C','D','E']){
    const row=data.classes.find(x=>x.signal_class===c);
    $('count'+c).textContent=row?row.total:'';
  }
  try{
    const acc=await api('/api/paper-account');
    $('countPaper').textContent=acc.total_open?acc.total_open:'';
  }catch{}
}

function renderPaperTrades(){
  const all=state.paperTradesData||[];
  const openTrades=all.filter(t=>t.state==='open');
  const closedTrades=all.filter(t=>t.state==='closed');

  $('paperOpenCount').textContent=`${openTrades.length} open`;
  $('paperClosedCount').textContent=`${closedTrades.length} closed`;

  // Compute total unrealized PnL across all open positions
  const totalUnrealizedPnL = openTrades.reduce((sum, t) => sum + Number(t.live_pnl_usdt || 0), 0);
  $('kpUnrealizedPnL').textContent = `${totalUnrealizedPnL >= 0 ? '+' : ''}$${num(totalUnrealizedPnL, 2)}`;
  $('kpUnrealizedPnL').className = `kvalue mono ${clsPct(totalUnrealizedPnL)}`;

  // Update Account KPIs if available
  const acc=state.paperAccount;
  if(acc){
    const equity = acc.current_balance + totalUnrealizedPnL;
    $('kpBalance').textContent=`$${num(equity,2)}`;
    $('kpPnL').textContent=`${acc.realized_pnl>=0?'+':''}$${num(acc.realized_pnl,2)}`;
    $('kpPnL').className=`kvalue mono ${clsPct(acc.realized_pnl)}`;
    $('kpWinRate').textContent=acc.win_rate!=null?`${acc.win_rate}% (${acc.wins}/${acc.total_closed})`:'—';
    $('kpLocked').textContent=`$${num(acc.locked_margin,2)}`;
    $('kpAvail').textContent=`$${num(acc.available_margin,2)}`;
    $('kpNextMargin').textContent=`$${num(acc.next_trade_margin,2)}`;
    const mPct = acc.margin_pct != null ? acc.margin_pct : 5;
    if($('kpNextMarginLabel'))$('kpNextMarginLabel').textContent=`Next Margin (${mPct}%)`;
  }

  // Render Open Positions Table
  const sortedOpen=sortData(openTrades,'paperOpen');
  $('paperOpenBody').innerHTML=sortedOpen.length?sortedOpen.map(t=>{
    const isSelected=state.activeSignal&&String(state.activeSignal.id)===String(t.signal_id);
    return`<tr class="clickable-row ${isSelected?'row-selected':''}" onclick="openTradeDrawer(${t.signal_id},${t.id})">
      <td>${time(t.opened_at)}</td>
      <td class="source bold">${sourceLink(t)}</td>
      <td class="mono bold">${esc(t.symbol)}</td>
      <td><span class="side ${esc(t.side)}">${esc(t.side)}</span></td>
      <td><span class="classbadge">${esc(t.signal_class)}</span></td>
      <td><span class="tp-badge" style="font-size:10px;padding:2px 6px">${esc(t.target_label?('Auto · '+t.target_label):'Auto')}</span></td>
      <td class="mono">$${num(t.margin_usdt,2)} (${t.leverage}x)</td>
      <td class="mono">${num(t.entry_price)}</td>
      <td class="mono bold"><span class="price-live"><span class="live-dot" title="Live Binance Stream"></span>${num(t.current_price)}</span></td>
      <td class="mono good">${num(t.tp_price)}</td>
      <td class="mono bad">${num(t.sl_price)}</td>
      <td class="mono ${clsPct(t.live_return_pct)}">${pct(t.live_return_pct)}</td>
      <td class="mono ${clsPct(t.live_pnl_usdt)}">${t.live_pnl_usdt>=0?'+':''}$${num(t.live_pnl_usdt,2)}</td>
      <td onclick="event.stopPropagation()"><button class="btn" style="padding:4px 8px;font-size:11px" onclick="closePaperPosition(${t.id})">Close</button></td>
    </tr>`;
  }).join(''):'<tr><td colspan="14"><div class="empty">No open paper positions. When signals confirm momentum (+%), trades will enter automatically.</div></td></tr>';

  // Render Signal Provider Performance Table
  const sourceUnrealized = {};
  openTrades.forEach(t => {
    const u = (t.username || '').toLowerCase();
    sourceUnrealized[u] = (sourceUnrealized[u] || 0) + Number(t.live_pnl_usdt || 0);
  });
  const sources=(state.paperSourcesData||[]).map(s => {
    const u = (s.username || '').toLowerCase();
    return {
      ...s,
      unrealized_pnl: sourceUnrealized[u] !== undefined ? sourceUnrealized[u] : Number(s.unrealized_pnl || 0),
    };
  });
  $('paperSourceCount').textContent=`${sources.length} providers`;
  const sortedSources=sortData(sources,'paperSources');
  $('paperSourcesBody').innerHTML=sortedSources.length?sortedSources.map(s=>`<tr>
    <td class="source bold"><span class="source">@${esc(s.username)}</span></td>
    <td class="mono">${s.total_trades}</td>
    <td class="mono">${s.open_trades}</td>
    <td class="mono">${s.closed_trades}</td>
    <td class="mono">${s.win_rate!=null?`${s.win_rate}% (${s.wins}/${s.closed_trades})`:'—'}</td>
    <td class="mono ${clsPct(s.avg_return)}">${pct(s.avg_return)}</td>
    <td class="mono ${clsPct(s.unrealized_pnl)}">${s.unrealized_pnl>=0?'+':''}$${num(s.unrealized_pnl,2)}</td>
    <td class="mono bold ${clsPct(s.realized_pnl)}">${s.realized_pnl>=0?'+':''}$${num(s.realized_pnl,2)}</td>
  </tr>`).join(''):'<tr><td colspan="8"><div class="empty">No paper trading history by signal provider yet.</div></td></tr>';

  // Render Closed History Table
  const sortedClosed=sortData(closedTrades,'paperClosed');
  $('paperClosedBody').innerHTML=sortedClosed.length?sortedClosed.map(t=>`<tr class="clickable-row ${state.activeSignal&&String(state.activeSignal.id)===String(t.signal_id)?'row-selected':''}" onclick="openTradeDrawer(${t.signal_id},${t.id})">
    <td>${time(t.closed_at)}</td>
    <td class="source bold">${sourceLink(t)}</td>
    <td class="mono bold">${esc(t.symbol)}${t.target_label?` <span class="tp-badge" style="font-size:10px;padding:2px 5px;margin-left:4px">${esc(t.target_label)}</span>`:''}</td>
    <td><span class="side ${esc(t.side)}">${esc(t.side)}</span></td>
    <td><span class="classbadge">${esc(t.signal_class)}</span></td>
    <td class="mono">$${num(t.margin_usdt,2)} (${t.leverage}x)</td>
    <td class="mono">${num(t.entry_price)}</td>
    <td class="mono">${num(t.close_price)}</td>
    <td><span class="mono ${(t.close_reason&&t.close_reason.startsWith('TP'))||t.close_reason==='Force TP'?'good':t.close_reason==='SL'?'bad':''} bold">${esc(t.close_reason)}</span></td>
    <td class="mono ${clsPct(t.return_pct)}">${pct(t.return_pct)}</td>
    <td class="mono ${clsPct(t.pnl_usdt)} bold">${t.pnl_usdt>=0?'+':''}$${num(t.pnl_usdt,2)}</td>
  </tr>`).join(''):'<tr><td colspan="11"><div class="empty">No closed paper trades yet.</div></td></tr>';
}

function setPaperMaxOpen(val){
  $('paperMaxOpen').value=val;
}

async function loadPaperTrades(){
  try{
    const p=queryBase();
    p.set('limit','1000');
    const [tradesRes, accRes, analyticsRes] = await Promise.all([
      api('/api/paper-trades?'+p),
      api('/api/paper-account'),
      api('/api/paper-analytics?'+p),
    ]);
    state.paperTradesData=tradesRes.items||[];
    setSources(state.paperTradesData);
    state.paperAccount=accRes;
    state.paperSourcesData=analyticsRes.sources||[];
    renderPaperTrades();
    updateSortIcons();
  }catch(e){
    console.error('Failed to load paper trades:', e);
  }
}

async function closePaperPosition(tradeId){
  if(!confirm('Close this paper position now at current Binance market price?'))return;
  try{
    await api(`/api/paper-trades/${tradeId}/close`,{method:'POST'});
    await loadPaperTrades();
  }catch(e){
    alert(e.message);
  }
}

async function loadSettings(){
  const s=await api('/api/settings');
  let unit=60,val=Number(s.threads_max_post_age_seconds||0)/60;
  if(s.threads_max_post_age_seconds&&s.threads_max_post_age_seconds%3600===0){
    unit=3600;
    val=s.threads_max_post_age_seconds/3600;
  }
  $('maxAgeUnit').value=String(unit);
  $('maxAgeValue').value=val;
  $('pollSeconds').value=s.threads_poll_seconds;
  $('pollConcurrency').value=s.threads_poll_concurrency;
  $('fetchLimit').value=s.threads_fetch_limit;
  $('watchlist').value=(s.threads_watchlist||[]).join('\n');
  $('paperEnabled').value=s.paper_trading_enabled===false?'false':'true';
  $('paperInitialBalance').value=s.paper_initial_balance??20.0;
  $('paperMarginPct').value=s.paper_margin_pct??5.0;
  $('paperMaxExposurePct').value=s.paper_max_exposure_pct??50.0;
  $('paperLeverage').value=s.paper_leverage??5;

  $('paperMaxOpen').value=s.paper_max_open!=null?s.paper_max_open:10;

  $('paperFeeRatePct').value=s.paper_fee_rate_pct??0.05;
  if($('paperForceTpEnabled'))$('paperForceTpEnabled').checked=Boolean(s.paper_force_tp_enabled);
  if($('paperForceTpPct'))$('paperForceTpPct').value=s.paper_force_tp_pct??10.0;
  if($('paperForceTpMode'))$('paperForceTpMode').value=s.paper_force_tp_mode||'roe';
}

async function saveSettings(){
  const usernames=$('watchlist').value.split(/[\n,]+/).map(x=>x.trim()).filter(Boolean);
  const body={
    threads_max_post_age_seconds:Math.round(Number($('maxAgeValue').value||0)*Number($('maxAgeUnit').value)),
    threads_poll_seconds:Number($('pollSeconds').value),
    threads_poll_concurrency:Number($('pollConcurrency').value),
    threads_fetch_limit:Number($('fetchLimit').value),
    threads_watchlist:usernames,
    paper_trading_enabled:$('paperEnabled').value==='true',
    paper_initial_balance:Number($('paperInitialBalance').value||20.0),
    paper_margin_pct:Number($('paperMarginPct').value||5.0),
    paper_max_exposure_pct:Number($('paperMaxExposurePct').value||50.0),
    paper_leverage:Number($('paperLeverage').value||5),
    paper_max_open:Math.max(0,Math.min(1000,Math.round(Number($('paperMaxOpen').value||0)))),
    paper_fee_rate_pct:Number($('paperFeeRatePct').value||0.05),
    paper_force_tp_enabled:$('paperForceTpEnabled')?$('paperForceTpEnabled').checked:false,
    paper_force_tp_pct:Number($('paperForceTpPct')?.value||10.0),
    paper_force_tp_mode:$('paperForceTpMode')?.value||'roe',
  };
  $('saveStatus').textContent='Saving…';
  try{
    await api('/api/settings',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    $('saveStatus').textContent='Saved';
    setTimeout(()=>$('saveStatus').textContent='',1800);
  }catch(e){
    $('saveStatus').textContent=e.message;
  }
}

async function loadHealth(){
  try{
    const h=await api('/api/health');
    $('healthDot').className='dot'+(h.ok?'':' bad');
    $('healthText').textContent=`Threads ${h.watchlist_count} · Binance ${h.binance_live_streams} · Vision ${h.vision_enabled?'on':'off'}`;
  }catch{
    $('healthDot').className='dot bad';
    $('healthText').textContent='Disconnected';
  }
}

/* TradingView Chart & Drawer Controller */
let activeTvSymbol = '';
function loadTVChart(symbol){
  const cleanSym=String(symbol||'BTCUSDT').toUpperCase().replace(/[^A-Z0-9]/g,'');
  const tvSymbol=`BINANCE:${cleanSym}.P`;
  if(activeTvSymbol===tvSymbol)return;
  activeTvSymbol=tvSymbol;
  const container=$('tradingview_chart');
  if(!container)return;
  container.innerHTML='';
  if(typeof TradingView!=='undefined'){
    try{
      new TradingView.widget({
        autosize:true,
        symbol:tvSymbol,
        interval:"15",
        timezone:"Etc/UTC",
        theme:"dark",
        style:"1",
        locale:"en",
        toolbar_bg:"#0d1422",
        enable_publishing:false,
        hide_top_toolbar:false,
        hide_legend:false,
        save_image:false,
        container_id:"tradingview_chart",
        backgroundColor:"#0b111e",
        gridColor:"rgba(36, 49, 74, 0.4)",
      });
    }catch(e){
      console.error('TradingView widget initialization failed:', e);
    }
  }
}

async function openTradeDrawer(id, paperTradeId = null){
  id = Number(id);
  let s = (state.signalsData||[]).find(x=>Number(x.id)===id) ||
          (state.tradesData||[]).find(x=>Number(x.signal_id||x.id)===id);
  let pt = (state.paperTradesData||[]).find(x=>paperTradeId ? Number(x.id)===Number(paperTradeId) : Number(x.signal_id)===id);

  if(!s || !s.post_text){
    try{
      const fetched = await api('/api/signals/' + id);
      s = fetched;
      if(!pt && fetched.paper_trades && fetched.paper_trades.length){
        pt = fetched.paper_trades.find(x=>paperTradeId ? Number(x.id)===Number(paperTradeId) : x.state==='open') || fetched.paper_trades[0];
      }
    }catch(err){
      console.warn('Could not fetch full signal details:', err);
      if(pt){
        s = {
          id: pt.signal_id,
          symbol: pt.symbol,
          side: pt.side,
          signal_class: pt.signal_class,
          current_price: pt.current_price,
          stop_loss: pt.sl_price,
          targets: pt.tp_price ? [pt.tp_price] : [],
          entries: [pt.entry_price],
          username: pt.username,
          post_url: pt.post_url,
          post_created_at: pt.post_created_at,
          post_text: pt.post_text,
          media: pt.media,
        };
      }
    }
  }
  if(!s) return;
  state.activeSignal = s;
  state.activePaperTrade = pt;

  $('drawerSideBadge').textContent = s.side || 'NONE';
  $('drawerSideBadge').className = `side ${s.side || 'NONE'}`;
  $('drawerSymbol').textContent = s.symbol;
  $('drawerClassBadge').textContent = s.signal_class || '—';
  $('drawerCurrentPrice').textContent = s.current_price ? `Current: ${num(s.current_price)}` : '';

  // Dedicated Paper Position Section
  const paperSec = $('drawerPaperSection');
  if(pt){
    paperSec.classList.remove('hidden');
    $('drawerPaperAuthor').textContent = '@' + (pt.username || s.username || 'unknown');
    $('drawerPaperBadge').textContent = pt.target_label ? ('Auto · ' + pt.target_label) : (pt.state === 'open' ? 'Active Paper Trade' : 'Closed Paper Trade');
    $('drawerPaperMargin').textContent = `$${num(pt.margin_usdt, 2)} (${pt.leverage}x)`;
    $('drawerPaperNotional').textContent = `$${num(pt.notional_usdt, 2)} USDT`;
    $('drawerPaperEntry').textContent = num(pt.entry_price);

    const ret = pt.state === 'open' ? pt.live_return_pct : pt.return_pct;
    const pnl = pt.state === 'open' ? pt.live_pnl_usdt : pt.pnl_usdt;

    $('drawerPaperReturn').textContent = pct(ret);
    $('drawerPaperReturn').className = `stat-val mono ${clsPct(ret)}`;
    $('drawerPaperPnl').textContent = `${pnl >= 0 ? '+' : ''}$${num(pnl, 2)}`;
    $('drawerPaperPnl').className = `stat-val mono ${clsPct(pnl)}`;

    const closeBtn = $('drawerPaperCloseBtn');
    if(pt.state === 'open'){
      closeBtn.style.display = 'block';
      closeBtn.onclick = async () => {
        await closePaperPosition(pt.id);
        closeDrawer();
      };
    }else{
      closeBtn.style.display = 'none';
    }
  }else{
    paperSec.classList.add('hidden');
  }

  const entryVal = entryNumeric(s);
  $('statEntry').textContent = entryText(s);

  if(s.current_price&&entryVal){
    const diffPct=((s.current_price/entryVal)-1)*100*(s.side==='SHORT'?-1:1);
    $('statDistEntry').textContent=pct(diffPct);
    $('statDistEntry').className=`stat-val mono ${clsPct(diffPct)}`;
  }else{
    $('statDistEntry').textContent='—';
    $('statDistEntry').className='stat-val mono';
  }

  $('statSL').textContent=num(s.stop_loss);
  if(s.stop_loss&&entryVal){
    const slDist=Math.abs((s.stop_loss/entryVal)-1)*100;
    $('statRiskPct').textContent=`-${slDist.toFixed(2)}%`;
  }else{
    $('statRiskPct').textContent='—';
  }

  const tp1=s.targets?.[0];
  $('statTP1').textContent=num(tp1);

  if(entryVal&&tp1&&s.stop_loss){
    const reward=Math.abs(tp1-entryVal);
    const risk=Math.abs(entryVal-s.stop_loss);
    if(risk>0){
      const rr=(reward/risk).toFixed(2);
      $('statRR').textContent=`${rr}:1`;
      $('statRR').className=`stat-val mono bold ${Number(rr)>=2?'good':'warn'}`;
    }else{
      $('statRR').textContent='—';
    }
  }else{
    $('statRR').textContent='—';
    $('statRR').className='stat-val mono bold';
  }

  // Render TP Ladder
  const ladderWrap=$('tpLadderWrap');
  const ladder=$('tpLadder');
  if(s.targets&&s.targets.length){
    ladderWrap.classList.remove('hidden');
    ladder.innerHTML=s.targets.map((tp,i)=>{
      const gain=entryVal?Math.abs((tp/entryVal)-1)*100:null;
      return`<span class="tp-badge">TP${i+1}: ${num(tp)} ${gain?`(+${gain.toFixed(2)}%)`:''}</span>`;
    }).join('');
  }else{
    ladderWrap.classList.add('hidden');
  }

  // Provenance & Evidence
  $('provAuthor').textContent='@'+(s.username||'unknown');
  $('provTime').textContent=time(s.post_created_at);
  if(s.post_url){
    $('provLink').href=s.post_url;
    $('provLink').classList.remove('hidden');
  }else{
    $('provLink').classList.add('hidden');
  }

  const rawPost=s.post_text||(s.evidence?.plan||[]).map(x=>x.text).join('\n')||'Signal extracted from Threads post.';
  $('provText').textContent=rawPost;

  // Attached images
  const imagesContainer=$('provImages');
  const imgs=s.media||[];
  if(imgs.length){
    imagesContainer.innerHTML=imgs.map(u=>`<a href="${esc(u)}" target="_blank" rel="noopener"><img class="prov-thumb" src="${esc(u)}" alt="Attached evidence"></a>`).join('');
  }else{
    imagesContainer.innerHTML='';
  }

  // Setup Order Slip
  setOrderType(entryVal?'limit':'market',false);
  $('btnBinanceLink').href=`https://www.binance.com/en/futures/${s.symbol.toUpperCase()}`;
  updateSlipButton();
  updateSlipSummary();

  // Load Chart
  loadTVChart(s.symbol);

  // Show Drawer & Overlay
  $('drawerOverlay').classList.add('active');
  $('tradeDrawer').classList.add('active');

  // Highlight row in table
  document.querySelectorAll('tr.clickable-row').forEach(r=>r.classList.remove('row-selected'));
  if(state.view==='all'||['A','B','C','D','E'].includes(state.view))renderSignals();
  else if(state.view==='traded')renderTrades();
  else if(state.view==='paper')renderPaperTrades();
}

function updateSlipButton(){
  const s=state.activeSignal;
  if(!s)return;
  const isTraded=s.review_status==='traded'||s.state==='open'||s.state==='closed';
  $('btnTradeLabel').textContent=isTraded?'✓ Marked as Traded':'⚡ Record as Traded';
  $('slipStatus').textContent='';
}

function setOrderType(type,recalc=true){
  state.slipType=type;
  $('orderTypeMarket').classList.toggle('active',type==='market');
  $('orderTypeLimit').classList.toggle('active',type==='limit');
  const s=state.activeSignal;
  if(s){
    const entryVal=entryNumeric(s);
    $('slipExecPrice').value=type==='market'?(s.current_price||entryVal||''):(entryVal||s.current_price||'');
  }
  if(recalc)updateSlipSummary();
}

function updateSlipSummary(){
  const s=state.activeSignal;
  const margin=Number($('slipMargin').value||100);
  const lev=Number($('slipLeverage').value||10);
  const notional=margin*lev;
  $('slipNotional').textContent=`$${num(notional,2)} USDT (${lev}x)`;

  const price=Number($('slipExecPrice').value||(s?s.current_price||entryNumeric(s):0));
  if(s&&price>0){
    const tp1=s.targets?.[0];
    if(tp1){
      const gainPct=Math.abs((tp1/price)-1);
      const estPnl=notional*gainPct;
      $('slipEstPnl').textContent=`+$${num(estPnl,2)} (+${(gainPct*lev*100).toFixed(1)}%)`;
    }else{
      $('slipEstPnl').textContent='—';
    }
    if(s.stop_loss){
      const lossPct=Math.abs((s.stop_loss/price)-1);
      const estLoss=notional*lossPct;
      $('slipEstLoss').textContent=`-$${num(estLoss,2)} (-${(lossPct*lev*100).toFixed(1)}%)`;
    }else{
      $('slipEstLoss').textContent='—';
    }
  }else{
    $('slipEstPnl').textContent='—';
    $('slipEstLoss').textContent='—';
  }
}

async function submitTradeAction(){
  const s=state.activeSignal;
  if(!s)return;
  $('btnTradeLabel').textContent='Saving…';
  try{
    await api(`/api/signals/${s.id||s.signal_id}/status`,{
      method:'PATCH',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({status:'traded'})
    });
    s.review_status='traded';
    $('slipStatus').innerHTML='<span class="good">✓ Recorded in Traded journal!</span>';
    updateSlipButton();
    await loadSignals();
    await loadCounts();
  }catch(e){
    $('slipStatus').innerHTML=`<span class="bad">${esc(e.message)}</span>`;
    updateSlipButton();
  }
}

function toggleDrawerExpand(){
  const d=$('tradeDrawer');
  d.classList.toggle('expanded');
  $('drawerExpandBtn').textContent=d.classList.contains('expanded')?'🗗':'⛶';
}

function closeDrawer(){
  $('drawerOverlay').classList.remove('active');
  $('tradeDrawer').classList.remove('active');
  $('tradeDrawer').classList.remove('expanded');
  $('drawerExpandBtn').textContent='⛶';
  state.activeSignal=null;
  document.querySelectorAll('tr.clickable-row').forEach(r=>r.classList.remove('row-selected'));
}

document.addEventListener('keydown',e=>{
  if(e.key==='Escape')closeDrawer();
});

function showPage(view){
  state.view=view;
  document.querySelectorAll('.tab').forEach(b=>b.classList.toggle('active',b.dataset.view===view));
  $('signalsPage').classList.toggle('active',view==='all'||['A','B','C','D','E'].includes(view));
  $('tradedPage').classList.toggle('active',view==='traded');
  $('paperPage').classList.toggle('active',view==='paper');
  $('statisticsPage').classList.toggle('active',view==='statistics');
  $('settingsPage').classList.toggle('active',view==='settings');
  $('toolbar').classList.toggle('hidden',view==='settings');
  document.querySelectorAll('.signalOnly').forEach(x=>x.classList.toggle('hidden',view!=='all'&&!['A','B','C','D','E'].includes(view)));
  loadCurrent();
}

async function loadCurrent(){
  try{
    if(state.view==='all'||['A','B','C','D','E'].includes(state.view))await loadSignals();
    else if(state.view==='traded')await loadTrades();
    else if(state.view==='paper')await loadPaperTrades();
    else if(state.view==='statistics')await loadStats();
    else if(state.view==='settings')await loadSettings();
    $('updatedAt').textContent='Updated '+new Date().toLocaleTimeString();
    await loadCounts();
  }catch(e){
    console.error(e);
    $('updatedAt').textContent=e.message;
  }
}

document.querySelectorAll('th.sortable').forEach(th=>{
  th.onclick=()=>{
    const tbl=th.dataset.table;
    const key=th.dataset.key;
    if(!tbl||!key)return;
    if(!sortState[tbl])sortState[tbl]={key:key,dir:'asc'};
    else if(sortState[tbl].key===key){
      sortState[tbl].dir=sortState[tbl].dir==='asc'?'desc':'asc';
    }else{
      sortState[tbl].key=key;
      const defaultDesc=['post_created_at','traded_at','opened_at','closed_at','directional_since_signal_pct','current_price','open_price','display_price','ret','return_pct','live_return_pct','pnl_usdt','live_pnl_usdt','unrealized_pnl','realized_pnl','total','traded','ignored','unreviewed','signals','avg_1m','avg_5m','avg_15m','avg_30m','avg_return'];
      sortState[tbl].dir=defaultDesc.includes(key)?'desc':'asc';
    }
    updateSortIcons();
    if(tbl==='signals')renderSignals();
    else if(tbl==='trades')renderTrades();
    else if(tbl==='paperOpen'||tbl==='paperClosed'||tbl==='paperSources')renderPaperTrades();
    else if(tbl==='classStats')renderClassStats();
    else if(tbl==='horizons')renderHorizons();
    else if(tbl==='sources')renderSourceStats();
    else if(tbl==='reasons')renderReasons();
  };
});

document.querySelectorAll('.tab').forEach(b=>b.onclick=()=>showPage(b.dataset.view));
document.querySelectorAll('#windowSeg button').forEach(b=>b.onclick=()=>{
  document.querySelectorAll('#windowSeg button').forEach(x=>x.classList.remove('active'));
  b.classList.add('active');
  state.hours=Number(b.dataset.hours);
  $('startDate').value='';
  $('endDate').value='';
  state.startDate='';
  state.endDate='';
  loadCurrent();
});
$('startDate').onchange=()=>{
  state.startDate=$('startDate').value;
  if(state.startDate||state.endDate){
    document.querySelectorAll('#windowSeg button').forEach(x=>x.classList.remove('active'));
    state.hours=0;
  }
  loadCurrent();
};
$('endDate').onchange=()=>{
  state.endDate=$('endDate').value;
  if(state.startDate||state.endDate){
    document.querySelectorAll('#windowSeg button').forEach(x=>x.classList.remove('active'));
    state.hours=0;
  }
  loadCurrent();
};
$('clearDateBtn').onclick=()=>{
  $('startDate').value='';
  $('endDate').value='';
  state.startDate='';
  state.endDate='';
  document.querySelectorAll('#windowSeg button').forEach(x=>x.classList.remove('active'));
  const allBtn=document.querySelector('#windowSeg button[data-hours="0"]');
  if(allBtn)allBtn.classList.add('active');
  state.hours=0;
  loadCurrent();
};
$('sideFilter').onchange=loadCurrent;
$('statusFilter').onchange=loadCurrent;
$('sourceFilter').onchange=loadCurrent;
$('refreshBtn').onclick=loadCurrent;
$('saveSettings').onclick=saveSettings;

updateSortIcons();
loadHealth();
loadSettings();
loadCurrent();
setInterval(loadHealth,15000);
// Main view refresh every 30s
setInterval(()=>{if(state.view!=='settings'&&state.view!=='paper')loadCurrent()},30000);
// Paper trading view fast refresh every 5s for live Binance mark prices & PnL
setInterval(()=>{if(state.view==='paper')loadPaperTrades()},5000);
</script>
</body>
</html>''')
