(()=>{
'use strict';
const $=(s,r=document)=>r.querySelector(s),all=(s,r=document)=>[...r.querySelectorAll(s)];
const vids=all('.film.recording video');
const clips=[];
const time=s=>Math.floor(s/60)+':'+String(Math.floor(s%60)).padStart(2,'0');
const pauseOthers=clip=>clips.forEach(c=>{if(c!==clip)c.pause()});
for(const v of vids){
 const fig=v.closest('.film'),watch=$('.watch',v.closest('article')), stage=$('.stage',fig), rail=$('.playerbar input',fig), switcher=$('.switch',fig), eye=$('.viewfinder',fig), expand=$('.expand',fig), go=$('.go',fig), clock=$('.clock',fig), note=$('.note',fig);
 const sheet=JSON.parse(fig.dataset.clip),frames=all('.frame',fig), len=sheet.dur;
 const replay=$('.replay',fig),native=$('.native',fig);
 let position=0, origin=0,run=false,tickId,last=-1, browser=false;
 $('.dur',watch).textContent=time(len);
 function paint(t){
   position=Math.max(0,Math.min(len,t));
   const n=sheet.seq.reduce((k,u)=>u[0]<=position?u[1]:k,0);
   if(n!==last){if(last>=0)frames[last].hidden=true;frames[n].hidden=false;last=n}
   const label=sheet.notes.reduce((memo,t)=>t[0]<=position?t[1]:memo,'');
   if(note.textContent!==label){note.textContent=label;eye.title=label}
   clock.textContent=time(position)+' / '+time(len);rail.value=position;
   rail.setAttribute('aria-valuetext',clock.textContent);
 }
 function sync(){fig.classList.toggle('running',run);const a=run?'Пауза':position>=len?'Повторить запись':'Воспроизвести запись';go.setAttribute('aria-label',a);go.title=a;eye.setAttribute('aria-label',a)}
 function stop(){cancelAnimationFrame(tickId);run=false;sync()}
 function pause(){stop();v.pause()}
 const clip={pause,fig}; clips.push(clip);
 function tick(){if(!run)return;paint((performance.now()-origin)/1000);if(position>=len)stop();else tickId=requestAnimationFrame(tick)}
 function play(){pauseOthers(clip);
   if(position>=len)paint(0);
   if(browser){if(v.ended)v.currentTime=0;v.play().catch(()=>{if(browser){swap(false,false);play()}});return}
   if(run)return;
   run=true;origin=performance.now()-position*1000;sync();tickId=requestAnimationFrame(tick)
 }
 function toggle(){run?stop():play()}
 function swap(useNative,carry=true){
   if(stage.classList.contains('big'))expand.click();
   const live=run||!v.paused;
   pause();browser=useNative;native.hidden=!useNative;replay.hidden=useNative;
   switcher.textContent=browser?'Основной плеер':'Другой плеер';
   if(browser){v.currentTime=position;v.play().catch(()=>{if(browser){swap(false,false);play()}})}
   else {paint(position);if(live&&carry) play()}
 }
 go.onclick=toggle;eye.onclick=toggle;
 watch.addEventListener('click',e=>{if(e.ctrlKey||e.metaKey||e.shiftKey)return;play()});
 rail.addEventListener('input',()=>{paint(rail.valueAsNumber);origin=performance.now()-position*1000;sync()});
 rail.addEventListener('keydown',e=>{if(e.key===' '){e.preventDefault();toggle()}if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();paint(position+(e.key==='ArrowLeft'?-.5:.5));origin=performance.now()-position*1000}});
 for(const jump of all('.jump-time',fig))jump.addEventListener('click',()=>{
       const mark=+jump.dataset.t;paint(mark);if(browser)v.currentTime=mark;else if(run)origin=performance.now()-mark*1000;
       fig.scrollIntoView({block:'start'});play();
    });switcher.onclick=()=>swap(!browser);
 v.onplay=()=>pauseOthers(clip);
 v.ontimeupdate=()=>{if(browser)paint(v.currentTime)};
 v.onerror=()=>{if(browser){swap(false,false);play()}};
 expand.onclick=()=>{let bigger=stage.classList.toggle('big');document.body.classList.toggle('expanded',bigger);expand.title=bigger?'Свернуть запись':'Развернуть запись';expand.setAttribute('aria-label',expand.title)};
 paint(0);sync();native.hidden=true;replay.hidden=false;$('.underbar',fig).hidden=false
}
document.addEventListener('keydown',e=>{if(e.key==='Escape')$('.stage.big .expand')?.click()});
document.addEventListener('visibilitychange',()=>{if(document.hidden)pauseOthers(null)});
window.addEventListener('hashchange',()=>{clips.forEach(c=>{if(!c.fig.getClientRects().length){c.pause();$('.stage.big .expand',c.fig)?.click()}})});
for(const diff of all('details.diff')){
 const gallery=diff.previousElementSibling,images=all('.picture img',gallery),parts=all('.overlay-layer img',diff),slider=$('.splitbar',diff),surface=$('.split',diff);
 parts[0].src=images[1].src;parts[1].src=images[0].src;
 const change=value=>{slider.value=String(value);surface.style.setProperty('--split',slider.value+'%');slider.setAttribute('aria-valuetext','Макет '+slider.value+'%')};
 slider.oninput=()=>change(slider.value);
 for(const el of all('[data-to]',diff))el.onclick=()=>change(+el.dataset.to);
 $('input[type=checkbox]',diff).onchange=e=>surface.classList.toggle('no-region',!e.target.checked);
 const move=e=>{const box=surface.getBoundingClientRect();change(Math.round(100*(e.clientX-box.left)/box.width))};
 surface.onpointerdown=e=>{surface.setPointerCapture(e.pointerId);move(e)};
 surface.onpointermove=e=>{if(surface.hasPointerCapture(e.pointerId))move(e)};
}

for(const v of all('video[data-movie]'))v.src=v.closest('figure').querySelector('a.save').href;
})();
