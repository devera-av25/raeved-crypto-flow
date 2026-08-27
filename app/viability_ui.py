def viability_ui_injection() -> str:
    """Progressively enhance the existing dashboard with live viability.

    Keeping this isolated avoids coupling the large single-file dashboard renderer
    to the market-analysis implementation. It can be folded into the dashboard
    renderer later once the viability UX settles.
    """

    return r'''
<style>
.viability-cell{min-width:270px;max-width:330px}.vbox{display:grid;gap:4px}.vtop{display:flex;align-items:center;gap:7px;flex-wrap:wrap}.vbadge{display:inline-flex;padding:3px 7px;border-radius:999px;font-size:9px;font-weight:850;letter-spacing:.04em;text-transform:uppercase;border:1px solid #2b3853;background:#111b2f;color:#aebbd0}.vbadge.good{color:#42d9a7;border-color:rgba(66,217,167,.28);background:rgba(66,217,167,.07)}.vbadge.bad{color:#ff667e;border-color:rgba(255,102,126,.28);background:rgba(255,102,126,.07)}.vbadge.warn{color:#f4c45f;border-color:rgba(244,196,95,.28);background:rgba(244,196,95,.07)}.vscore{font:700 10px ui-monospace,SFMono-Regular,Menlo,monospace;color:#aab6cc}.vline{font-size:10px;color:#8293ae;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.vline b{font-weight:750;color:#dbe5f4}.vline .pos{color:#42d9a7}.vline .neg{color:#ff667e}.vline .neutral{color:#aab6cc}.vprice{font:800 11px ui-monospace,SFMono-Regular,Menlo,monospace;color:#eef4ff}
</style>
<script>
(()=>{
const body=document.getElementById('outcomeBody');if(!body)return;
let latest=[];let loading=false;
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#039;'}[c]));
const pct=v=>v==null||!Number.isFinite(Number(v))?'—':`${Number(v)>=0?'+':''}${Number(v).toFixed(2)}%`;
const px=v=>v==null||!Number.isFinite(Number(v))?'—':Number(v).toLocaleString(undefined,{maximumSignificantDigits:10});
const tone=v=>v==null?'neutral':Number(v)>0?'pos':Number(v)<0?'neg':'neutral';
function query(){const active=document.querySelector('#windowSeg button.active');const h=active?.dataset?.hours||'24';const s=document.getElementById('sourceFilter')?.value||'';const m=document.getElementById('scoreFilter')?.value||'0';const q=new URLSearchParams({window_hours:h,min_score:m});if(s)q.set('source',s);return q}
function badgeTone(status){status=String(status||'');if(['entry_zone','moving_as_expected','better_price_recovering','fresh_market_call'].includes(status))return'good';if(['invalidated','targets_complete','against_signal'].includes(status))return'bad';if(['too_late','target_hit','entry_zone_weak','better_price_watch','stale_market_call','no_entry_reference'].includes(status))return'warn';return''}
function html(row){const v=row?.viability;if(!v)return'<div class="vbox"><div class="vtop"><span class="vbadge">waiting for market context</span></div></div>';const move=v.directional_move_pct;const mom=[['1m',v.momentum_1m_pct],['5m',v.momentum_5m_pct],['15m',v.momentum_15m_pct]].filter(x=>x[1]!=null).map(x=>`${x[0]} ${pct(x[1])}`).join(' · ')||'—';const path=(v.best_directional_move_pct!=null||v.worst_directional_move_pct!=null)?`best ${pct(v.best_directional_move_pct)} · worst ${pct(v.worst_directional_move_pct)}`:'path —';const targets=v.targets_total?`TP ${v.tp_hit_count}/${v.targets_total}${v.next_target!=null?` · next ${px(v.next_target)} (${pct(v.next_target_distance_pct)})`:''}`:'TP —';const sl=v.stop_loss_touched?'SL TOUCHED':'SL not touched';const tpProgress=v.tp1_progress_pct==null?'':` · TP1 progress ${Number(v.tp1_progress_pct).toFixed(0)}%`;return`<div class="vbox" title="${esc(v.reason||'')}"><div class="vtop"><span class="vbadge ${badgeTone(v.status)}">${esc(v.label||v.status||'viability')}</span><span class="vscore">V ${Number(v.viability_score??0).toFixed(0)}/100</span></div><div class="vline"><b>now</b> <span class="vprice">${esc(px(v.current_price??row.current_price))}</span> · <b>vs entry</b> <span class="${tone(move)}">${pct(move)}</span></div><div class="vline"><b>momentum</b> ${esc(v.momentum_state||'—')} · ${esc(mom)}</div><div class="vline"><b>path</b> ${esc(path)}${esc(tpProgress)}</div><div class="vline"><b>state</b> ${esc(targets)} · ${esc(sl)}</div></div>`}
function ensureHeader(){const tr=body.closest('table')?.querySelector('thead tr');if(!tr||tr.querySelector('.viability-head'))return;const th=document.createElement('th');th.className='viability-head';th.textContent='Current viability';tr.insertBefore(th,tr.children[5]||null)}
function decorate(){ensureHeader();const trs=[...body.querySelectorAll(':scope > tr')];trs.forEach((tr,i)=>{if(!tr.children.length)return;let td=tr.querySelector(':scope > td.viability-cell');if(!td){td=document.createElement('td');td.className='viability-cell';tr.insertBefore(td,tr.children[5]||null)}td.innerHTML=html(latest[i])})}
async function refresh(){if(loading)return;loading=true;try{const r=await fetch('/api/analytics?'+query());if(!r.ok)return;const data=await r.json();latest=data.recent_outcomes||[];decorate()}catch(e){console.debug('viability refresh',e)}finally{loading=false}}
new MutationObserver(()=>decorate()).observe(body,{childList:true});
document.getElementById('windowSeg')?.addEventListener('click',()=>setTimeout(refresh,150));document.getElementById('sourceFilter')?.addEventListener('change',()=>setTimeout(refresh,50));document.getElementById('scoreFilter')?.addEventListener('change',()=>setTimeout(refresh,50));
setTimeout(refresh,350);setInterval(()=>{if(!document.hidden)refresh()},5000);
})();
</script>
'''
