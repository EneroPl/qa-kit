// Synthetic fixtures only. No account, server, user records or real report.
const fs=require('node:fs')
const {chromium}=require(process.env.QA_PLAYWRIGHT||'playwright')
const assert=require('node:assert/strict'),path=require('node:path')

async function inputExercise(browser) {
 const rows=[]
 // Only the form and the intercepted server see the selected fault.
 for(const fault of ['clean','wrong-target','blur','silent','payload','response','read','reload','arrows','clean-arrows']) {
  const ctx=await browser.newContext({serviceWorkers:'block'})
  try {
   let stored='3',written=null,response=null,reads=0
   await ctx.route('**/*',async route=>{
    const request=route.request(),url=new URL(request.url())
    if(url.origin!=='https://exercise.invalid')return route.abort()
    if(url.pathname==='/value'){
     if(request.method()==='POST'){
      written=request.postData()
      response=fault==='response'?'error':'ok'
      if(response==='ok')stored=written
      return route.fulfill({status:response==='ok'?200:409,body:response})
     }
     reads++
     return route.fulfill({body:(fault==='read'&&reads===2 || fault==='reload'&&reads===3)?'3':stored})
    }
    if(url.pathname!=='/')return route.abort()
    await route.fulfill({contentType:'text/html',body:`<input id="a" name="rules.small" value="3">
     <input id="b" name="rules.large" value="3"><button>Save</button><output></output>
     <script>
     const fault=${JSON.stringify(fault)},field=document.getElementById('b')
     let draft,arrow=false
     fetch('/value').then(r=>r.text()).then(v=>{field.value=v;document.body.dataset.ready='1'})
     field.onkeydown=e=>{
      if(e.key==='ArrowUp'){
       e.preventDefault();arrow=true;field.value=Number(field.value)+1
      }
     }
     field.onblur=()=>{draft=field.value;if(fault==='blur')field.value='3'}
     document.querySelector('button').onclick=async()=>{
      field.value=draft||'3'
      if(fault!=='silent')await fetch('/value',{method:'POST',body:fault==='payload'||(fault==='arrows'&&arrow)?'3':field.value})
      document.querySelector('output').textContent=await (await fetch('/value')).text()
     }
     </script>`})
   })
   const page=await ctx.newPage()
   await page.goto('https://exercise.invalid/')
   await page.waitForSelector('body[data-ready]')
   const el=page.locator(fault==='wrong-target'?'#a':'#b')
   const target=await el.getAttribute('name'), stages={before:await el.inputValue()}
   const via=fault.endsWith('arrows')?'arrows':'typing'
   if(via==='typing'){
    await el.fill('')
    await el.pressSequentially('5')
   }else{
    await el.press('ArrowUp');await el.press('ArrowUp')
   }
   stages.input=await el.inputValue()
   await el.blur()
   stages.blur=await el.inputValue()
   await page.locator('button').click()
   await page.waitForSelector('output:not(:empty)')
   stages.close=await el.inputValue()
   if(written!==null)Object.assign(stages,{request:written,response})
   stages.read=await page.locator('output').textContent()
   await page.reload()
   await page.waitForSelector('body[data-ready]')
   stages.reload=await page.locator('#b').inputValue()
   rows.push({target,via,stages})
  } finally {await ctx.close()}
 }
 return rows
}
async function displayExercise(browser) {
 const batches=[]
 for (const fault of ['clean','caption','plural','summary','total','deadline','counter']) {
  const page=await browser.newPage({serviceWorkers:'block'})
  try {
   await page.route('**/*',r=>r.abort())
   await page.setContent(`<select><option>week</option><option>year</option></select>
    <input type=number name="repeat.period" value="1"><button>+</button>
    <aside></aside><output></output><p></p><time></time><b></b>
    <script>
     const fault=${JSON.stringify(fault)}, input=document.querySelector('input')
     function render(){
      const n=Number(input.value), shown=fault==='caption'?1:n
      const suffix=fault==='plural'||shown<5?'года':'лет'
      document.querySelector('aside').textContent='Повторяется '+(shown===1?'каждый год':'раз в '+shown+' '+suffix)+' 15 апреля'
      document.querySelector('output').textContent=(n===1||fault==='summary'?'Каждый год':'Раз в '+n+(n<5?' года':' лет'))+', 15 апреля'
      document.querySelector('p').textContent=((fault==='total'?1:n)*75)+' ₽'
      document.querySelector('time').textContent=(10+(fault==='deadline'?1:n))+' мая'
      document.querySelector('b').textContent=String(fault==='counter'?1:n)
     }
     document.querySelector('select').onchange=render
     document.querySelector('button').onclick=()=>{input.stepUp();render()}
    </script>`)
   await page.selectOption('select','year')
   const samples=[]
   for(let n=1;n<=5;n++){
    if(n>1)await page.click('button')
    if(n===4)continue
    samples.push(await page.evaluate(()=>{
     const read=selector=>document.querySelector(selector).textContent
     const field=document.querySelector('input')
     return {display:{target:field.name,variant:document.querySelector('select').value,value:field.value},
       hint:read('aside'),summary:read('output'),total:read('p'),deadline:read('time'),counter:read('b')}
    }))
   }
   batches.push(samples)
  }finally{await page.close()}
 }
 return batches
}
;(async()=>{
 const examples=JSON.parse(fs.readFileSync(0,'utf8'))
 const files=Object.keys(examples)
 assert(files.length,'Pass one or more synthetic examples for the template')
 const browser=await chromium.launch({channel:process.env.QA_BROWSER||'chrome'})
 try {
 if(process.argv.includes('--displays')){
  console.log(JSON.stringify(await displayExercise(browser)))
  return
 }
 if(process.argv.includes('--inputs')){
  console.log(JSON.stringify(await inputExercise(browser)))
  return
 }
 for(const file of files){
  const ctx=await browser.newContext({viewport:{width:1280,height:900}})
  const p=await ctx.newPage(),failures=[]
  p.on('pageerror',e=>failures.push(e.message))
  p.on('request',r=>{if(/^http/.test(r.url()))failures.push('network request')})
  // Use a disposable training example, never the user's published report.
  const example=examples[file]
  await p.setContent(example,{waitUntil:'domcontentloaded'})
  if(path.basename(file)==='index.html'){
    const regression=await p.evaluate(()=>{
      const select=document.querySelector('#plat'),task=document.querySelector('#task')
      const initial=Array.from(select.options,x=>x.value)
      select.value='mobile';task.value='PC';task.dispatchEvent(new Event('input',{bubbles:true}))
      return {initial,hidden:select.hidden,remaining:Array.from(select.options,x=>x.value),rows:document.querySelectorAll('.answers').length,
              linked:document.querySelector('#list').textContent.includes('Критерий PC-C-01')}
    })
    assert.deepEqual(regression,{initial:['','pc','mobile'],hidden:true,remaining:['','pc'],rows:2,linked:true})
    assert.deepEqual(failures,[])
    await ctx.close()
    console.log('Regression platform filter and related IDs ok')
    continue
  }
  const stats=await p.evaluate(async()=>{
    const one=(s,r=document)=>r.querySelector(s),all=(s,r=document)=>[...r.querySelectorAll(s)]
    const cards=all('.bug'), problems=[]
    const check=(ok,msg)=>{if(!ok)problems.push(msg)}
    check(window.QAtools,'Missing JS')
    check(one('#overview'),'QA')
    const db=JSON.parse(one('#registry').textContent)
    const tick=()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))
    const expand=async group=>{
      check(group?.matches('details[data-media]:not([open])'),'media initially folded')
      one('summary',group).click()
      await tick()
      check(group.open,'media expanded')
    }
    check(!one('main details[data-media][open]'),'default media visibility')
    for(const img of all('main img,main canvas'))check(img.closest('details[data-media]'),'missing disclosure')
    if(db.retests.length){
      const card=one('#b1'),pill=one('.rt-link',card)
      check(card.classList.contains('closed')&&pill.offsetWidth,'status on closed card')
      check(one('.pass',pill)?.textContent.includes('ПК')&&one('.fail',pill)?.textContent.includes('Android 14'),'device statuses')
      check(one('#b2 .rt-badge.clock')?.textContent==='Без ретеста','unverified issue')
      pill.click()
      check(!card.classList.contains('closed')&&one('[role=tab][aria-selected=true]',card).dataset.view==='history','jump to retest')
      const panel=one('.records11',card)
      check(all(':scope > .rt-row',panel).length===2&&!one('.rt-initial',panel).open,'latest rows')
      const group=one('details[data-media]',panel)
      check(!one('img',group).hasAttribute('src'),'evidence loaded before expansion')
      await expand(group)
      const img=one('.picture img',group)
      await img.decode()
      check(img.offsetWidth&&one('a[download]',group).href===img.src&&one('.copy-png',group),'retest attachment')
      one('.picture',group).click()
      check(one('#viewer').open&&one('#viewer .png').download===one('a[download]',group).download,'retest viewer')
      one('#viewer .close-photo').click()
      one('summary',group).click()
      check(!group.open,'close proof')
      one('.fold',card).click()
    }
    if(cards.length)one('#fold-all').click()
    if(db.task==='PC'){
      check(one('#platform-filter').parentElement.hidden,'single client filter')
      check(all('thead th[data-platform]').map(t=>t.dataset.platform).join()==='pc','pc-only')
      check(!document.body.innerText.includes('Planfix')&&!document.body.innerText.includes('Не подтверждена'),'unavailable data')
    }
    if(db.task==='999002')check(all('thead th[data-platform]').length===4&&one('.copy-pf').textContent.includes('Planfix'),'full scope')
    const select=(selector,val)=>{const el=one(selector);el.value=val;el.dispatchEvent(new Event('change'))}
    if(db.checks.length){
      const filters=all('#state-filter option').map(t=>t.value)
      const rows=all('.check-sheet tbody')
      check(rows.length===db.checks.length,'check rows')
      for(const opt of all('#platform-filter option')){
        select('#platform-filter',opt.value)
        for(const state of filters){
          select('#state-filter',state)
          const keys=opt.value?[opt.value]:Object.keys(db.platforms)
          const shouldSee=db.checks.map(c=>!state||keys.some(k=>(c.cells?.[k]?.status||'unknown')===state))
          check(rows.every((tr,i)=>tr.hidden!==shouldSee[i]),'filters '+opt.value+'/'+state)
          check(one('.no-cases').hidden===shouldSee.some(Boolean),'empty results')
          check(all('td[data-state]:not([hidden])',rows[0]).length===keys.length,'columns')
        }
      }
      select('#platform-filter','');select('#state-filter','')
      const toggle=one('button',rows[0]);toggle.click()
      check(one('tr+tr',rows[0]).innerText.includes(db.checks[0].expected),'expanded details')
      toggle.click()
    }
    check(!one('#media,.album,.zip-all,.zip-one,.zip-view,.print,.full-md,.card-files'),'removed controls')
    const rowWithProof=one('.case-details .picture')?.closest('tbody')
    const photos=rowWithProof?all('.picture',rowWithProof):[]
    if(rowWithProof){
      one('.scenario button',rowWithProof).click()
      const group=photos[0].closest('details')
      await expand(group)
      check(photos[0].getClientRects().length,'inline media')
    }
    if(photos.length>1){
      photos[0].click();one('[data-move="1"]').click()
      check(one('#viewer').open&&one('#viewer .png').download===one('a.png',photos[1].closest('figure')).download,'viewer navigation')
      one('#viewer .preview img').click()
      check(one('#viewer .preview').classList.contains('zoom'),'zoom')
      one('#viewer .close-photo').click()
    }

    if(rowWithProof){
      photos[0].closest('details').open=false
      one('.scenario button',rowWithProof).click()
    }
    for(const link of all('.shared-file')){
      link.click()
      await new Promise(r=>requestAnimationFrame(r))
      check(one(link.hash)?.offsetWidth&&one(link.hash).closest('details').open,'hidden proof '+link.hash)
    }
    let options=0,features=0
    for(const b of cards){
      one('.open-pf',b).click()
      const scope=one('#pf-scope')
      check(scope.value==='all','scope')
      for(const mode of b.classList.contains('dual')?['all','web','app']:['all']){
        scope.value=mode
        const group=mode==='all'?one('.main11',b):one('.device-body[data-view="'+mode+'"]',b)
        for(const image of [true,false])for(const movie of [true,false]){
          one('#pf-images').checked=image;one('#pf-video').checked=movie
          scope.dispatchEvent(new Event('change'))
          const {plain,html}=QAtools.restoreScope()
          const shots=image?all('a.png[download]',group).length:0
          const videos=movie?all('a.save[download]',group).length:0
          check(one('#pf-images').parentElement.hidden===!one('a.png[download]',group),'image control '+b.id)
          check(one('#pf-video').parentElement.hidden===!one('a.save[download]',group),'video control '+b.id)
          check(all('.pf-preview img').length===shots&&all('.pf-preview video').length===videos,'media '+b.id)
          check(all('.pf-preview details[data-media]:not([open]) img').length===shots&&!html.includes('<details'),'preview only '+b.id)
          check(!/[(](фронт|бек|бэк)[)]/i.test(plain.split('\n')[0])&&!/color:(?!#000)/.test(html),'format '+b.id)
          check((shots||!plain.includes('Скриншот '))&&(videos||!plain.includes('Видео ')),'captions '+b.id)
          check(plain.includes('Фактический результат')&&plain.includes('Ожидаемый результат')&&plain.includes('Воспроизведение'),'fields '+b.id)
          options++
        }
      }
      one('.pf-close').click()
      for(const tab of all('[role=tab]',b)){
        tab.click()
        check(all('[role=tabpanel]:not([hidden])',b).length===1&&document.getElementById(tab.getAttribute('aria-controls')).getClientRects().length,'tab '+b.id)
        features++
        for(const pair of all('.pair11',b)){
          if(tab.dataset.view!=='pixels')continue
          await expand(one('details[data-media]',pair))
          for(let i=0;i<70&&pair.dataset.ready==='loading';i++)await new Promise(r=>setTimeout(r,40))
          const data=JSON.parse(one('#registry').textContent)
          check(Number(one('.score11',pair).dataset.count)===data.comparisons[+pair.dataset.compare].changed,'diff '+b.id)
        }
      }
      one('[role=tab]',b).click()
    }
    for(const link of all('.shot-refs a[href^="#shot-"]')){
      link.click();await tick()
      const target=one(link.hash)
      check(target.closest('details[data-media]').open&&target.offsetWidth,'jump to hidden shot')
    }
    for(const fold of all('main details[data-media]'))fold.open=true
    await tick()
    for(const a of all('figure a[download],.rt-proof a[download]'))check(a.href.startsWith('data:'),'download '+a.download)
    for(const img of all('main figure img[src]')){img.loading='eager';await img.decode();check(img.naturalWidth===+img.getAttribute('width'),'image width')}
    let clip=''
    Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>{clip=text}}})
    for(const q of all('article.question')){
      one('.plain-question',q).click()
      check(clip===all('h3,p',q).map(n=>n.innerText.trim()).filter(Boolean).join('\n\n'),'plain')
    }
    return {bugs:cards.length,options,features,problems}
  })
  assert.deepEqual(stats.problems,[])
  for(const width of [360,375,412,768,1001,1366]){
   await p.setViewportSize({width,height:850})
   const bad=await p.evaluate(()=>{
    const faults=[]
    function checkGallery(scope){
     for(const grid of scope.querySelectorAll('.gallery')){
      if(grid.children.length<2||!grid.offsetWidth)continue
      const [a,b,c]=[...grid.children].map(f=>f.getBoundingClientRect())
      if(innerWidth>=768&&(Math.abs(a.top-b.top)>1||a.right>b.left))faults.push('pair '+grid.parentElement.id)
      if(c&&innerWidth>=1300&&Math.abs(c.top-a.top)>1)faults.push('trio')
      if(innerWidth<=412&&b.top<a.bottom)faults.push('narrow gallery')
      for(const el of grid.querySelectorAll('img,figcaption')){
        const box=el.getBoundingClientRect(),parent=el.closest('figure').getBoundingClientRect()
        if(box.left<parent.left-1||box.right>parent.right+1)faults.push('image overflow')
      }
     }
    }
    for(let i=0;i<2;i++){
     document.querySelector('.night').click()
     if(document.documentElement.scrollWidth>innerWidth)faults.push('page')
     const overview=document.querySelector('#overview')
     if(!overview?.offsetWidth || overview.closest('details') || document.querySelector('.outcome')?.closest('details'))faults.push('summary hidden')
     for(const link of document.querySelectorAll('.task-meta a,.report-info a')){
       const box=link.getBoundingClientRect()
       if(!box.width||box.right>innerWidth+1||link.protocol!=='https:')faults.push('reference '+link.textContent)
     }
     for(const elem of document.querySelectorAll('.scenario button')){
       if(elem.getAttribute('aria-expanded')==='true')elem.click()
       elem.click()
       if(document.documentElement.scrollWidth>innerWidth)faults.push('expanded '+elem.textContent.slice(0,28))
       checkGallery(elem.closest('tbody'));elem.click()
     }
     for(const card of document.querySelectorAll('.bug')){
      for(const tab of card.querySelectorAll('[role=tab]')){
       tab.click()
       if(document.documentElement.scrollWidth>innerWidth)faults.push(card.id+' '+tab.dataset.view)
       checkGallery(card)
       for(const f of card.querySelectorAll('figure')){
        const caption=f.querySelector('figcaption'),media=f.querySelector('button.picture,video')
        if(caption&&media&&media.getClientRects().length&&media.getBoundingClientRect().bottom>caption.getBoundingClientRect().top+1)faults.push(f.id+' overlap')
       }
      }
      card.querySelector('[role=tab]').click()
     }
    }
    return [...new Set(faults)]
   })
   assert.deepEqual(bad,[],String(width)+'px '+bad.join())
  }
  assert.deepEqual(failures,[])
  console.log(path.basename(file),stats.bugs,'cards',stats.options,'Planfix',stats.features,'tabs','ok')
  await ctx.close()
 }
 }finally{await browser.close()}
})().catch(err=>{console.error(err.stack?.slice(0,850));process.exitCode=1})
