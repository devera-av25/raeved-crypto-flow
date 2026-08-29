def execution_diagnostics_ui_injection() -> str:
    """Expose downstream execution blockers beside the upstream viability state."""
    return r'''
<style>
.statusbadge.blocked,.statusbadge.rejected,.statusbadge.failed,.statusbadge.conflicted{color:#ff667e!important;border-color:rgba(255,102,126,.34)!important;background:rgba(255,102,126,.09)!important}
.statusbadge.research_only{color:#f4c45f!important;border-color:rgba(244,196,95,.34)!important;background:rgba(244,196,95,.09)!important}
.statusbadge.authorized{color:#8fb8ff!important;border-color:rgba(143,184,255,.32)!important;background:rgba(143,184,255,.08)!important}
.statusbadge.shadowed{color:#aab4ff!important;border-color:rgba(170,180,255,.32)!important;background:rgba(170,180,255,.08)!important}
.execdiag-inline{margin-top:5px;max-width:240px;font-size:9px;line-height:1.3;color:#ff899b;overflow-wrap:anywhere}.execdiag-inline.warn{color:#f4c45f}.execdiag-banner{margin:0 0 7px;padding:7px 9px;border:1px solid rgba(255,102,126,.25);border-radius:8px;background:rgba(255,102,126,.055);font-size:10px;line-height:1.45;color:#b8c4d8}.execdiag-banner.warn{border-color:rgba(244,196,95,.28);background:rgba(244,196,95,.05)}.execdiag-banner b{color:#eef4ff}.execdiag-stage{font:750 9px ui-monospace,SFMono-Regular,Menlo,monospace;text-transform:uppercase;letter-spacing:.04em;color:#8192ad}.execdiag-trail{margin-top:3px;color:#8293ae}
</style>
<script>
(()=>{
const body=document.getElementById('outcomeBody');if(!body||window.__raevedExecutionDiagnosticsUI)return;window.__raevedExecutionDiagnosticsUI=true;
let latest=[];let loading=false;let decorateTimer=null;
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot',"'":'&#039;'}[c]));
const issueStatuses=new Set(['blocked','rejected','failed','conflicted','research_only']);
function ensureStatusOptions(){const select=document.getElementById('ledgerStatus');if(!select)return;const options=[['blocked','Blocked'],['research_only','Research only'],['rejected','Rejected'],['failed','Failed'],['conflicted','Conflicted'],['shadowed','Shadowed'],['authorized','Authorized']];for(const [value,label] of options){if(!select.querySelector(`option[value="${value}"]`)){const option=document.createElement('option');option.value=value;option.textContent=label;select.appendChild(option)}}}
function query(){const active=document.querySelector('#windowSeg button.active');const h=active?.dataset?.hours||'24';const s=document.getElementById('sourceFilter')?.value||'';const m=document.getElementById('scoreFilter')?.value||'0';const q=new URLSearchParams({window_hours:h,min_score:m});if(s)q.set('source',s);return q}
function primaryOutcome(row){return Number(row.return_5m??row.return_15m??row.return_1m??row.return_30s??-Infinity)}
function visibleRows(){const needle=(document.getElementById('ledgerSearch')?.value||'').trim().toLowerCase();const wantedSide=document.getElementById('ledgerSide')?.value||'';const wantedStatus=document.getElementById('ledgerStatus')?.value||'';const sort=document.getElementById('ledgerSort')?.value||'newest';return latest.filter(row=>{const side=String(row.call_side||row.side||'NONE').toUpperCase();const status=String(row.execution_status||'research').toLowerCase();const haystack=`${row.symbol||''} ${row.username||''}`.toLowerCase();return(!needle||haystack.includes(needle))&&(!wantedSide||side===wantedSide)&&(!wantedStatus||status===wantedStatus)}).sort((a,b)=>{if(sort==='outcome')return primaryOutcome(b)-primaryOutcome(a);if(sort==='viability')return Number(b.viability?.viability_score||0)-Number(a.viability?.viability_score||0);if(sort==='quality')return Number(b.score||0)-Number(a.score||0);return String(b.post_created_at||b.created_at||'').localeCompare(String(a.post_created_at||a.created_at||''))})}
function statusLabel(value){return String(value||'').replaceAll('_',' ').toUpperCase()}
function trail(row){const events=Array.isArray(row.execution_history)?[...row.execution_history].reverse():[];const states=[];for(const event of events){const state=statusLabel(event.status);if(state&&states[states.length-1]!==state)states.push(state)}return states.slice(-5).join(' → ')}
function decorate(){ensureStatusOptions();const data=visibleRows();const domRows=[...body.querySelectorAll('tr[data-ledger-row="true"]')];domRows.forEach((tr,index)=>{tr.querySelectorAll('.execdiag-inline,.execdiag-banner').forEach(node=>node.remove());const row=data[index];if(!row||!row.execution_reason)return;const status=String(row.execution_status||'').toLowerCase();if(!issueStatuses.has(status)&&status!=='shadowed'&&status!=='authorized')return;const warn=status==='research_only'||status==='authorized'||status==='shadowed';const cells=tr.children;if(cells.length<10)return;const statusCell=cells[8],detailsCell=cells[9];const inline=document.createElement('div');inline.className=`execdiag-inline${warn?' warn':''}`;inline.textContent=row.execution_reason;statusCell.appendChild(inline);const banner=document.createElement('div');banner.className=`execdiag-banner${warn?' warn':''}`;const history=trail(row);banner.innerHTML=`<div><span class="execdiag-stage">${esc(row.execution_stage||'execution')}</span> · <b>${esc(statusLabel(status))}</b></div><div>${esc(row.execution_reason)}</div>${history?`<div class="execdiag-trail"><b>Trail</b> ${esc(history)}</div>`:''}`;detailsCell.insertBefore(banner,detailsCell.firstChild)})}
function scheduleDecorate(){clearTimeout(decorateTimer);decorateTimer=setTimeout(decorate,60)}
async function refresh(){if(loading)return;loading=true;try{const response=await fetch('/api/analytics?'+query());if(response.ok){const data=await response.json();latest=data.recent_outcomes||[];scheduleDecorate()}}catch(error){console.debug('execution diagnostics refresh',error)}finally{loading=false}}
new MutationObserver(()=>scheduleDecorate()).observe(body,{childList:true});
['ledgerSearch','ledgerSide','ledgerStatus','ledgerSort','sourceFilter','scoreFilter'].forEach(id=>document.getElementById(id)?.addEventListener(id==='ledgerSearch'?'input':'change',scheduleDecorate));
document.getElementById('windowSeg')?.addEventListener('click',()=>setTimeout(refresh,150));
ensureStatusOptions();setTimeout(refresh,500);setInterval(()=>{if(!document.hidden)refresh()},5000);
})();
</script>
'''
