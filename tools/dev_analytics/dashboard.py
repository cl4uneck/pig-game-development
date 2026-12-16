from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from pathlib import Path

from .security import escape_html, safe_json_for_html
from . import PACKAGE_VERSION

"""Автономный русскоязычный HTML-дашборд (без сети, без внешних ресурсов).

Контракт снимка (все ключи необязательны):
  meta:      {generated_at, methodology_version, tz}
  coverage:  {report_complete, pending_events, gaps[], telemetry{источник: %}, metric_starts{metric_id: iso}}
  kpis:      [{id, label, value, unit, n, start, section, records[]}]
  metrics:   [{metric_id, metric_version, title_ru, category, collection_status, activated_at}]
  records:   [{kind, id, ts, created_at, started_at, review_at, closed_at, finished_at, repo, milestone,
               contributor, role, model, provider, task_type, complexity, status, module, tokens, cost,
               duration_h, wait_h, stage, cause, recovery_h, signature, name, debt, ci_status, url, sha,
               link_class, activated_at, ...}]
Виды записей (kind): task, agent_run, pr, review, ci_run, incident, quality_snapshot, tool_usage,
  stage_wait, friction, risk, forecast, milestone, contributor.
"""

DEFAULT_TITLE = "180 DAYS — Аналитика разработки"

SECTIONS = (
    ("overview", "Общая сводка проекта"),
    ("progress", "Прогресс разработки"),
    ("milestones", "Майлстоуны"),
    ("tasks", "Задачи и очереди"),
    ("team", "Команда"),
    ("agents", "Агенты и модели"),
    ("tokens", "Токены и стоимость"),
    ("git", "Git и Pull Requests"),
    ("review", "Ревью"),
    ("ci", "CI и тестирование"),
    ("quality", "Качество кода"),
    ("debt", "Технический долг"),
    ("errors", "Ошибки и инциденты"),
    ("tools", "Инструменты и навыки"),
    ("process", "Проблемы процессов"),
    ("risks", "Риски и прогнозы"),
    ("dataquality", "Качество и полнота данных"),
)

_CSS = """
:root{--bg:#f5f6f8;--panel:#fff;--fg:#1d2330;--mut:#6b7385;--bd:#dde1e8;--ac:#2f6fed;--ok:#1f9d55;--warn:#d98a00;--bad:#d64545;--sb:#eef0f4}
[data-theme=dark]{--bg:#12151c;--panel:#1b2029;--fg:#e6e9ef;--mut:#9aa3b5;--bd:#2c3341;--ac:#6ea0ff;--ok:#4cc27f;--warn:#f0b33c;--bad:#ff7070;--sb:#161a22}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 system-ui,Segoe UI,Roboto,Arial,sans-serif;background:var(--bg);color:var(--fg)}
header{position:sticky;top:0;z-index:20;background:var(--panel);border-bottom:1px solid var(--bd);padding:8px 14px}
header h1{margin:0 0 6px;font-size:18px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.tag{font-size:11px;font-weight:400;background:var(--sb);border:1px solid var(--bd);border-radius:10px;padding:1px 8px;color:var(--mut)}
#banner{background:var(--warn);color:#000;padding:8px 14px;font-weight:600}
#filters{display:flex;flex-wrap:wrap;gap:6px;align-items:end}
#filters label{display:flex;flex-direction:column;font-size:11px;color:var(--mut)}
#filters select,#filters input{background:var(--bg);color:var(--fg);border:1px solid var(--bd);border-radius:4px;padding:3px 4px;max-width:150px}
button{background:var(--ac);color:#fff;border:0;border-radius:4px;padding:5px 10px;cursor:pointer}button.sec{background:var(--sb);color:var(--fg);border:1px solid var(--bd)}
.layout{display:flex}nav{width:240px;flex:none;background:var(--sb);border-right:1px solid var(--bd);position:sticky;top:96px;height:calc(100vh - 96px);overflow:auto;padding:8px 0}
nav a{display:block;padding:6px 14px;color:var(--fg);text-decoration:none;font-size:13px}nav a:hover,nav a.on{background:var(--panel);color:var(--ac)}
main{flex:1;padding:14px;min-width:0}section{background:var(--panel);border:1px solid var(--bd);border-radius:8px;padding:12px 14px;margin-bottom:16px;scroll-margin-top:110px}
section h2{margin:0 0 8px;font-size:16px}.meta{color:var(--mut);font-size:12px;margin-bottom:8px}
.kpis{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:10px}.kpi{background:var(--bg);border:1px solid var(--bd);border-radius:6px;padding:8px 12px;min-width:150px;cursor:pointer}
.kpi:hover{border-color:var(--ac)}.kpi b{display:block;font-size:20px}.kpi small{color:var(--mut)}
.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(380px,1fr));gap:10px}.chart{border:1px solid var(--bd);border-radius:6px;padding:8px;background:var(--bg);min-width:0}
.chart h3{margin:0 0 4px;font-size:13px}.badges span{font-size:11px;margin-right:6px;color:var(--mut);background:var(--sb);border-radius:8px;padding:1px 6px}
.legend{font-size:11px;margin:4px 0}.legend i{display:inline-block;width:10px;height:10px;margin:0 3px 0 8px;border-radius:2px}
.nodata{color:var(--mut);padding:24px 8px;text-align:center;font-style:italic}svg{max-width:100%;height:auto}svg text{fill:var(--mut);font-size:10px}
table{border-collapse:collapse;width:100%;font-size:12px;margin-top:8px}th,td{border-bottom:1px solid var(--bd);padding:3px 6px;text-align:left;vertical-align:top;word-break:break-word}
tbody tr{cursor:pointer}tbody tr:hover{background:var(--sb)}.tbl{max-height:280px;overflow:auto}
#tip{position:fixed;display:none;background:#000d;color:#fff;padding:4px 8px;border-radius:4px;font-size:12px;pointer-events:none;z-index:50;max-width:320px}
#drawer{position:fixed;top:0;right:0;width:min(560px,100%);height:100%;background:var(--panel);border-left:1px solid var(--bd);box-shadow:-4px 0 16px #0005;transform:translateX(105%);transition:transform .2s;z-index:40;overflow:auto;padding:14px}
#drawer.open{transform:none}#drawer pre{white-space:pre-wrap;word-break:break-word;background:var(--bg);padding:6px;border-radius:4px;font-size:11px}
.rec{border:1px solid var(--bd);border-radius:6px;padding:6px 8px;margin:6px 0}.lc-confirmed{color:var(--ok)}.lc-inferred{color:var(--warn)}.lc-missing{color:var(--bad)}
@media(max-width:800px){nav{display:none}}
"""

_JS = r"""
(function(){
'use strict';
var SNAP=JSON.parse(document.getElementById('snapshot').textContent||'{}');
var RECS=Array.isArray(SNAP.records)?SNAP.records:[];
var COV=SNAP.coverage||{};var STARTS=COV.metric_starts||{};
var NS='http://www.w3.org/2000/svg';
var PAL=['#2f6fed','#1f9d55','#d98a00','#d64545','#8a4fd6','#0fa5b5','#c2579a','#7a8b2d'];
var SECTIONS=JSON.parse(document.getElementById('sections').textContent);
function el(tag,attrs,text){var e=document.createElement(tag);if(attrs)for(var k in attrs)e.setAttribute(k,attrs[k]);if(text!=null)e.textContent=String(text);return e}
function sv(tag,attrs,text){var e=document.createElementNS(NS,tag);if(attrs)for(var k in attrs)e.setAttribute(k,attrs[k]);if(text!=null)e.textContent=String(text);return e}
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]})}
function day(t){return t?String(t).slice(0,10):''}
function pts(r){return r.ts||r.created_at||r.started_at||r.occurred_at||r.closed_at||''}
function num(v){var x=Number(v);return isFinite(x)?x:0}
function fmt(v){if(typeof v!=='number')return String(v);return Math.abs(v)>=1000?v.toLocaleString('ru-RU',{maximumFractionDigits:0}):String(Math.round(v*100)/100)}
var tip=document.getElementById('tip');
function tipOn(node,text){node.addEventListener('mousemove',function(ev){tip.textContent=text;tip.style.display='block';tip.style.left=(ev.clientX+12)+'px';tip.style.top=(ev.clientY+12)+'px'});node.addEventListener('mouseleave',function(){tip.style.display='none'})}
/* ---- filters ---- */
var FIELDS=[['repo','Репозиторий'],['milestone','Майлстоун'],['contributor','Участник'],['role','Агент/Роль'],['model','Модель'],['provider','Провайдер'],['task_type','Тип задачи'],['complexity','Сложность'],['status','Статус'],['module','Модуль проекта']];
var F={from:'',to:''};FIELDS.forEach(function(f){F[f[0]]=''});
function buildFilters(){var box=document.getElementById('filters');
 [['from','Период: от'],['to','Период: до']].forEach(function(p){var l=el('label',null,p[1]);var i=el('input',{type:'date'});i.addEventListener('change',function(){F[p[0]]=i.value;render()});i.dataset.f=p[0];l.appendChild(i);box.appendChild(l)});
 FIELDS.forEach(function(f){var vals=Object.create(null);RECS.forEach(function(r){values(r,f[0]).forEach(function(v){vals[v]=1})});
  var l=el('label',null,f[1]);var s=el('select');s.dataset.f=f[0];s.appendChild(el('option',{value:''},'Все'));
  Object.keys(vals).sort().forEach(function(v){s.appendChild(el('option',{value:v},v))});
  s.addEventListener('change',function(){F[f[0]]=s.value;render()});l.appendChild(s);box.appendChild(l)});
 var b=el('button',{type:'button'},'Сбросить фильтры');b.addEventListener('click',function(){for(var k in F)F[k]='';box.querySelectorAll('[data-f]').forEach(function(n){n.value=''});render()});box.appendChild(b)}
function values(r,k){return (k==='module'&&r.modules?r.modules:[].concat(r[k])).filter(function(v){return v!=null&&v!==''}).map(String)}
function filtered(){return RECS.filter(function(r){var d=day(pts(r));
 if((F.from||F.to)&&!d)return false;if(F.from&&d<F.from)return false;if(F.to&&d>F.to)return false;
 for(var i=0;i<FIELDS.length;i++){var k=FIELDS[i][0];if(F[k]&&values(r,k).indexOf(F[k])<0)return false}
 return true})}
/* ---- drawer ---- */

function drill(title,recs,extra){var d=document.getElementById('drawer');d.textContent='';
 var c=el('button',{type:'button','class':'sec'},'✕ Закрыть');c.addEventListener('click',function(){d.classList.remove('open')});d.appendChild(c);
 d.appendChild(el('h3',null,title));if(extra)d.appendChild(el('div',{'class':'meta'},extra));
 d.appendChild(el('div',{'class':'meta'},'Записей: '+recs.length+(recs.length>100?' (показаны первые 100)':'')));
 recs.slice(0,100).forEach(function(r){var b=el('div',{'class':'rec'});
  b.appendChild(el('b',null,(r.kind||'запись')+' '+(r.id||r.task_id||r.pr_id||'')));
  var lc=r.link_class||'missing';b.appendChild(el('div',{'class':'lc-'+esc(lc)},'Класс связи: '+lc+(r.activated_at?' · Начало сбора: '+r.activated_at:'')));
  ['task_id','sha','commit_sha','pr_id','run_url','ci_run_url','url'].forEach(function(k){if(r[k]){var row=el('div');row.appendChild(document.createTextNode(k+': '));
    row.appendChild(document.createTextNode(String(r[k])));b.appendChild(row)}});
  b.appendChild(el('pre',null,JSON.stringify(r,null,1)));d.appendChild(b)});
 d.classList.add('open')}
/* ---- chart frame ---- */
var MIN_N=1;
function frame(host,def,n,draw,legend){var c=el('div',{'class':'chart',id:'chart-'+def.id});c.appendChild(el('h3',null,def.n+'. '+def.t));
 var bd=el('div',{'class':'badges'});bd.appendChild(el('span',null,'n='+n));bd.appendChild(el('span',null,'Единицы: '+def.u));
 bd.appendChild(el('span',null,'Начало измерений: '+(STARTS[def.m]||COV.measurement_start||'—')));c.appendChild(bd);
 var min=def.min||MIN_N;
 if(!STARTS[def.m]&&n&&SNAP.panels)c.appendChild(el('div',{'class':'meta'},'Описательная статистика доступных записей. Метрика ещё не активирована.'));
 if(n<min){c.appendChild(el('div',{'class':'nodata'},'Недостаточно данных для построения графика (n='+n+')'))}
 else{if(legend&&legend.length){var lg=el('div',{'class':'legend'});legend.forEach(function(s,i){var ic=el('i');ic.style.background=s.color||PAL[i%PAL.length];lg.appendChild(ic);lg.appendChild(document.createTextNode(s.name))});c.appendChild(lg)}
  try{c.appendChild(draw())}catch(e){c.appendChild(el('div',{'class':'nodata'},'Ошибка построения графика'))}}
 host.appendChild(c)}
var W=600,H=240,M={l:44,r:10,t:10,b:36};
function axes(svg,xs,ymax,yu){var iw=W-M.l-M.r,ih=H-M.t-M.b;
 for(var i=0;i<=4;i++){var y=M.t+ih-ih*i/4;svg.appendChild(sv('line',{x1:M.l,x2:W-M.r,y1:y,y2:y,stroke:'#8884','stroke-width':.5}));svg.appendChild(sv('text',{x:M.l-4,y:y+3,'text-anchor':'end'},fmt(ymax*i/4)))}
 var step=Math.max(1,Math.ceil(xs.length/8));xs.forEach(function(x,i){if(i%step===0)svg.appendChild(sv('text',{x:M.l+iw*(xs.length>1?i/(xs.length-1):.5),y:H-M.b+14,'text-anchor':'middle'},String(x).slice(-5)))});
 svg.appendChild(sv('text',{x:4,y:10},yu))}
function lineChart(series,xs,yu){var svg=sv('svg',{viewBox:'0 0 '+W+' '+H});var ymax=1;series.forEach(function(s){s.v.forEach(function(p){if(p.y>ymax)ymax=p.y})});
 axes(svg,xs,ymax,yu);var iw=W-M.l-M.r,ih=H-M.t-M.b;
 series.forEach(function(s,si){var col=s.color||PAL[si%PAL.length];var d='';
  s.v.forEach(function(p,i){var x=M.l+iw*(xs.length>1?i/(xs.length-1):.5),y=M.t+ih-ih*p.y/ymax;d+=(i?'L':'M')+x.toFixed(1)+' '+y.toFixed(1)});
  svg.appendChild(sv('path',{d:d,fill:'none',stroke:col,'stroke-width':1.8}));
  s.v.forEach(function(p,i){var x=M.l+iw*(xs.length>1?i/(xs.length-1):.5),y=M.t+ih-ih*p.y/ymax;var c=sv('circle',{cx:x,cy:y,r:3.5,fill:col,style:'cursor:pointer'});
   tipOn(c,s.name+' · '+xs[i]+': '+fmt(p.y)+' '+yu);c.addEventListener('click',function(){drill(s.name+' — '+xs[i],p.r||[])});svg.appendChild(c)})});
 return svg}
function barChart(cats,yu,stackNames){var svg=sv('svg',{viewBox:'0 0 '+W+' '+H});var ymax=1;cats.forEach(function(c){var t=0;c.segs.forEach(function(s){t+=s.v});if(t>ymax)ymax=t});
 axes(svg,cats.map(function(c){return c.label}),ymax,yu);var iw=W-M.l-M.r,ih=H-M.t-M.b,bw=Math.max(3,Math.min(40,iw/cats.length*.7));
 cats.forEach(function(c,i){var cx=M.l+iw*(i+.5)/cats.length,acc=0;c.segs.forEach(function(s,si){var h=ih*s.v/ymax,y=M.t+ih-ih*acc/ymax-h;acc+=s.v;
  var r=sv('rect',{x:cx-bw/2,y:y,width:bw,height:Math.max(0,h),fill:s.color||PAL[si%PAL.length],style:'cursor:pointer'});tipOn(r,c.label+(s.name?' · '+s.name:'')+': '+fmt(s.v)+' '+yu);
  r.addEventListener('click',function(){drill(c.label+(s.name?' · '+s.name:''),s.r||[])});svg.appendChild(r)})});return svg}
function heatChart(rows,cols,cell){var cw=Math.max(18,Math.min(60,(W-120)/Math.max(1,cols.length))),ch=22;var svg=sv('svg',{viewBox:'0 0 '+(120+cw*cols.length)+' '+(30+ch*rows.length)});var mx=1;
 rows.forEach(function(r){cols.forEach(function(c){var x=cell(r,c);if(x&&x.v>mx)mx=x.v})});
 cols.forEach(function(c,j){svg.appendChild(sv('text',{x:120+cw*j+cw/2,y:12,'text-anchor':'middle'},String(c).slice(-8)))});
 rows.forEach(function(r,i){svg.appendChild(sv('text',{x:116,y:30+ch*i+14,'text-anchor':'end'},String(r).slice(0,18)));
  cols.forEach(function(c,j){var x=cell(r,c)||{v:0,r:[]};var a=x.v/mx;var rc=sv('rect',{x:120+cw*j,y:30+ch*i,width:cw-1,height:ch-1,fill:x.v?'rgb(214,69,69)':'#8883','fill-opacity':x.v?(.2+.8*a):1,style:'cursor:pointer'});
   tipOn(rc,r+' × '+c+': '+fmt(x.v));rc.addEventListener('click',function(){drill(r+' × '+c,x.r||[])});svg.appendChild(rc);
   if(x.v)svg.appendChild(sv('text',{x:120+cw*j+cw/2,y:30+ch*i+14,'text-anchor':'middle',style:'fill:#fff'},fmt(x.v)))})});return svg}
function ganttChart(items){var t0=Infinity,t1=-Infinity;items.forEach(function(i){t0=Math.min(t0,i.a);t1=Math.max(t1,i.b)});if(t1<=t0)t1=t0+1;
 var rh=14,svg=sv('svg',{viewBox:'0 0 '+W+' '+(24+rh*items.length)});var iw=W-110;
 items.forEach(function(it,k){var x=100+iw*(it.a-t0)/(t1-t0),w=Math.max(2,iw*(it.b-it.a)/(t1-t0));svg.appendChild(sv('text',{x:96,y:24+rh*k+10,'text-anchor':'end'},it.label.slice(0,16)));
  var r=sv('rect',{x:x,y:20+rh*k,width:w,height:rh-3,fill:PAL[it.ci%PAL.length],style:'cursor:pointer'});tipOn(r,it.label+': '+it.tip);r.addEventListener('click',function(){drill(it.label,[it.r])});svg.appendChild(r)});
 svg.appendChild(sv('text',{x:100,y:10},new Date(t0).toISOString().slice(0,16).replace('T',' ')));svg.appendChild(sv('text',{x:W-10,y:10,'text-anchor':'end'},new Date(t1).toISOString().slice(0,16).replace('T',' ')));return svg}
/* ---- aggregation helpers ---- */
function of(R,k){return R.filter(function(r){return r.kind===k})}
function days(list){var s=Object.create(null);list.forEach(function(x){if(x)s[x]=1});return Object.keys(s).sort()}
function groupBy(list,fn){var m=Object.create(null);list.forEach(function(r){var k=fn(r);if(k==null||k==='')return;(m[k]=m[k]||[]).push(r)});return m}
function cumSeries(R,field,ds){var by=groupBy(R,function(r){return day(r[field])});var c=0,recs=[];return ds.map(function(d){var l=by[d]||[];c+=l.length;recs=recs.concat(l);return{y:c,r:l}})}
/* ---- 17 charts ---- */
var CH={
c1:{n:1,t:'Динамика создания и закрытия задач',u:'задач/день',m:'task_flow',f:function(h,R,d){var T=of(R,'task').filter(function(r){return r.created_at||r.closed_at});var ds=days(T.map(function(r){return day(r.created_at)}).concat(T.map(function(r){return day(r.closed_at)})));
 var a=groupBy(T,function(r){return day(r.created_at)}),b=groupBy(T,function(r){return day(r.closed_at)});
 var S=[{name:'Создано',v:ds.map(function(x){return{y:(a[x]||[]).length,r:a[x]||[]}})},{name:'Закрыто',v:ds.map(function(x){return{y:(b[x]||[]).length,r:b[x]||[]}})}];
 frame(h,d,ds.length?T.length:0,function(){return lineChart(S,ds,'задач')},S)}},
c2:{n:2,t:'Burndown и Burnup',u:'задач',m:'task_flow',f:function(h,R,d){var T=of(R,'task').filter(function(r){return r.created_at||r.closed_at});var ds=days(T.map(function(r){return day(r.created_at)}).concat(T.map(function(r){return day(r.closed_at)})));
 var sc=cumSeries(T,'created_at',ds),dn=cumSeries(T,'closed_at',ds);var S=[{name:'Объём (burnup)',v:sc},{name:'Выполнено (burnup)',v:dn},{name:'Остаток (burndown)',v:sc.map(function(p,i){return{y:Math.max(0,p.y-dn[i].y),r:p.r}})}];
 frame(h,d,ds.length?T.length:0,function(){return lineChart(S,ds,'задач')},S)}},
c3:{n:3,t:'Накопительная диаграмма потока задач (CFD)',u:'задач',m:'task_flow',f:function(h,R,d){var T=of(R,'task').filter(function(r){return r.created_at||r.closed_at||r.started_at||r.review_at});var fs=[['created_at','Создано'],['started_at','В работе'],['review_at','На ревью'],['closed_at','Закрыто']];
 var ds=days([].concat.apply([],fs.map(function(f){return T.map(function(r){return day(r[f[0]])})})));var S=fs.map(function(f){return{name:f[1],v:cumSeries(T,f[0],ds)}});
 frame(h,d,ds.length?T.length:0,function(){return lineChart(S,ds,'задач')},S)}},
c4:{n:4,t:'Распределение продолжительности задач',u:'задач по диапазону, ч',m:'task_duration',f:function(h,R,d){var T=of(R,'task').filter(function(r){return r.duration_h!=null});
 frame(h,d,T.length,function(){var mx=0;T.forEach(function(r){mx=Math.max(mx,num(r.duration_h))});var nb=8,bs=mx/nb||1,bins=[];for(var i=0;i<nb;i++)bins.push({label:fmt(i*bs)+'–'+fmt((i+1)*bs),segs:[{v:0,r:[]}]});
  T.forEach(function(r){var i=Math.min(nb-1,Math.floor(num(r.duration_h)/bs));bins[i].segs[0].v++;bins[i].segs[0].r.push(r)});return barChart(bins,'задач')})}},
c5:{n:5,t:'Временная шкала работы агентов',u:'время',m:'agent_runs',f:function(h,R,d){var A=of(R,'agent_run').filter(function(r){return Date.parse(r.started_at)&&Date.parse(r.finished_at||r.started_at)}).slice(0,40);var roles=Object.create(null),rn=0;
 frame(h,d,A.length,function(){return ganttChart(A.map(function(r){var k=(r.role||'?')+' / '+(r.model||'?');if(!(r.role in roles))roles[r.role]=rn++;return{label:k,a:Date.parse(r.started_at),b:Date.parse(r.finished_at||r.started_at),ci:roles[r.role],tip:(r.status||'')+' '+r.started_at,r:r}}))})}},
c6:{n:6,t:'Параллельная загрузка',u:'одновременных запусков',m:'agent_runs',f:function(h,R,d){var A=of(R,'agent_run').filter(function(r){return Date.parse(r.started_at)&&Date.parse(r.finished_at||r.started_at)});
 frame(h,d,A.length,function(){var ev=[];A.forEach(function(r){ev.push([Date.parse(r.started_at),1,r]);ev.push([Date.parse(r.finished_at||r.started_at),-1,r])});ev.sort(function(a,b){return a[0]-b[0]||a[1]-b[1]});
  var cur=0,by={};ev.forEach(function(e){cur+=e[1];var k=new Date(e[0]).toISOString().slice(0,13).replace('T',' ')+'ч';var o=by[k]||(by[k]={y:0,r:[]});if(cur>o.y)o.y=cur;if(e[1]>0)o.r.push(e[2])});
  var ks=Object.keys(by).sort();return lineChart([{name:'Пик параллельности',v:ks.map(function(k){return by[k]})}],ks,'запусков')})}},
c7:{n:7,t:'Расход токенов по дням',u:'токенов',m:'token_usage',f:function(h,R,d){var A=of(R,'agent_run').filter(function(r){return r.tokens!=null});var by=groupBy(A,function(r){return day(r.started_at||r.ts)});var ds=Object.keys(by).sort();
 frame(h,d,A.length,function(){return barChart(ds.map(function(k){var s=0;by[k].forEach(function(r){s+=num(r.tokens)});return{label:k.slice(5),segs:[{v:s,r:by[k]}]}}),'токенов')})}},
c8:{n:8,t:'Стоимость по моделям и типам задач',u:'USD',m:'cost',f:function(h,R,d){var A=of(R,'agent_run').filter(function(r){return r.cost!=null});var tt=days(A.map(function(r){return r.task_type||'—'}));var by=groupBy(A,function(r){return r.model||'—'});
 var S=tt.map(function(t,i){return{name:t,color:PAL[i%PAL.length]}});
 frame(h,d,A.length,function(){return barChart(Object.keys(by).sort().map(function(m){return{label:m.slice(0,14),segs:tt.map(function(t,i){var l=by[m].filter(function(r){return (r.task_type||'—')===t});var s=0;l.forEach(function(r){s+=num(r.cost)});return{name:t,v:s,r:l,color:PAL[i%PAL.length]}})}}),'USD')},S)}},
c9:{n:9,t:'Эффективность моделей по ролям',u:'% успешных запусков',m:'agent_runs',f:function(h,R,d){var A=of(R,'agent_run').filter(function(r){return r.role&&r.model&&r.status});var roles=days(A.map(function(r){return r.role})),models=days(A.map(function(r){return r.model}));
 frame(h,d,A.length,function(){return heatChart(models,roles,function(m,ro){var l=A.filter(function(r){return r.model===m&&r.role===ro});if(!l.length)return null;var ok=l.filter(function(r){return r.status==='success'||['completed','ok','succeeded','accepted','done','passed'].includes(r.status)}).length;return{v:Math.round(100*ok/l.length),r:l}})})}},
c10:{n:10,t:'Тепловая карта ошибок по модулям',u:'ошибок',m:'incidents',f:function(h,R,d){var E=R.filter(function(r){return r.module&&(r.kind==='incident'||(r.kind==='ci_run'&&r.status==='failure'))});var mods=days(E.map(function(r){return r.module})),ws=days(E.map(function(r){return day(pts(r)).slice(0,7)}));
 frame(h,d,E.length,function(){return heatChart(mods,ws,function(m,w){var l=E.filter(function(r){return r.module===m&&day(pts(r)).slice(0,7)===w});return{v:l.length,r:l}})})}},
c11:{n:11,t:'Динамика успешности CI',u:'% успешных',m:'ci',f:function(h,R,d){var C=of(R,'ci_run');var by=groupBy(C,function(r){return day(pts(r))});var ds=Object.keys(by).sort();
 frame(h,d,C.length,function(){return lineChart([{name:'Успешность CI',v:ds.map(function(k){var ok=by[k].filter(function(r){return r.status==='success'||r.status==='passed'}).length;return{y:Math.round(100*ok/by[k].length),r:by[k]}})}],ds,'%')})}},
c12:{n:12,t:'Распределение причин сбоев',u:'сбоев',m:'ci',f:function(h,R,d){var E=R.filter(function(r){return (r.kind==='ci_run'||r.kind==='incident')&&r.status!=='success'&&r.status!=='passed'&&r.cause});var by=groupBy(E,function(r){return r.cause});
 frame(h,d,E.length,function(){return barChart(Object.keys(by).sort().map(function(k){return{label:k.slice(0,12),segs:[{v:by[k].length,r:by[k]}]}}),'сбоев')})}},
c13:{n:13,t:'Продолжительность восстановления main',u:'часов',m:'incidents',f:function(h,R,d){var I=of(R,'incident').filter(function(r){return r.recovery_h!=null});
 if(!I.length&&!Object.values(F).some(Boolean))I=(((SNAP.panels||{}).errors||{})['ci_incidents.incidents']||[]).filter(function(r){return r.recovery_time_sec!=null}).map(function(r){return Object.assign({},r,{recovery_h:r.recovery_time_sec/3600})});
 frame(h,d,I.length,function(){return barChart(I.slice(0,30).map(function(r){return{label:String(r.id||r.signature||'').slice(0,10),segs:[{v:num(r.recovery_h),r:[r]}]}}),'ч')})}},
c14:{n:14,t:'Время ожидания на каждом этапе',u:'часов (среднее)',m:'stage_wait',f:function(h,R,d){var W2=of(R,'stage_wait').concat(of(R,'task').flatMap(function(r){return Object.keys(r.waits||{}).map(function(k){return Object.assign({},r,{stage:k,wait_h:r.waits[k]})})})).filter(function(r){return r.wait_h!=null});var by=groupBy(W2,function(r){return r.stage});
 frame(h,d,W2.length,function(){return barChart(Object.keys(by).sort().map(function(k){var s=0;by[k].forEach(function(r){s+=num(r.wait_h)});return{label:k.slice(0,12),segs:[{v:s/by[k].length,r:by[k]}]}}),'ч')})}},
c15:{n:15,t:'Динамика технического долга',u:'ед. долга',m:'tech_debt',f:function(h,R,d){var Q=of(R,'quality_snapshot').filter(function(r){return r.debt!=null});var by=groupBy(Q,function(r){return day(pts(r))});var ds=Object.keys(by).sort();
 frame(h,d,Q.length,function(){return lineChart([{name:'Тех. долг',v:ds.map(function(k){var s=0;by[k].forEach(function(r){s+=num(r.debt)});return{y:s,r:by[k]}})}],ds,'ед.')})}},
c16:{n:16,t:'Использование навыков и инструментов',u:'вызовов',m:'tool_usage',f:function(h,R,d){var U=of(R,'tool_usage');var by=groupBy(U,function(r){return r.name});
 frame(h,d,U.length,function(){return barChart(Object.keys(by).sort(function(a,b){return by[b].length-by[a].length}).slice(0,15).map(function(k){return{label:k.slice(0,12),segs:[{v:by[k].length,r:by[k]}]}}),'вызовов')})}},
c17:{n:17,t:'Покрытие телеметрии по источникам (весь период)',u:'%',m:'coverage',min:1,f:function(h,R,d){var T=COV.telemetry||{};var ks=Object.keys(T).filter(function(k){return T[k]!=null&&(!F.contributor||k.startsWith(F.contributor+'/'))});
 frame(h,d,ks.length,function(){return barChart(ks.map(function(k){return{label:k.slice(0,12),segs:[{v:num(T[k]),r:[{kind:'coverage',source:k,percent:T[k]}]}]}}),'%')})}}
};
var SECTION_CHARTS={progress:['c1','c2','c3'],tasks:['c4','c14'],agents:['c5','c6','c9'],tokens:['c7','c8'],ci:['c11','c12','c13'],debt:['c15'],errors:['c10'],tools:['c16'],dataquality:['c17']};
var SECTION_KINDS={overview:null,progress:['task'],milestones:['milestone','task'],tasks:['task','stage_wait'],team:['contributor','agent_run'],agents:['agent_run'],tokens:['agent_run'],git:['pr','git_commit'],review:['review'],ci:['ci_run','test_result','ci_job'],quality:['quality_snapshot'],debt:['quality_snapshot'],errors:['incident'],tools:['tool_usage'],process:['friction','stage_wait'],risks:['risk','forecast'],dataquality:null};
function renderSection(sec,R){var host=document.getElementById('body-'+sec[0]);host.textContent='';
 var scoped=Object.keys(F).some(function(k){return F[k]!==''});
 var kinds=SECTION_KINDS[sec[0]],rows=kinds?R.filter(function(r){return kinds.indexOf(r.kind)>=0}):(sec[0]==='overview'?R:[]);
 var panels=(SNAP.panels||{})[sec[0]];
 var names={'summary':'Сводка','activation.historical':'История','cross_analytics':'Связи с механиками','progress.tasks':'Задачи','progress.time':'Время','progress.milestones':'Этапы','progress.observations':'Наблюдения','team':'Команда','agents':'Запуски','costs':'Расходы','git_pr.git':'Коммиты','git_pr.pr':'Запросы на слияние','ci_incidents':'Проверки','quality':'Качество','quality.debt':'Долг','ci_incidents.incidents':'Инциденты','git_pr.main_recovery':'Восстановление main','skills_tools':'Использование','skills_tools.blocks':'Блокировки','skills_tools.delays':'Задержки','risks_and_forecasts':'Риски и прогнозы','anomalies':'Аномалии','coverage':'Покрытие','activation.metrics':'Активация'};
 if(panels&&!scoped)Object.keys(panels).forEach(function(k){
  var v=panels[k],b=el('button',{type:'button','class':'sec'},'Детали · '+(names[k]||k)+(v.status==='awaiting_activation'?' · ожидает активации':''));
  b.onclick=function(){drill(sec[1],Array.isArray(v)?v:Object.entries(v).map(function(p){return {id:p[0],value:p[1]}}),k)};host.appendChild(b)});
 var ks=(scoped?[]:SNAP.kpis||[]).filter(function(k){return k.section===sec[0]||(sec[0]==='overview'&&!k.section)});
 if(sec[0]==='risks'&&panels&&!scoped){
  var risks=panels.risks_and_forecasts||{}, alerts=risks.risks||[], forecasts=Object.entries(risks.forecasts||{}).filter(function(x){return x[1]!=null});
  ks.push({label:'Сигналы риска',value:alerts.length,n:alerts.length,records:alerts});
  if(forecasts.length)ks.push({label:'Прогнозы',value:forecasts.length,n:forecasts.length,records:forecasts.map(function(x){return {id:x[0],forecast:x[1]}})})}
 if(sec[0]==='tokens')['tokens','cost'].forEach(function(k){
  var sample=rows.filter(function(r){return r[k]!=null});
  if(sample.length)ks.push({label:k==='tokens'?'Известные токены (включая оценки)':'Эквивалент API, USD (включая оценки)',n:sample.length,value:sample.reduce(function(a,r){return a+num(r[k])},0),records:sample})});
 if(sec[0]==='team'||sec[0]==='agents'||sec[0]==='milestones'){
  var field={team:'contributor',agents:'model',milestones:'milestone'}[sec[0]];
  var groups=groupBy(rows,function(r){return r[field]});
  Object.keys(groups).sort(function(a,b){return groups[b].length-groups[a].length}).slice(0,8).forEach(function(k){
   ks.push({label:'Записи · '+k,n:groups[k].length,value:groups[k].length,records:groups[k]})})}
 if(rows.length)ks.push({label:'Записи раздела',value:rows.length,n:rows.length,records:rows});
 var kb=el('div',{'class':'kpis'});ks.forEach(function(k){var c=el('div',{'class':'kpi',tabindex:0});c.appendChild(el('small',null,k.label||k.id));c.appendChild(el('b',null,(k.value==null?'—':fmt(k.value))+(k.unit?' '+k.unit:'')));
  c.appendChild(el('small',null,'n='+(k.n==null?'?':k.n)+' · с '+(k.start||STARTS[k.id]||'—')));c.addEventListener('click',function(){drill(k.label||k.id,k.records||rows.filter(function(r){return !k.id||!k.id.startsWith('historical.')||String(r.session_schema_version)===k.id.split(':v')[1]}),'Начало измерений: '+(k.start||STARTS[k.id]||'—'))});kb.appendChild(c)});
 if(!ks.length)kb.appendChild(el('div',{'class':'meta'},'Нет измерений в выборке.'));host.appendChild(kb);
 var ids=SECTION_CHARTS[sec[0]];if(ids){var grid=el('div',{'class':'charts'});ids.forEach(function(id){var d=CH[id];d.id=id;d.f(grid,R,d)});host.appendChild(grid)}

 if(sec[0]==='dataquality'){var g=COV.gaps||[];var ul=el('ul');g.forEach(function(x){ul.appendChild(el('li',null,typeof x==='string'?x:JSON.stringify(x)))});host.appendChild(el('h3',null,'Пробелы покрытия ('+g.length+')'));host.appendChild(ul);
  var mt=el('table');var th=el('tr');['Метрика','Версия','Статус','Начало сбора'].forEach(function(x){th.appendChild(el('th',null,x))});mt.appendChild(th);
  (SNAP.metrics||[]).slice(0,300).forEach(function(m){var tr=el('tr');[m.metric_id,m.metric_version,m.collection_status,m.activated_at||'—'].forEach(function(x){tr.appendChild(el('td',null,x==null?'':x))});tr.addEventListener('click',function(){drill(m.title_ru||m.metric_id,[m])});mt.appendChild(tr)});host.appendChild(mt)}
 if(rows.length){var wrap=el('div',{'class':'tbl'});var t=el('table');var hr=el('tr');['Вид','ID','Время','Статус','Участник','Модель','Связь'].forEach(function(x){hr.appendChild(el('th',null,x))});var thd=el('thead');thd.appendChild(hr);t.appendChild(thd);var tb=el('tbody');
  rows.slice(0,200).forEach(function(r){var tr=el('tr');[r.kind,r.id||r.task_id||r.pr_id||r.name,pts(r),r.status,r.contributor,r.model,r.link_class||'missing'].forEach(function(x){tr.appendChild(el('td',null,x==null?'':x))});tr.addEventListener('click',function(){drill((r.kind||'')+' '+(r.id||''),[r])});tb.appendChild(tr)});
  t.appendChild(tb);wrap.appendChild(t);host.appendChild(el('div',{'class':'meta'},'Записей: '+rows.length+(rows.length>200?' (показаны первые 200)':'')));host.appendChild(wrap)}
 else if(!ids&&sec[0]!=='dataquality'&&!ks.length)host.appendChild(el('div',{'class':'nodata'},'Недостаточно данных для раздела (n=0)'))}
function render(){var R=filtered();document.getElementById('count').textContent='Записей после фильтров: '+R.length+' из '+RECS.length;SECTIONS.forEach(function(s){renderSection(s,R)})}
buildFilters();
var tg=document.getElementById('theme');tg.addEventListener('click',function(){var r=document.documentElement;r.dataset.theme=r.dataset.theme==='dark'?'light':'dark'});
if(window.matchMedia&&window.matchMedia('(prefers-color-scheme: dark)').matches)document.documentElement.dataset.theme='dark';
var links=document.querySelectorAll('nav a');window.addEventListener('scroll',function(){var cur='';SECTIONS.forEach(function(s){var e=document.getElementById('sec-'+s[0]);if(e&&e.getBoundingClientRect().top<140)cur='#sec-'+s[0]});links.forEach(function(a){a.classList.toggle('on',a.getAttribute('href')===cur)})});
document.addEventListener('keydown',function(e){if(e.key==='Escape')document.getElementById('drawer').classList.remove('open')});
render();
})();
"""


_PANELS = {
    "overview": ("summary", "activation.historical", "cross_analytics"),
    "progress": ("progress.tasks", "progress.time"),
    "milestones": ("progress.milestones",),
    "tasks": ("progress.tasks", "progress.observations"),
    "team": ("team",), "agents": ("agents",), "tokens": ("costs",),
    "git": ("git_pr.git", "git_pr.pr"), "review": ("git_pr.pr",),
    "ci": ("ci_incidents",), "quality": ("quality",), "debt": ("quality.debt",),
    "errors": ("ci_incidents.incidents", "git_pr.main_recovery"),
    "tools": ("skills_tools",), "process": ("skills_tools.blocks", "skills_tools.delays"),
    "risks": ("risks_and_forecasts", "anomalies"), "dataquality": ("coverage",),
}
_CATEGORIES = dict(tasks="tasks", time="progress", milestone="milestones", team="team",
                   agent="agents", usage="tokens", git="git", pr="review", ci="ci",
                   quality="quality", tool="tools", delivery="dataquality", cross="overview")
_CHART_METRICS = dict(task_flow="tasks.created", task_duration="time.cycle_time",
                      agent_runs="agent.runs", token_usage="usage.total", cost="usage.api_equivalent",
                      incidents="ci.incidents", ci="ci.checks", stage_wait="time.queue",
                      tech_debt="quality.debt", tool_usage="tool.frequency", coverage="delivery.coverage")


def _flat_records(snapshot):
    from .metrics.agents_costs import compute_agents_costs
    from .metrics.progress import PAIRS
    from .constants import to_local_tz
    from .metrics import seconds

    raw = snapshot.get("records") or snapshot.get("drilldown", {}).get("records", [])
    rows = [dict(r) for r in raw if isinstance(r, dict)]
    agents = snapshot.get("agents") or {}
    ledger = agents.get("ledger") or []
    if not ledger and any(isinstance(r.get("tokens"), dict) for r in rows):
        ledger = compute_agents_costs([r for r in rows if r.get("kind") == "agent_run"])[0]["ledger"]

    def run_key(r):
        return r.get("repository_id"), r.get("task_key"), r.get("run_id")

    runs = {run_key(r): r for r in ledger}
    incidents = snapshot.get("ci_incidents", {}).get("incidents") or []
    recovered = {(i.get("repository_id"), i.get("signature")): i for i in incidents}
    observations = {r["task_key"]: r for r in snapshot.get("progress", {}).get("observations") or []}
    zone = snapshot.get("timezone")
    if zone:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            zone = ZoneInfo(zone)
        except ZoneInfoNotFoundError:
            # Use the same fixed offset as the engine on hosts without tzdata.
            zone = to_local_tz(snapshot.get("generated_at_utc") or "2000-01-01", zone).tzinfo
    for row in rows:
        if zone and row.get("occurred_at"):
            row["ts"] = to_local_tz(row["occurred_at"], zone).isoformat()
            for field in ("created_at", "started_at", "review_at", "closed_at", "finished_at", "done_at"):
                if row.get(field):
                    row[field] = to_local_tz(row[field], zone).isoformat()
        for dest, src in (("role", "agent_role"), ("repo", "repository_id"), ("milestone", "milestone_id"),
                          ("source", "source_id"), ("ts", "occurred_at"), ("link_class", "link_status"),
                          ("finished_at", "completed_at"), ("cause", "error_type")):
            if row.get(dest) is None and row.get(src) is not None:
                row[dest] = row[src]
        modules = sorted({str(f["module"]) for f in row.get("files") or []
                          if isinstance(f, dict) and f.get("module")})
        if modules:
            row["modules"] = modules
            row.setdefault("module", modules[0])
        kind = row.get("kind")
        if kind == "agent_run":
            run = runs.get(run_key(row), row)
            if isinstance(row.get("tokens"), dict):
                usage = row.pop("tokens")
                row["usage"] = usage
                if usage.get("accuracy") not in ("n/a", "not_applicable") and any(
                        usage.get(k) is not None for k in ("total", "input", "output", "total_tokens",
                                                            "input_tokens", "output_tokens")):
                    row["tokens"] = run.get("total", usage.get("total"))
            elif row.get("tokens") is None and row.get("total_tokens") is not None:
                row["tokens"] = row["total_tokens"]
            row.setdefault("cost", run.get("api_equivalent", row.get("estimated_api_cost_usd", row.get("cost_usd"))))
        elif kind == "task":
            obs = observations.pop(row.get("task_key"), {})
            times = obs.get("times", {})
            if row.get("done_at"):
                row.setdefault("closed_at", row["done_at"])
            duration = times.get("cycle_time", row.get("duration_sec"))
            if duration is None and row.get("started_at") and row.get("closed_at"):
                duration = seconds(row["started_at"], row["closed_at"])
            if duration is not None:
                row.setdefault("duration_h", duration / 3600)
            row["waits"] = {k: v / 3600 for k, v in times.items() if k in PAIRS and v is not None}
        elif kind == "quality_snapshot":
            if isinstance(row.get("debt"), dict):
                row["debt_by_area"] = row["debt"]
                row["debt"] = sum(row["debt"].values())
            if isinstance(row.get("markers"), list):
                row.setdefault("debt", len(row["markers"]))
        elif kind == "ci_run" and row.get("conclusion"):
            row["status"] = row["conclusion"]
        elif kind == "incident":
            incident = recovered.pop((row.get("repository_id"), row.get("signature")), {})
            recovery = row.get("recovery_time_sec", incident.get("recovery_time_sec"))
            if recovery is not None:
                row.setdefault("recovery_h", recovery / 3600)
            row.setdefault("cause", incident.get("category", row.get("category")))
    return rows


def _normalize_snapshot_for_ui(snapshot, *, records=None):
    if not isinstance(snapshot, dict):
        return {}
    if "activation" not in snapshot and "drilldown" not in snapshot and "summary" not in snapshot:
        return snapshot
    from .activation import metric_key
    panels = {}
    for section, paths in _PANELS.items():
        panels[section] = {}
        for path in paths:
            value = snapshot
            for part in path.split("."):
                value = value.get(part) if isinstance(value, dict) else None
            if value is not None:
                panels[section][path] = value
    activation = snapshot.get("activation", {})
    coverage = dict(snapshot.get("coverage", {}))
    starts = dict(coverage.get("metric_starts", {}))
    kpis = list(snapshot.get("kpis", []))
    summary = snapshot.get("summary", {})
    if "event_count" in summary:
        kpis.append(dict(label="События в выборке", value=summary["event_count"], n=summary["event_count"]))
    for m in snapshot.get("metrics", []):
        name, version = m["metric_id"], m.get("metric_version", 1)
        key = metric_key(name, version)
        state = activation.get("metrics", {}).get(key, {})
        start = state.get("effective_metric_start") or m.get("activated_at")
        starts[key] = start
        item = activation.get("series", {}).get(key, {})
        section = _CATEGORIES.get(m.get("category"), "overview")
        if name.startswith("historical."):
            section = dict(tasks="progress", runs="agents", skills="tools").get(name.split(".")[-1], "overview")
        elif name == "quality.debt":
            section = "debt"
        elif name in ("ci.incidents", "ci.recovery", "ci.repeats"):
            section = "errors"
        elif name in ("tool.blocks", "tool.delays", "tool.manual"):
            section = "process"
        value = item.get("value")
        if isinstance(value, dict):
            value = value.get("median", value.get("p50"))
        if isinstance(value, list):
            value = None
        label = m.get("title_ru", name)
        if name.startswith("historical."):
            label += f" · история v{version}"
        if start and state.get("status") != "deactivated":
            for alias, ident in _CHART_METRICS.items():
                if name == ident:
                    starts[alias] = start
        if value is not None:
            kpis.append(dict(id=key, section=section, label=label, value=value,
                             n=item.get("sample_size"), start=start, unit=m.get("measurement_unit")))
    coverage["metric_starts"] = starts
    panels["dataquality"]["activation.metrics"] = activation.get("metrics", {})
    if records is None:
        records = _flat_records(snapshot)
    for row in records:
        if row.get("source") == "session_logs" and row.get("session_schema_version"):
            key = metric_key("historical.sessions", row["session_schema_version"])
            row.setdefault("activated_at", starts.get(key))
    return dict(meta=snapshot.get("meta", {}), coverage=coverage, metrics=snapshot.get("metrics", []),
                panels=panels, records=records, kpis=kpis)


def render_dashboard_html(snapshot: dict, *, title: str = DEFAULT_TITLE) -> str:
    snapshot = _normalize_snapshot_for_ui(snapshot)
    meta = snapshot.get("meta") or {}
    cov = snapshot.get("coverage") or {}
    complete = cov.get("report_complete", True)
    banner = ""
    if cov.get("report_complete") is False:
        banner = ('<div id="banner" role="alert">Отчёт неполный: есть ожидающие синхронизации события '
                  'или пробелы покрытия</div>')
    nav = "".join(f'<a href="#sec-{sid}">{i}. {escape_html(name)}</a>'
                  for i, (sid, name) in enumerate(SECTIONS, 1))
    secs = "".join(
        f'<section id="sec-{sid}"><h2>{i}. {escape_html(name)}</h2>'
        f'<div class="meta">Версия методики: {escape_html(meta.get("methodology_version", "—"))}</div>'
        f'<div id="body-{sid}"></div></section>'
        for i, (sid, name) in enumerate(SECTIONS, 1))
    sections_json = safe_json_for_html([[sid, name] for sid, name in SECTIONS])
    data = safe_json_for_html(snapshot)
    return (
        '<!DOCTYPE html>\n<html lang="ru"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{escape_html(title)}</title><style>{_CSS}</style></head><body>'
        f'<header><h1>{escape_html(title)}'
        f'<span class="tag">методика: {escape_html(meta.get("methodology_version", "—"))}</span>'
        f'<span class="tag">пакет аналитики {escape_html(PACKAGE_VERSION)}</span>'
        f'<span class="tag">сформировано: {escape_html(meta.get("generated_at", "—"))}</span>'
        f'<span class="tag" id="count"></span>'
        '<button type="button" class="sec" id="theme">☀/☾ Тема</button></h1>'
        '<div id="filters"></div></header>'
        f'{banner}<div class="layout"><nav aria-label="Разделы">{nav}</nav><main>'
        f'<noscript>Для интерактивности нужен JavaScript.</noscript>{secs}</main></div>'
        '<div id="tip"></div><aside id="drawer" aria-label="Детали"></aside>'
        f'<script type="application/json" id="snapshot">{data}</script>'
        f'<script type="application/json" id="sections">{sections_json}</script>'
        f'<script>{_JS}</script></body></html>\n'
    )


def write_dashboard(snapshot: dict, out_path: Path, *, title: str = DEFAULT_TITLE) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_dashboard_html(snapshot, title=title), encoding="utf-8", newline="\n")
    return out_path
