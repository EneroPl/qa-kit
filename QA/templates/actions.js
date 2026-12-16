(()=>{
'use strict';
const $=(s,root=document)=>root.querySelector(s),all=(s,root=document)=>Array.from(root.querySelectorAll(s)),bugs=all('article.bug');
const toast=$('#flash'),pf=$('#planfix'),theme=$('.night');
let timer;
function notify(t){toast.textContent=t;toast.hidden=false;clearTimeout(timer);timer=setTimeout(()=>toast.hidden=true,3400)}
function setTheme(on){
 document.documentElement.classList.toggle('dark',on);theme.title=on?'Светлая тема':'Тёмная тема';theme.setAttribute('aria-label',theme.title);theme.setAttribute('aria-pressed',String(on));
}
try{setTheme(localStorage.getItem('yg-qa-scheme')==='dark')}catch{setTheme(false)}
theme.onclick=()=>{const on=!document.documentElement.classList.contains('dark');setTheme(on);try{localStorage.setItem('yg-qa-scheme',on?'dark':'light')}catch{}};
const save=(name,blob)=>{const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),60000)};
const prefix=b=>b.dataset.num||String(+b.id.slice(1)).padStart(2,'0');
const txt=x=>x.textContent.replace(/\s+/g,' ').trim();
const esc=t=>String(t).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function compose(b,images=true,movie=true,platform='all'){
 const only=platform!=='all'&&b.classList.contains('dual');
 const panel=only?$('.device-body[data-view="'+platform+'"]',b):b;
 const title=txt($('.bug-title h3',b)).replace(/\s*\((?:фронт|бек|бэк)\)\s*$/iu,''), lines=[title], parts=[];
 const para=(inner,style='')=>'<p style="color:#000;margin:0 0 12px;line-height:1.5;'+style+'">'+inner+'</p>';
 const heading=(s,color='')=>para('<strong'+(color?' style="color:'+color+'"':'')+'>'+esc(s)+'</strong>','margin:16px 0 5px;');
 const section=(s,v,c)=>{parts.push(heading(s,c),para(esc(v)));lines.push(s+'\n'+v)};
 parts.push(para('<strong>'+esc(title)+'</strong>','font-size:18px;'));

 const summary=only?(platform==='app'?b.dataset.appSummary:b.dataset.webSummary):txt($('.env-summary',b));
 const envRows=all('.environment li',b).filter(li=>!only||!li.dataset.for||li.dataset.for===platform).map(li=>[txt($('b',li)),txt($('span',li))]);
 parts.push(heading('Окружение'),para(esc(summary),'margin-bottom:6px;'));
 if(envRows.length)parts.push(para(envRows.map(([label,value])=>'–&nbsp;<strong>'+esc(label)+'</strong>&emsp;'+esc(value)).join('<br>'),'line-height:1.65;'));
 lines.push('Окружение\n'+summary+'\n'+envRows.map(([label,value])=>'– '+label+'\u2003'+value).join('\n'));

 const fields=only?panel:($('template.pf-source',b)?.content||b);
 const steps=all('ol.steps>li',fields).map((li,i)=>(i+1)+'. '+txt(li));
 parts.push(heading('Шаги воспроизведения'),para(steps.map(esc).join('<br>'),'line-height:1.7;'));
 lines.push('Шаги воспроизведения\n'+steps.join('\n'));
 section('Ожидаемый результат',txt($('.expected p',fields)),'#000');
 section('Фактический результат',txt($('.actual p',fields)),'#000');
 section('Воспроизведение',txt(all('.findings dt',fields).find(x=>txt(x)==='Проверено').nextElementSibling));

 const captions=[];
 for(const a of all('.gallery a.png[download],figure.film a.save[download]',panel)){
    const f=a.closest('figure'),vid=a.classList.contains('save'),include=vid?movie:images;
    if(!include)continue;
    const mark=vid?$('.jump-time b',f):null;
    const desc=txt($('figcaption>span',f))+(mark?' · смотреть с '+txt(mark):'');
    const label=desc+' · '+a.download;
    const src=a.getAttribute('href');
    captions.push(label);
    const media=vid?'<video controls playsinline preload="metadata" width="560" style="max-width:100%;height:auto" src="'+src+'"></video>':
       '<img src="'+src+'" alt="'+esc(a.download)+'" style="max-width:100%;height:auto" width="'+Math.min(640,$('.picture img',f).naturalWidth||+$('.picture img',f).getAttribute('width')||440)+'">';
    parts.push(para(media,'margin:12px 0 4px;'));
    parts.push(para(esc(vid?label:desc), 'font-size:14px;'));
 }
 if(captions.length)lines.push(captions.join('\n'));
 return {html:parts.join(''),plain:lines.join('\n\n'),title};
}
let selected,current,batch;
const hint=()=>$('.pf-hint',pf);
const mediaNote='Редактор может убрать медиа. В этом случае скопируйте PNG отдельно и прикрепите MP4 из отчёта.';
function render(){
 const area=$('.pf-preview',pf);
 const s=$('#pf-scope').value;
 const cards=batch||[selected];
 const filtered=cards.filter(b=>s==='all'||b.classList.contains('dual')||(s==='web'?/desktop|mobile/.test(b.dataset.device):b.dataset.device.includes('native')));
 const panels=filtered.map(b=>s==='all'||!b.classList.contains('dual')?b:$('.device-body[data-view="'+s+'"]',b));
 const images=$('#pf-images'),videos=$('#pf-video');
 images.parentElement.hidden=!panels.some(p=>$('.gallery a.png',p));
 videos.parentElement.hidden=!panels.some(p=>$('figure.film a.save',p));
 $('.pf-options',pf).hidden=images.parentElement.hidden&&videos.parentElement.hidden;
 const reports=filtered.map(b=>compose(b,images.checked,videos.checked,s));
 current={title:reports.length>1?'Баги · '+reports.length:reports[0]?.title||'',html:reports.map(r=>r.html).join('<hr>'),plain:reports.map(r=>r.plain).join('\n\n————\n\n')};
 if(batch)$('#pf-label').textContent='Planfix · выбрано '+reports.length+' из '+cards.length;
 // Only fold the preview. The clipboard and saved HTML keep the selected files and captions.
 area.innerHTML=current.html;area.scrollTop=0;
 for(const file of all('img,video',area)){
   const row=file.closest('p'),caption=row.nextElementSibling;
   let group=row.previousElementSibling;
   if(!group?.matches('details[data-media]')){
     group=document.createElement('details');group.dataset.media='';
     group.innerHTML='<summary>Вложения <span class="media-count"></span></summary>';
     row.before(group)
   }
   group.append(row,caption);
   $('.media-count',group).textContent=all('img,video',group).length
 }
 const media=(!images.parentElement.hidden&&images.checked)||(!videos.parentElement.hidden&&videos.checked);
 hint().textContent=$('.pf-options',pf).hidden?'':media?mediaNote:'Вложения исключены вместе с подписями.';
}
function show(b,manual=false,set=null){
 if(!pf.open){
   batch=set;selected=b;$('#pf-scope').value='all';$('#pf-scope').parentElement.hidden=!(batch?batch.some(c=>/desktop|mobile/.test(c.dataset.device))&&batch.some(c=>c.dataset.device.includes('native')):b.classList.contains('dual'));$('#pf-label').textContent='Баг '+prefix(b)+' · Предпросмотр для Planfix';
   $('#pf-images').checked=$('#pf-video').checked=true;
   render();pf.showModal();$('.pf-close',pf).focus({preventScroll:true});
   pf.scrollTop=0;$('.pf-body',pf).scrollTop=0;$('.pf-preview',pf).scrollTop=0;
 }
 if(manual){
   const area=$('.pf-preview',pf);
   hint().textContent='Буфер недоступен. Содержимое выделено. Нажмите Ctrl+C, затем вставьте в Planfix через Ctrl+V.';
   area.focus({preventScroll:true});const r=document.createRange();r.selectNodeContents(area);
   const selection=window.getSelection();selection.removeAllRanges();selection.addRange(r);
 }
}
function markCopied(btn){
 btn.classList.add('copied');setTimeout(()=>btn.classList.remove('copied'),1600)
}
async function copyBug(b,btn,payload){
 const msg=pf.open, data=payload||compose(b);
 try{
    const item=new ClipboardItem({'text/html':new Blob([data.html],{type:'text/html'}),'text/plain':new Blob([data.plain],{type:'text/plain'})});
    await navigator.clipboard.write([item]);
    markCopied(btn);
    if(msg){if(pf.open&&b===selected)hint().textContent='Скопировано. Вставьте в Planfix через Ctrl+V.'+(data.html.includes('<video')?' Проверьте, сохранился ли плеер.':'')}
    else notify('Баг '+prefix(b)+' скопирован для Planfix.'+(/<(?:img|video) /.test(data.html)?' Проверьте вложения после вставки.':''));
 }catch{if(!msg||pf.open&&b===selected)show(b,true)}
}
if(pf){
 const area=$('.pf-preview',pf);
 $('.pf-close',pf).onclick=()=>pf.close();
 pf.addEventListener('click',e=>{if(e.target===pf)pf.close()});
 pf.addEventListener('close',()=>{area.replaceChildren();current=null;batch=null});
 for(const r of all('input,select',pf))r.onchange=render;
 area.addEventListener('copy',e=>{
   const s=window.getSelection();
   if(!e.clipboardData||!s.rangeCount||!current)return;
   const range=s.getRangeAt(0);
   if(range.startContainer!==area||range.endContainer!==area||range.startOffset!==0||range.endOffset!==area.childNodes.length)return;
   e.preventDefault();e.clipboardData.setData('text/plain',current.plain);e.clipboardData.setData('text/html',current.html);
 });
 $('.send-pf',pf).onclick=e=>copyBug(selected,e.currentTarget,current);
 $('.save-pf',pf).onclick=()=>{
    const head='<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+esc(current.title)+'</title><style>body{font:16px/1.5 system-ui,sans-serif;color:#1b3444;max-width:760px;padding:1rem;margin:1em auto;overflow-wrap:anywhere}</style><body>';
    save('@@TASK@@-bug-'+(batch?'group':prefix(selected))+'.html',new Blob([head,current.html,'</body></html>'],{type:'text/html;charset=utf-8'}))
 };
}
for(const b of bugs){
 $('.copy-pf',b).onclick=e=>copyBug(b,e.currentTarget);
 $('.open-pf',b).onclick=()=>show(b);
 const share=$('.copy-url',b);
 if(/^https?:$/.test(location.protocol)&&!['localhost','127.0.0.1','[::1]'].includes(location.hostname)){
   share.hidden=false;share.onclick=async()=>{
     const link=location.origin+location.pathname+'#'+b.id;
     try{await navigator.clipboard.writeText(link);markCopied(share);notify('Ссылка скопирована')}
     catch{window.prompt('Ссылка на раздел',link)}
   };
 }
}
for(const a of all('.gallery a.png[download],.rt-proof a.png[download],dialog .dialoghead a.png')){
 const zoom=!!a.closest('dialog'), btn=document.createElement('button');
 btn.type='button';btn.className='copy-png';
 btn.setAttribute('aria-label','Скопировать изображение в буфер'+(zoom?'':' · '+a.download));
 btn.title='Скопировать изображение для вставки через Ctrl+V';
 const icon='<svg aria-hidden="true" class="ico" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><rect x="8" y="8" width="13" height="13" rx="2"></rect><path d="M15 5V4a1 1 0 00-1-1H4a1 1 0 00-1 1v10a1 1 0 001 1h1"></path></svg>';
 btn.innerHTML=icon;
 if(zoom){a.after(btn)}else{
   const row=document.createElement('span');row.className='img-actions';a.before(row);row.append(btn,a)
 }
 btn.onclick=async()=>{
    try{
       const data=Uint8Array.from(atob(a.href.split(',')[1]),c=>c.charCodeAt(0));
       let png=new Blob([data],{type:'image/png'});
       if(a.href.startsWith('data:image/jpeg')){
         const img=await createImageBitmap(new Blob([data],{type:'image/jpeg'})),canvas=document.createElement('canvas');
         canvas.width=img.width;canvas.height=img.height;canvas.getContext('2d').drawImage(img,0,0);img.close();
         png=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'))
       }
       await navigator.clipboard.write([new ClipboardItem({'image/png':png})]);
       if(zoom){btn.innerHTML='✓';setTimeout(()=>btn.innerHTML=icon,1650)}
       else notify('Скриншот скопирован. Вставьте его через Ctrl+V.');
       markCopied(btn);
    }catch{
       const tip='Откройте скриншот и выберите «Копировать изображение» в меню по правой кнопке мыши.';
       if(zoom){const p=$('p',a.closest('dialog'));p.textContent='Нажмите правой кнопкой на изображение и выберите «Копировать изображение».'}
       else notify(tip)
    }
 }
}
document.addEventListener('play',e=>{
 if(e.target.tagName==='VIDEO')for(const v of all('video'))if(v!==e.target&&!v.paused)v.pause()
},true);
window.QAtools={notify,compose,show,restoreScope:()=>current};
})();
