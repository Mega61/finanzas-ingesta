"""La pagina de Plata: los dos bolsillos, lo proximo que se paga, la lista del
16 y lo que falta por clasificar. Un solo archivo, sin dependencias.

La abre la app Plata del celular en un WebView, o Brave directo. El token
llega una vez en `?t=` y queda en localStorage; la URL se limpia enseguida.
"""

PAGINA = """<!doctype html>
<html lang="es"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#0e1116">
<title>Plata</title>
<style>
:root{--bg:#0e1116;--card:rgba(255,255,255,.07);--line:rgba(255,255,255,.12);
--tx:#eef1f5;--mut:#9aa3ae;--ac:#7cc4ff;--ok:#7be0a4;--bad:#ff8f8f}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;background:var(--bg);color:var(--tx);
font:16px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
padding:max(16px,env(safe-area-inset-top)) 16px 32px}
h1{font-size:15px;font-weight:600;color:var(--mut);margin:4px 0 14px;
letter-spacing:.02em;text-transform:uppercase}
.card{background:var(--card);border:1px solid var(--line);border-radius:26px;padding:18px;margin-bottom:12px}
.top{display:flex;justify-content:space-between;align-items:baseline;gap:12px}
.top span{font-size:14px;color:var(--mut)}
.top b{font-size:15px;font-weight:600}
.g{font-size:36px;font-weight:700;letter-spacing:-.02em;line-height:1.15;margin:2px 0 14px;font-variant-numeric:tabular-nums}
.bar{position:relative;height:12px;border-radius:6px;background:rgba(255,255,255,.12)}
.bar i{display:block;height:100%;border-radius:6px;background:var(--ac)}
.bar i.mal{background:var(--bad)}
.bar u{position:absolute;top:-4px;bottom:-4px;width:2px;border-radius:1px;background:var(--tx)}
.pie{font-size:13px;color:var(--mut);margin-top:10px}
.dos{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.dos .card{min-width:0}
.dos .n{font-size:20px;font-weight:650;margin:2px 0 10px;font-variant-numeric:tabular-nums}
.dos .bar{height:8px}
.li{display:flex;justify-content:space-between;gap:12px;padding:10px 0;border-top:1px solid var(--line);margin-top:0}
.pie+.li{margin-top:14px}
.li span:first-child{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.li.no{color:var(--mut)}
h1{margin-top:26px!important}
.dia{color:var(--mut);font-size:13px;margin:18px 4px 8px}
.grupo{background:var(--card);border:1px solid var(--line);border-radius:22px;overflow:hidden}
.mov{transition:opacity .25s,transform .25s}
.mov+.mov{border-top:1px solid var(--line)}
.fila{width:100%;display:flex;align-items:center;gap:12px;text-align:left;background:none;
border:0;border-radius:0;padding:12px 16px;min-height:60px}
.fila .q{flex:1;min-width:0}
.fila .q b{display:block;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.fila .q span{font-size:13px;color:var(--mut)}
.mov .ops{display:none;padding:2px 16px 16px}
.mov.on .ops{display:flex}
.mov.on{background:rgba(255,255,255,.04)}
.mov.ido{opacity:0;transform:translateX(40px)}
.val{font-size:17px;font-weight:650;font-variant-numeric:tabular-nums}
.val.in{color:var(--ok)}
.ops{display:flex;flex-wrap:wrap;gap:8px}
button{font:inherit;font-size:15px;color:var(--tx);background:rgba(255,255,255,.09);
border:1px solid var(--line);border-radius:999px;padding:10px 14px;min-height:44px}
button:active{background:rgba(124,196,255,.25)}
button.sec{color:var(--mut);background:none}
select{font:inherit;color:var(--tx);background:#1a1f27;border:1px solid var(--line);
border-radius:999px;padding:10px 14px;min-height:44px;max-width:100%}
.vacio{text-align:center;color:var(--mut);padding:40px 0}
.err{color:var(--bad);text-align:center;padding:20px 0}
#toast{position:fixed;left:16px;right:16px;bottom:24px;background:#1f2731;
border:1px solid var(--line);border-radius:14px;padding:12px 14px;font-size:14px;
opacity:0;transition:opacity .2s;pointer-events:none}
#toast.on{opacity:1}
</style></head><body>
<div id="res"></div>
<h1 id="th">Por clasificar</h1>
<div id="lista"></div>
<div id="toast"></div>
<script>
const q=new URLSearchParams(location.search);
if(q.get('t')){try{localStorage.setItem('t',q.get('t'))}catch(e){}
history.replaceState(null,'',location.pathname)}
let T='';try{T=localStorage.getItem('t')||''}catch(e){}
T=T||q.get('t')||'';
const $=s=>document.querySelector(s);
const pesos=v=>(v<0?'-':'')+'$'+Math.abs(Math.round(v)).toLocaleString('es-CO');
const api=(r,o={})=>fetch(r,{...o,headers:{'Authorization':'Bearer '+T,
'Content-Type':'application/json'}}).then(async x=>{const j=await x.json();
if(!x.ok)throw new Error(j.error||x.status);return j});
function toast(t){const e=$('#toast');e.textContent=t;e.classList.add('on');
clearTimeout(e._t);e._t=setTimeout(()=>e.classList.remove('on'),2600)}
function esc(s){return String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
const corta=f=>new Date(f+'T12:00').toLocaleDateString('es-CO',{day:'numeric',month:'short'}).replace('.','').replace(' de ',' ');
// La barra se llena con lo gastado; la raya blanca es cuanto va del mes.
const barra=(usado,meta,va)=>{const p=meta>0?Math.min(100,Math.max(0,100*usado/meta)):0;
return `<div class="bar"><i class="${meta>0&&usado>=meta?'mal':''}" style="width:${p}%"></i>${va?`<u style="left:${Math.min(99,va)}%"></u>`:''}</div>`};
const bolsillo=(t,b,va,pie,lista='')=>`<div class="card"><div class="top"><b>${t}</b><span>de ${pesos(b.meta)}</span></div>
<div class="g">${pesos(b.libre)}</div>${barra(b.meta-b.libre,b.meta,va)}<div class="pie">${pie}</div>${lista}</div>`;
async function resumen(){try{const r=await api('resumen.json');
const li=(r.lista||[]).map(c=>`<div class="li ${c.precio>r.grandes.libre?'no':''}"><span>${esc(c.nombre)}</span><span>${pesos(c.precio)}</span></div>`).join('');
const px=r.proximo;
$('#res').innerHTML=bolsillo('Vivir',r.vivir,r.va_del_mes,r.dias===1?'Último día del mes':`Faltan ${r.dias} días`)
+bolsillo('Cosas grandes',r.grandes,0,r.eliges_hoy?'Hoy eliges una':`Eliges el ${corta(r.eliges)}`,li)
+`<div class="dos"><div class="card"><div class="pie" style="margin:0">Mercado</div><div class="n">${pesos(r.mercado_gastado)}</div>
${barra(r.mercado_gastado,r.mercado_meta,r.va_del_mes)}</div>
<div class="card"><div class="pie" style="margin:0">Próximo pago</div>${px?`<div class="n">${pesos(px.monto)}</div>
<div class="pie" style="margin:0">${esc(px.concepto)}, ${corta(px.fecha)}</div>`:'<div class="n">Nada</div>'}</div></div>`}
catch(e){$('#res').innerHTML=`<div class="err">${esc(e.message)}</div>`}}
const cuando=f=>{const d=new Date(f+'T12:00'),h=new Date();h.setHours(12,0,0,0);
const n=Math.round((h-d)/864e5);return n===0?'Hoy':n===1?'Ayer':
d.toLocaleDateString('es-CO',{weekday:'long',day:'numeric',month:'long'}).replace(/^./,c=>c.toUpperCase())};
// Un solo movimiento abierto a la vez; al clasificarlo se abre el siguiente.
const abrir=m=>{document.querySelectorAll('.mov.on').forEach(x=>x!==m&&x.classList.remove('on'));m&&m.classList.add('on')};
let CATS=[];
async function lista(){try{const r=await api('pendientes.json');CATS=r.categorias;
const L=r.pendientes;$('#th').textContent=L.length?`Por clasificar · ${L.length}`:'Por clasificar';
if(!L.length){$('#lista').innerHTML='<div class="vacio">Todo clasificado ✨</div>';return}
const mov=p=>`<div class="mov" id="m${p.id}"><button class="fila">
<span class="q"><b>${esc(p.contraparte||p.descripcion||p.tipo)}</b><span>${esc((p.hora||'').slice(0,5))}</span></span>
<span class="val ${p.valor>0?'in':''}">${pesos(p.valor)}</span></button>
<div class="ops">${p.opciones.map(o=>`<button data-id="${p.id}" data-c="${esc(o)}">${esc(o)}</button>`).join('')}
<select data-id="${p.id}"><option value="">Otra…</option>${CATS.filter(c=>!p.opciones.includes(c))
.map(c=>`<option>${esc(c)}</option>`).join('')}</select>
<button class="sec" data-id="${p.id}" data-x="1">No era un movimiento</button></div></div>`;
const G=new Map();L.forEach(p=>G.set(p.fecha,[...(G.get(p.fecha)||[]),p]));
$('#lista').innerHTML=[...G].map(([f,x])=>`<section><div class="dia">${cuando(f)}</div><div class="grupo">${x.map(mov).join('')}</div></section>`).join('');
abrir($('.mov'))}
catch(e){$('#lista').innerHTML=`<div class="err">${esc(e.message)}</div>`}}
async function mandar(id,cuerpo){const m=$('#m'+id);m.style.pointerEvents='none';
try{const r=await api('pendientes/'+id,{method:'POST',body:JSON.stringify(cuerpo)});
toast('✓ '+(cuerpo.categoria||'descartado'));m.classList.add('ido');
setTimeout(()=>{const T=[...document.querySelectorAll('.mov')],s=T[T.indexOf(m)+1]||T[0],g=m.closest('section');
m.remove();if(!g.querySelector('.mov'))g.remove();const n=document.querySelectorAll('.mov').length;
if(!n)return lista();$('#th').textContent=`Por clasificar · ${n}`;abrir(s&&s.isConnected?s:$('.mov'))},260)}
catch(e){m.style.pointerEvents='';toast('✗ '+e.message)}}
document.addEventListener('click',e=>{const f=e.target.closest('.fila');
if(f){const m=f.parentNode;m.classList.contains('on')?m.classList.remove('on'):abrir(m);return}
const b=e.target.closest('button[data-id]');if(!b)return;
b.dataset.x?mandar(b.dataset.id,{descartar:true}):mandar(b.dataset.id,{categoria:b.dataset.c})});
document.addEventListener('change',e=>{const s=e.target;if(s.tagName==='SELECT'&&s.value)
mandar(s.dataset.id,{categoria:s.value})});
if(!T){$('#lista').innerHTML='<div class="err">Falta el token: abre la pagina con ?t=…</div>'}
else{resumen();lista()}
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&T){resumen();lista()}});
</script></body></html>
"""
