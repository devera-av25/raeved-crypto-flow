from fastapi.responses import HTMLResponse


def dashboard_html() -> HTMLResponse:
    return HTMLResponse('''<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Raeved Crypto Flow</title>
<style>
body{font-family:Inter,system-ui,sans-serif;background:#0b1020;color:#e8ecf4;margin:0;padding:24px}.wrap{max-width:1200px;margin:auto}
h1{margin:0 0 6px}.muted{color:#91a0b8}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin:20px 0}
.card{background:#121a2d;border:1px solid #26324a;border-radius:14px;padding:16px}.big{font-size:24px;font-weight:700}table{width:100%;border-collapse:collapse;background:#121a2d;border-radius:14px;overflow:hidden}th,td{padding:10px;border-bottom:1px solid #26324a;text-align:left;font-size:13px}th{color:#91a0b8}.ok{color:#5ee6a8}.warn{color:#ffd166}
</style></head><body><div class="wrap"><h1>Raeved Crypto Flow</h1><div class="muted">Paper-trading research dashboard · live data, virtual funds only</div>
<div class="grid"><div class="card"><div class="muted">Paper equity</div><div id="equity" class="big">—</div></div><div class="card"><div class="muted">Cash</div><div id="cash" class="big">—</div></div><div class="card"><div class="muted">Posts seen</div><div id="posts" class="big">—</div></div><div class="card"><div class="muted">Mock trades</div><div id="trades" class="big">—</div></div></div>
<h2>Latest signals</h2><table><thead><tr><th>Time</th><th>Source</th><th>Asset</th><th>Side</th><th>Score</th><th>Reason</th></tr></thead><tbody id="signals"></tbody></table>
<h2>Latest posts</h2><table><thead><tr><th>Detected</th><th>Source</th><th>Text</th></tr></thead><tbody id="feed"></tbody></table></div>
<script>
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#039;'}[c]));
async function refresh(){const r=await fetch('/api/state');const d=await r.json();
document.querySelector('#equity').textContent='$'+Number(d.portfolio.equity_usdt).toLocaleString(undefined,{maximumFractionDigits:2});
document.querySelector('#cash').textContent='$'+Number(d.portfolio.cash_usdt).toLocaleString(undefined,{maximumFractionDigits:2});
document.querySelector('#posts').textContent=d.activity.posts.length;document.querySelector('#trades').textContent=d.activity.trades.length;
document.querySelector('#signals').innerHTML=d.activity.signals.slice(0,20).map(x=>`<tr><td>${esc(x.created_at)}</td><td>@${esc(x.username)}</td><td>${esc(x.symbol)}</td><td>${esc(x.side)}</td><td>${esc(x.score)}</td><td>${esc(x.reason)}</td></tr>`).join('');
document.querySelector('#feed').innerHTML=d.activity.posts.slice(0,20).map(x=>`<tr><td>${esc(x.detected_at)}</td><td>@${esc(x.username)}</td><td>${esc(x.text)}</td></tr>`).join('');}
refresh();setInterval(refresh,3000);
</script></body></html>''')
