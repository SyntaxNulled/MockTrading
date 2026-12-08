'use strict';
const $ = id => document.getElementById(id);
const money = x => x == null ? 'Unavailable' : new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',maximumFractionDigits:2}).format(x);
const num = x => Number(x).toLocaleString('en-US',{maximumFractionDigits:8});
const esc = x => String(x ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const pnl = x => `<span class="${x>=0?'positive':'negative'}">${x>=0?'+':''}${money(x)}</span>`;
let selected=null, currentQuote=null, pricePoints=[], busy=false, searchVersion=0, chartVersion=0;
async function api(path, body) {
 const response=await fetch(path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 const data=await response.json();
 if(!response.ok) throw new Error(typeof data.detail==='string'?data.detail:'Invalid input; check your order fields.');
 return data;
}
function table(headers,rows){return `<table><thead><tr>${headers.map(h=>`<th scope="col">${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr>${r.map(c=>`<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table>`;}
function plot(target, series, candles=false){
 const el=$(target);el.replaceChildren();
 const values=series.flatMap(s=>s.points.flatMap(p=>candles?[p.low,p.high]:[p.value]));
 if(!values.length){el.textContent='History will appear as observations become available.';return;}
 let lo=Math.min(...values),hi=Math.max(...values); if(lo===hi){lo-=1;hi+=1;}
 const w=720,h=240,pad=40;const y=v=>h-pad-(v-lo)/(hi-lo)*(h-pad*2);
 const maxN=Math.max(...series.map(s=>s.points.length));const x=i=>pad+i*(w-2*pad)/Math.max(maxN-1,1);
 let html='';for(let i=0;i<=4;i++){const v=lo+(hi-lo)*i/4;html+=`<line x1="${pad}" y1="${y(v)}" x2="${w-pad}" y2="${y(v)}" stroke="#2b3d4b"/><text x="0" y="${y(v)}" fill="#acbfcd" font-size="10">${v.toFixed(1)}</text>`;}
 for(const s of series){
  if(candles){const width=Math.min(9,(w-2*pad)/s.points.length*.6);s.points.forEach((p,i)=>{const color=p.close>=p.open?'#55dbc0':'#ff9b9b';html+=`<g><title>${esc(new Date(p.time*1000).toLocaleString())}: O ${p.open} H ${p.high} L ${p.low} C ${p.close}</title><line x1="${x(i)}" x2="${x(i)}" y1="${y(p.low)}" y2="${y(p.high)}" stroke="${color}"/><rect x="${x(i)-width/2}" y="${Math.min(y(p.open),y(p.close))}" width="${width}" height="${Math.max(1,Math.abs(y(p.open)-y(p.close)))}" fill="${color}"/></g>`;});}
  else html+=`<polyline points="${s.points.map((p,i)=>`${x(i)},${y(p.value)}`).join(' ')}" fill="none" stroke="${s.color}" stroke-width="2.5" ${s.dash?'stroke-dasharray="7 5"':''}/>`;
 }
 const points=series[0].points;
 const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');svg.setAttribute('viewBox',`0 0 ${w} ${h}`);svg.setAttribute('role','img');svg.setAttribute('aria-label',candles?'OHLC candlestick chart. Full data in table below.':'Line chart. Use arrow keys to inspect values; full data table below.');svg.setAttribute('tabindex','0');svg.innerHTML=html;
 const readout=document.createElement('div');readout.className='chart-readout';readout.setAttribute('aria-live','polite');
 let index=points.length-1;
 const show=i=>{index=Math.max(0,Math.min(points.length-1,i));readout.textContent=new Date(points[index].time*1000).toLocaleString()+' · '+series.map(s=>`${s.name}: ${num(s.points[index]?.value??s.points[index]?.close)}`).join(' · ');};
 svg.addEventListener('pointermove',e=>{const r=svg.getBoundingClientRect();show(Math.round(((e.clientX-r.left)/r.width*w-pad)/(w-2*pad)*(points.length-1)));});
 svg.addEventListener('keydown',e=>{if(['ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();show(index+(e.key==='ArrowLeft'?-1:1));}});
 el.append(svg,readout);show(index);
}
async function select(symbol){
 selected=symbol;currentQuote=null;$('search').value=symbol;$('results').replaceChildren();$('quote').textContent='Loading quote…';
 await Promise.all([loadQuote(),loadChart()]);estimate();
}
async function loadQuote(){
 const symbol=selected;if(!symbol)return;
 try{const {quotes}=await api('/api/quote?symbols='+encodeURIComponent(symbol));if(symbol!==selected)return;const q=quotes[0];if(q.error)throw Error(q.error);currentQuote=q;
 const change=q.prev_close?(q.price/q.prev_close-1)*100:null;
 $('quote').innerHTML=`<strong>${esc(q.symbol)} · ${esc(q.name)}</strong> — ${esc(num(q.price))} ${esc(q.currency)} ${change==null?'':`(${change>=0?'+':''}${change.toFixed(2)}%)`}<br><small>${esc(q.source)} · ${q.market_open?'Open session':'Closed session'} · ${q.stale?'STALE · ':''}quote ${esc(new Date(q.market_time*1000).toLocaleString())}</small>`;
 }catch(e){$('quote').textContent=e.message;}estimate();
}
async function loadChart(){
 if(!selected)return;const version=++chartVersion;$('priceChart').textContent='Loading history…';
 try{const data=await api('/api/chart?symbol='+encodeURIComponent(selected)+'&period='+$('range').value);if(version!==chartVersion)return;pricePoints=data.points;renderPrice();}
 catch(e){if(version===chartVersion){$('priceChart').textContent=e.message;$('priceData').replaceChildren();}}
}
function renderPrice(){plot('priceChart',[{name:selected,color:'#55dbc0',points:pricePoints.map(p=>({...p,value:p.close}))}],$('chartType').value==='candle');$('priceData').innerHTML=table(['Date','Open','High','Low','Close'],pricePoints.map(p=>[esc(new Date(p.time*1000).toLocaleString()),...['open','high','low','close'].map(k=>esc(num(p[k])))]));}
function estimate(){const qty=Number($('qty').value);const price=$('orderType').value==='limit'?Number($('limit').value):currentQuote?.price;if(!qty||!price){$('estimate').textContent='Select an instrument and quantity.';return;}const slip=Number($('slippage').value)/10000, fee=Number($('fee').value);const buying=$('side').value==='buy';const total=qty*price*(1+(buying?slip:-slip))+(buying?fee:-fee);$('estimate').textContent=`Indicative ${buying?'cost':'proceeds'}: ${money(total)} including fee/slippage. Fill price may change.`;}
let timer;
$('search').oninput=()=>{clearTimeout(timer);const version=++searchVersion;const q=$('search').value;timer=setTimeout(async()=>{try{const data=await api('/api/search?q='+encodeURIComponent(q));if(version!==searchVersion)return;$('results').replaceChildren();for(const r of data.results){const b=document.createElement('button');b.type='button';b.textContent=`${r.symbol} · ${r.name} · ${r.type}`;b.onclick=()=>{searchVersion++;select(r.symbol);};$('results').append(b);}}catch(e){$('status').textContent=e.message;}},300);};
$('range').onchange=loadChart;$('chartType').onchange=renderPrice;
$('orderType').onchange=()=>{$('limitWrap').hidden=$('orderType').value!=='limit';$('limit').required=!$('limitWrap').hidden;estimate();};
['qty','limit','side','fee','slippage'].forEach(id=>$(id).addEventListener('input',estimate));
$('tradeForm').onsubmit=async e=>{e.preventDefault();if(!selected){$('tradeMessage').textContent='Select an instrument first.';return;}const req={symbol:selected,action:$('side').value,qty:Number($('qty').value),order_type:$('orderType').value,note:$('note').value};if(req.order_type==='limit')req.limit_price=Number($('limit').value);if(!confirm(`${req.action.toUpperCase()} ${req.qty} ${selected}, ${req.order_type} order${req.limit_price?' at limit $'+req.limit_price:''}? This is simulated.`))return;$('submit').disabled=true;try{const d=await api('/api/trade',req);$('tradeMessage').textContent=d.trade?`Filled @ ${money(d.trade.price)}; fee ${money(d.trade.fee)}.`:'Limit order queued. It will remain pending until eligible or cancelled.';$('qty').value='';$('note').value='';await refresh();}catch(err){$('tradeMessage').textContent=err.message;}finally{$('submit').disabled=false;}};
$('star').onclick=async()=>{if(!selected){$('status').textContent='Select an instrument to watch.';return;}try{await api('/api/watchlist',{symbol:selected});await refresh();}catch(e){$('status').textContent=e.message;}};
$('settingsForm').onsubmit=async e=>{e.preventDefault();try{await api('/api/settings',{fee:Number($('fee').value),slippage_bps:Number($('slippage').value)});$('status').textContent='Execution settings saved.';}catch(err){$('status').textContent=err.message;}};
$('reset').onclick=async()=>{if(!confirm('Delete all local trades, orders, snapshots and notes, and restart with $10,000?'))return;try{await api('/api/reset',{});settingsLoaded=false;await refresh();}catch(e){$('status').textContent=e.message;}};
let settingsLoaded=false;
async function refresh(){
 if(busy)return;busy=true;
 try{
 const [pf,a,perf]=await Promise.all([api('/api/portfolio'),api('/api/activity'),api('/api/performance')]);
 $('total').textContent=money(pf.total_value);$('cash').textContent=money(pf.cash);$('invested').textContent=money(pf.invested_value);$('pnl').innerHTML=pf.total_pnl==null?'Unavailable':pnl(pf.total_pnl);
 $('status').textContent=pf.complete?'Updated '+new Date().toLocaleTimeString()+' · auto-refresh every 10s':'Some valuations are stale or unavailable; totals may be incomplete. No performance snapshot recorded.';
 $('positions').innerHTML=pf.positions.length?table(['Symbol','Quantity','Avg cost','Price','Value','Unrealized P/L',''],pf.positions.map(p=>[`<button data-select="${esc(p.symbol)}">${esc(p.symbol)}</button>`,esc(num(p.qty)),money(p.avg_cost),money(p.price)+(p.stale?' ⚠':''),money(p.value),p.unrealized_pnl==null?'Unavailable':pnl(p.unrealized_pnl),p.tradable?`<button data-sell="${esc(p.symbol)}" data-qty="${p.qty}">Sell</button>`:'<span class="warning">Legacy / research only</span>'])):'No holdings yet. Start by researching an investment.';
 $('positions').querySelectorAll('[data-select]').forEach(b=>b.onclick=()=>select(b.dataset.select));$('positions').querySelectorAll('[data-sell]').forEach(b=>b.onclick=()=>{select(b.dataset.sell);$('side').value='sell';$('qty').value=b.dataset.qty;$('tradeForm').scrollIntoView({block:'center'});});
 if(!settingsLoaded){$('fee').value=a.settings.fee;$('slippage').value=a.settings.slippage_bps;settingsLoaded=true;}
 $('history').innerHTML=a.history.length?[...a.history].reverse().slice(0,100).map(t=>`<article class="entry"><strong>${esc(t.action.toUpperCase())} ${esc(num(t.qty))} ${esc(t.symbol)}</strong> @ ${money(t.price)}<br><small>${esc(new Date(t.time*1000).toLocaleString())} · fee ${money(t.fee||0)} ${t.realized_pnl==null?'':'· realized '+pnl(t.realized_pnl)}</small><p>${esc(t.note||'No journal note recorded.')}</p></article>`).join(''):'Your first trade will start your journal.';
 const pending=a.orders.filter(o=>o.status==='pending');$('orders').innerHTML=pending.length?pending.map(o=>`<div class="entry"><strong>${esc(o.action)} ${esc(num(o.qty))} ${esc(o.symbol)}</strong> @ limit ${money(o.limit_price)}<p class="small">${esc(o.message)}</p><button data-cancel="${esc(o.id)}">Cancel order</button></div>`).join(''):'No pending orders.';
 $('orders').querySelectorAll('[data-cancel]').forEach(b=>b.onclick=async()=>{try{await api('/api/orders/'+b.dataset.cancel+'/cancel',{});await refresh();}catch(e){$('status').textContent=e.message;}});
 $('dividends').innerHTML=a.dividends.length?a.dividends.map(d=>`<div class="entry">${esc(d.symbol)} · ${money(d.amount)}<br><small>${esc(new Date(d.time*1000).toLocaleDateString())} (ex-date)</small></div>`).join(''):'No eligible events recorded yet.';
 const ps=perf.points;plot('performanceChart',[{name:'Portfolio %',color:'#55dbc0',points:ps.map(p=>({time:p.time,value:p.portfolio_pct}))},{name:'SPY %',color:'#f5c675',dash:true,points:ps.map(p=>({time:p.time,value:p.spy_pct}))}]);
 $('performanceData').innerHTML=table(['UTC day','Portfolio value','Portfolio return','SPY return'],ps.map(p=>[esc(p.day),money(p.value),p.portfolio_pct.toFixed(2)+'%',p.spy_pct.toFixed(2)+'%']));
 const pct=x=>x==null?'—':x.toFixed(2)+'%';$('metrics').textContent=`Observed drawdown: ${pct(perf.max_drawdown)} · Best observed day: ${pct(perf.best_day)} · Worst: ${pct(perf.worst_day)} · Trade days: ${perf.journal_days} · Current trade-day streak: ${perf.streak}`;
 $('milestones').innerHTML=perf.milestones.map(m=>`<span>${esc(m)}</span>`).join('');
 const {quotes}=await api('/api/quote?symbols='+a.watchlist.map(encodeURIComponent).join(','));$('watchlist').replaceChildren();
 for(const q of quotes){const row=document.createElement('div');row.className='watch';const b=document.createElement('button');b.className='ticker';b.textContent=q.symbol;b.onclick=()=>select(q.symbol);const label=document.createElement('span');const change=q.prev_close?(q.price/q.prev_close-1)*100:null;label.textContent=q.error?'Unavailable':`${num(q.price)} ${q.currency}${change==null?'':` (${change>=0?'+':''}${change.toFixed(2)}%)`}${q.stale?' stale':''}`;label.className=change==null?'small':change>=0?'positive':'negative';const remove=document.createElement('button');remove.textContent='×';remove.setAttribute('aria-label','Remove '+q.symbol);remove.onclick=async()=>{try{await api('/api/watchlist',{symbol:q.symbol,remove:true});await refresh();}catch(e){$('status').textContent=e.message;}};row.append(b,label,remove);$('watchlist').append(row);}
 }catch(e){$('status').textContent='Update failed: '+e.message;}finally{busy=false;}
}
refresh();select('SPY');setInterval(()=>{refresh();loadQuote();},10000);
