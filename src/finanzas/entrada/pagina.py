"""La pagina de clasificar que sirve la API. Un solo archivo, sin dependencias.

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
.res{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:22px}
.k{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:12px 14px}
.k b{display:block;font-size:22px;font-weight:650;font-variant-numeric:tabular-nums}
.k span{font-size:12px;color:var(--mut)}
.mov{background:var(--card);border:1px solid var(--line);border-radius:22px;
padding:16px;margin-bottom:14px;transition:opacity .25s,transform .25s}
.mov.ido{opacity:0;transform:translateX(40px)}
.top{display:flex;justify-content:space-between;align-items:baseline;gap:10px}
.val{font-size:24px;font-weight:700;font-variant-numeric:tabular-nums}
.val.in{color:var(--ok)}
.fe{font-size:12px;color:var(--mut);white-space:nowrap}
.cp{margin:4px 0 12px;color:var(--mut);font-size:14px;word-break:break-word}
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
<h1>El mes</h1>
<div class="res" id="res"></div>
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
async function resumen(){try{const r=await api('resumen.json');
$('#res').innerHTML=[['Saldo',pesos(r.saldo)],['Libre Vivir',pesos(r.libre_vivir)],
['Por día ('+r.dias+' d)',pesos(r.por_dia)],['Antojos',pesos(r.libre_antojos)]]
.map(([k,v])=>`<div class="k"><b>${v}</b><span>${k}</span></div>`).join('')}
catch(e){$('#res').innerHTML=`<div class="err" style="grid-column:1/-1">${esc(e.message)}</div>`}}
let CATS=[];
async function lista(){try{const r=await api('pendientes.json');CATS=r.categorias;
const L=r.pendientes;$('#th').textContent=L.length?`Por clasificar · ${L.length}`:'Por clasificar';
if(!L.length){$('#lista').innerHTML='<div class="vacio">Todo clasificado ✨</div>';return}
$('#lista').innerHTML=L.map(p=>`<div class="mov" id="m${p.id}">
<div class="top"><div class="val ${p.valor>0?'in':''}">${pesos(p.valor)}</div>
<div class="fe">${esc(p.fecha)} ${esc((p.hora||'').slice(0,5))}</div></div>
<div class="cp">${esc(p.contraparte||p.descripcion||p.tipo)}</div>
<div class="ops">${p.opciones.map(o=>`<button data-id="${p.id}" data-c="${esc(o)}">${esc(o)}</button>`).join('')}
<select data-id="${p.id}"><option value="">Otra…</option>${CATS.filter(c=>!p.opciones.includes(c))
.map(c=>`<option>${esc(c)}</option>`).join('')}</select>
<button class="sec" data-id="${p.id}" data-x="1">No era un movimiento</button></div></div>`).join('')}
catch(e){$('#lista').innerHTML=`<div class="err">${esc(e.message)}</div>`}}
async function mandar(id,cuerpo){const m=$('#m'+id);m.style.pointerEvents='none';
try{const r=await api('pendientes/'+id,{method:'POST',body:JSON.stringify(cuerpo)});
toast('✓ '+(cuerpo.categoria||'descartado'));m.classList.add('ido');
setTimeout(()=>{m.remove();if(!document.querySelector('.mov'))lista()},260)}
catch(e){m.style.pointerEvents='';toast('✗ '+e.message)}}
document.addEventListener('click',e=>{const b=e.target.closest('button[data-id]');if(!b)return;
b.dataset.x?mandar(b.dataset.id,{descartar:true}):mandar(b.dataset.id,{categoria:b.dataset.c})});
document.addEventListener('change',e=>{const s=e.target;if(s.tagName==='SELECT'&&s.value)
mandar(s.dataset.id,{categoria:s.value})});
if(!T){$('#lista').innerHTML='<div class="err">Falta el token: abre la pagina con ?t=…</div>'}
else{resumen();lista()}
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&T){resumen();lista()}});
</script></body></html>
"""
