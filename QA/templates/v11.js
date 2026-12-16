(()=>{
'use strict';
const $=(s,r=document)=>r.querySelector(s),all=(s,r=document)=>[...r.querySelectorAll(s)],id=s=>document.getElementById(s);
const {task,version,comparisons,retests}=JSON.parse($('#registry').textContent), api=window.QAtools, cards=all('article.bug');
const proofs=new Map(retests.map(row=>[row.uid,row.proof]));
const storage='yg-qa-fold-'+task+'-v'+version;
let state={};
try{state=JSON.parse(localStorage.getItem(storage)||'{}')||{}}catch{}
function remember(){
 try{localStorage.setItem(storage,JSON.stringify(Object.fromEntries(cards.map(c=>[c.id,{closed:c.classList.contains('closed'),page:c.dataset.page}]))))}catch{}
}
function pause(c){
 for(const btn of all('.stage.big .expand,.running .go',c))btn.click();
 for(const v of all('video',c))v.pause()
}
function heads(){
 if(!$('#fold-all'))return;
 $('#fold-all').textContent=cards.some(c=>!c.classList.contains('closed'))?'Свернуть все':'Развернуть все'
}
function fold(c,closed){
 if(closed)pause(c);
 const b=$('.fold',c);
 b.title=closed?'Раскрыть баг':'Свернуть баг';b.setAttribute('aria-expanded',String(!closed));
 b.setAttribute('aria-label',b.title+' '+$('.n11',c).textContent);
 $('.unfold',c).hidden=closed;c.classList.toggle('closed',closed);
 if(!closed)prepare(c);
 heads();window.dispatchEvent(new Event('scroll'))
}
function choose(c,page,focus=false){
 const buttons=all('[role=tab]',c);
 const active=buttons.find(t=>t.dataset.view===page)||buttons[0];
 page=active.dataset.view;
 if(c.dataset.page!==page)pause(c);
 c.dataset.page=page;
 for(const t of buttons){t.setAttribute('aria-selected',String(t===active));t.tabIndex=t===active?0:-1}
 const base=['web','app','details'].includes(page);
 const main=$('.main11',c);main.hidden=!base;
 if(base)c.dataset.view=page;
 for(const el of all('.extra11,.device-body',c))el.hidden=el.dataset.page!==page;
 for(const el of all('li[data-for],.watch[data-for]',c))el.hidden=el.dataset.for!==c.dataset.view;
 if(!c.classList.contains('closed'))prepare(c);
 if(focus)active.focus({preventScroll:true});
 window.dispatchEvent(new Event('scroll'))
}
function prepare(c){
 if(c.dataset.page!=='pixels')return;
 for(const pic of all('details[open] img[data-photo]',c))if(!pic.hasAttribute('src'))pic.src=$('#shot-'+pic.dataset.photo+' img').src;
 for(const box of all('.pair11:not([data-ready])',c))if($('details[open]',box))compare(box)
}
document.addEventListener('toggle',e=>{
 const group=e.target;
 if(!group.matches('details'))return;
 if(!group.open){pause(group);return}
 if(!group.hasAttribute('data-media'))return;
 const grid=$('.rt-files',group);
 if(grid&&!grid.dataset.ready){
  const files=proofs.get(grid.dataset.entry);
  for(const [i,item] of all('.rt-proof',grid).entries()){
   $('img,video',item).src=$('a[download]',item).href=files[i].src
  }
  grid.dataset.ready='yes'
 }
 const card=group.closest('.bug');
 if(card)prepare(card)
},true);
async function compare(box){
 box.dataset.ready='loading';
 const pair=comparisons[+box.dataset.compare], [x,y,w,h]=pair.boxA;
 const canv=all('canvas',box),[threshold,over,opacity]=all('input',box),score=$('.score11',box);
 try{
  const imgs=await Promise.all([box.dataset.first,box.dataset.second].map(async n=>{let source=$('#shot-'+n+' img');source.loading='eager';await source.decode();return source}));
  for(const c of canv){c.width=w;c.height=h;c.style.maxWidth=(w<100?Math.min(12*w,330):w)+'px';c.style.imageRendering=w<100?'pixelated':'auto'}
  const [a,b]=imgs.map((im,j)=>{const ctx=canv[j].getContext('2d',{willReadFrequently:true});ctx.drawImage(im,...(j?pair.boxB:pair.boxA),0,0,w,h);return ctx.getImageData(0,0,w,h).data});
  function paint(){
   const ctx=canv[2].getContext('2d'),img=ctx.createImageData(w,h),mix=+opacity.value/100,t=+threshold.value;
   let n=0;
   for(let j=0;j<a.length;j+=4){
    const hit=Math.max(Math.abs(a[j]-b[j]),Math.abs(a[j+1]-b[j+1]),Math.abs(a[j+2]-b[j+2]))>t;
    if(hit)n++;
    for(let k=0;k<3;k++)img.data[j+k]=over.checked?a[j+k]*(1-mix)+b[j+k]*mix:hit?[216,24,95][k]:190+b[j+k]*.25;
    img.data[j+3]=255
   }
   ctx.putImageData(img,0,0);opacity.parentElement.hidden=!over.checked;
   $('output',box).textContent=t;$('.boards11>div:last-child>b',box).textContent=over.checked?'Наложение':'Разница';
   score.dataset.count=n;
   score.textContent=(100*n/(w*h)).toLocaleString('ru',{maximumFractionDigits:2})+'% · '+n+' из '+w*h+' пикселей выше порога · '+w+' × '+h+' px'
  }
  threshold.oninput=opacity.oninput=over.onchange=paint;
  $('.bar11 button',box).onclick=()=>{threshold.value=24;over.checked=false;opacity.value=50;paint()};
  paint();box.dataset.ready='yes'
 }catch{score.textContent='Не удалось открыть исходные снимки.';box.dataset.ready='error'}
}
for(const c of cards){
 const item=state[c.id]||{};
 choose(c,item.page);fold(c,item.closed!==false);
 const title=$('.bug-title',c);
 title.onclick=e=>{
  if(e.target.closest('a,label,input'))return;
  if(e.target.closest('.rt-link')){
   fold(c,false);choose(c,'history',true)
  }else fold(c,!$('.unfold',c).hidden);
  remember()
 };
 const tabs=all('[role=tab]',c);
 for(const [n,t] of tabs.entries()){
  t.onclick=()=>{choose(c,t.dataset.view);remember()};
  t.onkeydown=e=>{
   const k=e.key;
   if(!['ArrowLeft','ArrowRight','Home','End'].includes(k))return;
   e.preventDefault();
   const ix=k==='Home'?0:k==='End'?tabs.length-1:(n+tabs.length+(k==='ArrowLeft'?-1:1))%tabs.length;
   choose(c,tabs[ix].dataset.view,true);remember()
  }
 }

}
if($('#fold-all')){
 $('#fold-all').onclick=()=>{
  const close=cards.some(c=>!c.classList.contains('closed'));
  for(const c of cards)fold(c,close);remember()
 };
 const pick=$('#bulk-start'),batch=$('#batch'),checkbox=$('#all-picks'),selected=()=>cards.filter(c=>$('.pick',c).checked);
 function count(){const n=selected().length;batch.disabled=!n;batch.textContent='В Planfix · '+n;checkbox.checked=n===cards.length;checkbox.indeterminate=n>0&&n!==cards.length}
 pick.onclick=()=>{
  const on=batch.hidden;batch.hidden=checkbox.parentElement.hidden=!on;pick.textContent=on?'Отмена':'Выбрать несколько';
  for(const c of cards){$('.pickbox',c).hidden=!on;$('.pick',c).checked=false}
  count()
 };
 checkbox.onchange=()=>{for(const c of cards)$('.pick',c).checked=checkbox.checked;count()};
 for(const c of cards)$('.pick',c).onchange=count;
 batch.onclick=()=>{const list=selected();if(list.length)api.show(list[0],false,list)}
}
for(const btn of all('.plain-question')){
 const original=btn.textContent;
 btn.addEventListener('click',async()=>{
  const q=btn.closest('.question'),body=all('h3, p',q).filter(n=>!n.closest('figure,figcaption,.gallery')).map(n=>n.innerText.trim()).filter(Boolean).join('\n\n');
  let ok=false;
  try{await navigator.clipboard.writeText(body);ok=true}catch{
   const tmp=document.createElement('textarea');tmp.value=body;tmp.style.position="fixed";tmp.style.top="0";document.body.appendChild(tmp);tmp.select();
   const plain=e=>{e.preventDefault();e.clipboardData.setData('text/plain',body)};
   document.addEventListener('copy',plain);
   try{ok=document.execCommand('copy')}finally{document.removeEventListener('copy',plain);tmp.remove();btn.focus()}
  }
  btn.textContent=ok?'Скопировано':'Копирование недоступно';
  clearTimeout(btn.timer);btn.timer=setTimeout(()=>btn.textContent=original,2000)
 })
}
const matrix=$('.check-sheet'),pf=$('#platform-filter'),sf=$('#state-filter');
function filterChecks(){
 if(!matrix)return;
 const rows=all('tbody',matrix);
 all('[data-platform]',matrix).forEach(item=>item.hidden=!!pf.value&&item.dataset.platform!==pf.value);
 let count=0;
 rows.forEach(row=>{
  const shown=all('[data-state]:not([hidden])',row);
  row.hidden=!!sf.value&&!shown.some(td=>td.dataset.state===sf.value);
  $('[colspan]',row).colSpan=shown.length+1;
  if(!row.hidden)count++;else pause(row);
 });
 $('.no-cases',matrix).hidden=count>0;
 $('output',matrix).textContent=count===rows.length?'':count+' из '+rows.length;
 window.dispatchEvent(new Event('scroll'));
}
function toggleCase(row,expand){
 const button=$('button',row),detail=id(button.getAttribute('aria-controls'));
 if(!expand)pause(detail);
 detail.hidden=!expand;
 button.setAttribute('aria-expanded',String(expand));
}
if(matrix){
 pf.onchange=sf.onchange=filterChecks;
 $('.no-cases button',matrix).onclick=()=>{pf.value=sf.value='';filterChecks();(pf.parentElement.hidden?sf:pf).focus()};
 for(const row of all('tbody',matrix)){
  $('.scenario',row).onclick=()=>toggleCase(row,$('button',row).getAttribute('aria-expanded')!=='true');
 }
 filterChecks()
}
for(const btn of all('.copy-build'))btn.onclick=async()=>{
 try{await navigator.clipboard.writeText(btn.dataset.value);api.notify('Скопировано в буфер')}
 catch{
  const input=document.createElement('textarea');input.value=btn.dataset.value;input.style.position='fixed';input.style.top='0';
  document.body.append(input);input.select();
  let ok=false;
  try{ok=document.execCommand('copy')}finally{input.remove();btn.focus({preventScroll:true})}
  if(ok)api.notify('Скопировано в буфер');else window.prompt('Скопируйте значение',btn.dataset.value)
 }
};


function reveal(hash){
 const el=id(hash.slice(1));if(!el)return;
 const row=el.closest('.check-sheet tbody');
 if(row){pf.value=sf.value='';filterChecks();toggleCase(row,true)}
 const c=el.closest('article.bug');
 if(c){
  const page=el.closest('[data-page]:not(article)');
  if(page)choose(c,page.dataset.page);
  if(el===c&&c.classList.contains('closed'))choose(c,c.dataset.view);
  fold(c,false);remember()
 }
 for(let p=el.parentElement;p;p=p.parentElement)if(p.tagName==='DETAILS')p.open=true;
 requestAnimationFrame(()=>el.scrollIntoView({block:'start'}))
}
document.addEventListener('click',e=>{const a=e.target.closest('a[href^="#"]');if(a)reveal(a.hash)},true);
window.addEventListener('hashchange',()=>reveal(location.hash));if(location.hash)reveal(location.hash);
})();
