(()=>{

'use strict';

const $=(s,p=document)=>p.querySelector(s), all=(s,p=document)=>Array.from(p.querySelectorAll(s));

const dlg=$('#viewer');
const links=all('nav .group');
let current=null,pending=false;
function update(){
 if(pending)return;
 pending=true;
 requestAnimationFrame(()=>{
  pending=false;
  let selected=links[0];
  const line=$('header').offsetHeight+40;
  for(const link of links){
   const target=document.getElementById(link.hash.slice(1));
   if(target&&target.getBoundingClientRect().top<=line)selected=link;
  }
  if(scrollY>0&&innerHeight+scrollY>=document.documentElement.scrollHeight-3)selected=links.at(-1);
  if(!selected||current===selected)return;
  current=selected;
  links.forEach(a=>{a.classList.toggle('active',a===selected);if(a===selected)a.setAttribute('aria-current','location');else a.removeAttribute('aria-current')});
  const nav=selected.parentElement;
  if(selected.offsetLeft<nav.scrollLeft||selected.offsetLeft+selected.offsetWidth>nav.scrollLeft+nav.clientWidth)
   nav.scrollLeft=selected.offsetLeft-(nav.clientWidth-selected.offsetWidth)/2;
 })
}
window.addEventListener('scroll',update,{passive:true});
window.addEventListener('resize',update);

window.addEventListener('hashchange',update);
let photos=[],photo=0;
function showPhoto(index){
 photo=(index+photos.length)%photos.length;
 const fig=photos[photo].closest('figure,.rt-proof'),file=$('a.png',fig),save=$('a.png',dlg);
 const box=$('.preview',dlg);
 box.classList.remove('zoom');const img=$('img',photos[photo]).cloneNode();img.loading='eager';box.replaceChildren(img);
 box.scrollTop=box.scrollLeft=0;
 save.href=file.href;save.download=file.download;save.title=file.title;save.setAttribute('aria-label',file.title);
 save.lastChild.textContent=file.textContent.trim()==='JPG'?' JPG':' PNG';
 $('.photo-index',dlg).textContent=(photo+1)+' / '+photos.length;
 $('p',dlg).textContent=$('.shottext',fig).textContent;
 all('[data-move]',dlg).forEach(b=>b.disabled=photos.length<2);
}
for(const b of all('.picture'))b.addEventListener('click',()=>{
 photos=all('.picture',b.closest('details[data-media],.case-details,.more-proofs,.device-body,article')||document);
 showPhoto(photos.indexOf(b));dlg.showModal();dlg.scrollTop=0
});
const preview=$('.preview',dlg);
preview.title='Нажмите для изменения масштаба';
preview.onclick=e=>{
 if(e.target.tagName!=='IMG')return;
 const rect=e.target.getBoundingClientRect(),x=(e.clientX-rect.x)/rect.width,y=(e.clientY-rect.y)/rect.height;
 if(preview.classList.toggle('zoom')){
  preview.scrollLeft=x*preview.scrollWidth-preview.clientWidth/2;
  preview.scrollTop=y*preview.scrollHeight-preview.clientHeight/2;
 }
};
dlg.addEventListener('close',()=>{preview.replaceChildren();$('a.png',dlg).removeAttribute('href')});
$('.close-photo',dlg).onclick=()=>dlg.close();
all('[data-move]',dlg).forEach(b=>b.onclick=()=>showPhoto(photo+Number(b.dataset.move)));
dlg.addEventListener('click',e=>{if(e.target===dlg)dlg.close()});
dlg.onkeydown=e=>{
 if(['ArrowRight','ArrowLeft'].includes(e.key)&&!preview.classList.contains('zoom')){
  e.preventDefault();showPhoto(photo+(e.key==='ArrowRight'?1:-1));
 }else if(e.target===preview&&['Enter',' '].includes(e.key)){e.preventDefault();$('img',preview).click()}
};

window.addEventListener('load',()=>{let target=document.getElementById(location.hash.slice(1));if(target)target.scrollIntoView();update()});

update()

})();

