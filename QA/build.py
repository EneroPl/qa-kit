from qa import *
import base64
from lxml import html as H,etree as E
from copy import deepcopy
from hashlib import sha256
def file(d,name):
 p=source(d['task']).parent/'evidence'/name
 need(Path(name).name==name and p.resolve().is_relative_to((source(d['task']).parent/'evidence').resolve()),'Некорректный путь')
 return p
def screen(d,i):return i if isinstance(i,str) else f"{d['task']}-screen-{i:02d}.png"
def diff(d):
 if not d.get('comparisons'):return []
 from PIL import Image
 import numpy as np
 found=[]
 for v in d['comparisons']:
  pair=[]
  for col,box in [('ref','boxA'),('actual','boxB')]:
   with Image.open(file(d,screen(d,v[col]))) as img:
    x,y,w,z=v[box];need(min(x,y)>=0 and w>0 and z>0 and x+w<=img.width and y+z<=img.height,'Область выходит за пределы снимка')
    pair.append(np.array(img.convert('RGB'),dtype=np.int16)[y:y+z,x:x+w])
  need(pair[0].shape==pair[1].shape,'Сравнивайте области одного масштаба')
  delta=np.max(np.abs(pair[0]-pair[1]),axis=-1)
  hit=delta>24
  pos=np.argwhere(hit);rect=None
  if len(pos):
   top,left=pos.min(axis=0);bottom,right=pos.max(axis=0);rect=list(map(int,[left,top,right-left+1,bottom-top+1]))
  found.append(dict(v,total=delta.size,exact=int((delta>0).sum()),changed=int(hit.sum()),threshold=24,rect=rect,max=int(delta.max())))
 save(source(d['task']).parent/'pixel-diff.json',found)
 return found
def cls(x,k):return x.xpath('.//*[contains(concat(" ",normalize-space(@class)," ")," '+k+' ")]')[0]
def el(s):return H.fragment_fromstring(s)
def html(x):return H.tostring(x,encoding='unicode',method='html',with_tail=False).replace('viewbox=','viewBox=')
def add_media(d,parent,names,view):
 for name in names:
  v=d['evidence'][name]
  if v.get('view','all')!=view:continue
  idx=int(re.search(r'(\d+)\.',name)[1]);caption=h(v['caption']);url='@@asset/'+name+'@@'
  if name.endswith('.png'):
   if len(parent)==0 or parent[-1].get('class')!='gallery' or len(parent[-1])>=2:parent.append(el('<div class="gallery"></div>'))
   parent[-1].append(el(f'<figure><button type="button" class="picture" aria-label="Увеличить скриншот {idx}"><img alt="{caption}" src="{url}"></button><figcaption><span class="shottext"><b>Скриншот {idx}.</b> {caption}</span><a class="png" href="{url}" download="{name}" title="Скачать PNG">PNG</a></figcaption></figure>'))
  else:
   parent.append(el(f'<figure class="film qa-clip" id="video{idx}"><video controls playsinline preload="metadata" src="{url}"></video><figcaption><span><b>Видео {idx}.</b> {caption}</span><a class="save" href="{url}" download="{name}">MP4</a></figcaption></figure>'))
def controls(d,template):
 s=text(T/template)
 if use_tracker(d):return s
 # Only adjust shipped strings, never rewrite task text.
 return (s.replace(' для Planfix','').replace('В Planfix · ','Копировать · ')
          .replace('Planfix · выбрано','Выбрано').replace('в Planfix через Ctrl+V','через Ctrl+V'))

def issue(d,r):
 """Use one card layout for new data and imported evidence."""
 b=el(controls(d,'bug.html'))
 dual={'web','app'}<=set(r['variants'])
 old=el(r['layout']) if r.get('layout') else None
 if dual:b.set('class',b.get('class')+' dual')
 if r.get('incidental'):b.set('class',b.get('class')+' incidental')
 devices={'pc':'desktop','mobile':'mobile','a14':'native android14','a16':'native android16'}
 b.set('id',r['anchor']);b.set('data-code',r['id'])
 b.set('data-device',' '.join(devices[p] for p in r['platforms']))
 b.set('data-num',r['id'].split('-')[-1].lstrip('0').zfill(2))
 title=cls(b,'bug-title');title.find('.//h3').text=r['title']+' '
 cls(title,'side').text={'front':'(фронт)','back':'(бек)'}.get(r.get('side'),'')
 cls(title,'severity').text=r['severity']
 priority=cls(title,'priority11');priority.text=r['priority'];priority.set('class','priority11 '+r['priority'])
 main=cls(b,'main11');env=cls(main,'environment');body=cls(main,'evidence-note')
 main.remove(body)
 if old is not None:
  for row in cls(old,'environment').xpath('./ul/li'):env.find('ul').append(row)
  for a in old.xpath('.//a[@class="watch"]'):cls(b,'tools').insert(0,a)
 else:
  for label,value in r.get('environment',{'Ветка':d.get('branch')}).items():
   if not value or value=='Не подтверждена':continue
   li=el(f'<li><b>{h(label)}</b> <span>{h(value)}</span></li>')
   group=r.get('envPlatforms',{}).get(label)
   if group in ('web','app'):li.set('data-for',group)
   env.find('ul').append(li)
 cls(env,'env-summary').text=r['summary']
 if dual:
  b.set('data-web-summary',r.get('webSummary','Воспроизвелось в браузере.'))
  b.set('data-app-summary',r.get('appSummary','Воспроизвелось в приложении.'))
 for view in (('web','app','all') if dual else ('all',)):
  v=r['variants'][view]
  # The joint version is used only when copying both platforms to Planfix.
  combined=dual and view=='all'
  if combined:
   panel=el('<template class="pf-source"></template>');main.append(panel)
   for item in body.xpath('.//*[@class="steps" or @class="compare" or @class="findings"]'):panel.append(deepcopy(item))
  else:
   panel=deepcopy(body)
   if dual:panel.set('class','device-body');panel.set('data-view',view)
   main.insert(main.index(env),panel)
   observed=cls(panel,'observed')
   if old is None:
    cls(observed,'owner').text=r.get('owner','')
    panel.remove(observed)
    add_media(d,panel,r.get('attachments',[]),view)
    panel.append(observed)
   else:
    # Retain annotated recordings, original captions and source links.
    area=old.xpath('./div[@data-view="'+view+'"]')[0] if dual else old
    observed.clear();observed.set('class','observed')
    for field in ('findings','owner'):observed.append(cls(area,field))
    for item in list(cls(area,'compare').itersiblings()):
     if item.tag!='textarea':observed.addprevious(item)
  for st in v['steps']:E.SubElement(cls(panel,'steps'),'li').text=st
  for field in ('actual','expected'):cls(panel,field).find('p').text=v[field]
  panel.xpath('.//dt[.="Проверено"]/following-sibling::dd')[0].text=v['reproduced']
 return b

def report_folder(d):
 parent=ROOT/'Отчёты'
 prefix=code(d['task'])+' — '
 # The task key is stable even if the display title is edited later.
 existing=[f for f in parent.glob(prefix+'*') if f.is_dir()]
 need(len(existing)<=1,'Несколько папок отчёта для '+d['task'])
 if existing:
  need(existing[0].resolve().parent==parent.resolve(),'Папка отчёта вне каталога Отчёты')
  return existing[0]
 title=re.sub(r'[<>:"/\\|?*\x00-\x1f]+',' ',d['title'])
 title=' '.join(title.split())[:90].strip(' .')
 return parent/(prefix+(title or 'Проверка'))

def target(d,ver,out):
 return Path(out) if out else report_folder(d)

def current_version(d,out=None):
 pattern=re.compile(re.escape(d['task'])+r'-Report-v([1-9]\d*)\.html')
 folder=report_folder(d)
 versions=[int(m[1]) for f in folder.glob('*.html') if f.is_file() and (m:=pattern.fullmatch(f.name))]
 if not versions and out:
  versions=[int(m[1]) for f in Path(out).glob('*.html') if f.is_file() and (m:=pattern.fullmatch(f.name))]
 return max(versions,default=0)

def publish_current(d,requested=None,out=None,retest=None):
 """A completed task retest has one stable ID, even after multiple edits."""
 active=current_version(d,out)
 ver=active or 1
 if retest is not None:
  need(active and not out,'Для ретеста нужен предыдущий отчёт в папке задачи')
  code(retest)
  state=source(d['task']).parent/'report-runs.json'
  runs=read(state) if state.exists() else {}
  if retest in runs:
   need(runs[retest]==active,'Нельзя перезаписать прошлый ретест')
  else:
   ver=active+1
 need(requested is None or requested==ver,'Сборка обновляет текущий отчёт. Для завершённого повторного тестирования укажите --retest и ID прогона.')
 result=publish(d,ver,out)
 if retest is not None and retest not in runs:
  runs[retest]=ver
  save(state,runs)
 return result

def report_name(d,ver):
 return f"{d['task']}-Report-v{ver}.html"

def result_for(d,current=None):
 if current is None:
  for f in sorted((BANK/'runs').glob('*/run.json'),reverse=True):
   item=read(f)
   if item.get('tasks')==[d['task']] and item.get('commit') and item['commit']==d.get('frontend') and not item.get('changes',False):
    current=item
    break
 if not current or not current.get('commit') or current.get('changes'):return None
 if d.get('frontend') and current['commit']!=d['frontend']:return None
 return {k:current[k] for k in ('time','status','passed','total','failed','commit') if k in current}

def digest(path):
 with path.open('rb') as inp:return hashlib.file_digest(inp,'sha256').hexdigest() if hasattr(hashlib,'file_digest') else sha256(inp.read()).hexdigest()

def fingerprint(d,ver,run):
 # Content hashes also catch changes made outside the registry.
 files=[ROOT/f for f in ('qa.py','build.py','compact.py','history.py')]
 files.extend(T/f for f in ('full.html','bug.html','report-tools.html','theme.css','v11.css','player.js','actions.js','v11.js','imported.js','imported.css'))
 for name,meta in d['evidence'].items():
  need(digest(file(d,name))==meta['sha256'],'Изменено вложение '+name)
 return sha256(inline([ver,d,run,[digest(path) for path in files]]).encode()).hexdigest()

def inspect_report(d,blob):
 doc=H.fromstring(blob,parser=H.HTMLParser(encoding='utf8',huge_tree=True))
 ids=doc.xpath('//@id');known=set(ids)
 need(len(ids)==len(known),'Повторный id')
 need(len(doc.xpath('//h1'))==1 and 'qa' in known and 'overview' in known,'Нет заголовка или итогов QA')
 need(not doc.xpath('//*[@src and not(starts-with(@src,"data:")) and @src!=""]'),'Внешний ресурс')
 for href in doc.xpath('//a[starts-with(@href,"#")]/@href'):
  need(href[1:] in known,'Ссылка ведёт в пустоту '+href)
 for tab in doc.xpath('//*[@role="tab"]'):
  need(tab.get('aria-controls') in known,'Нет содержимого вкладки')
 for a in doc.xpath('//figure//a[@download]'):
  name=a.get('download')
  need(name in d['evidence'],'Неизвестное вложение '+name)
  uri=a.get('href','')
  if a.get('data-media-link')=='local':
   uri=a.xpath('ancestor::figure[1]//*[@src and (self::img or self::video)]/@src')[0]
  need(uri.startswith('data:'+d['evidence'][name]['mime']+';base64,'),'Неверный формат '+name)
  raw=base64.b64decode(uri.split(',',1)[1],validate=True)
  need(sha256(raw).hexdigest()==d['evidence'][name]['sha256'],'Повреждено вложение '+name)
 downloads=set(doc.xpath('//figure//a/@download'))
 controls={n for group in d.get('controlMedia',[]) for n in group['files']}
 need(controls<=downloads,'В отчёте отсутствует контрольное вложение')
 book=json.loads(doc.get_element_by_id('registry').text)
 need(book['platforms']==d['platforms'],'Платформы в отчёте изменились')
 if d['checks']:
  need(doc.xpath('//table/thead/tr/th/@data-platform')==list(d['platforms']),'Проверьте платформы в таблице')
 need(book['checks']==d['checks'] and book['retests']==d['retests'] and book['cases']==list(cases(d)),'Сценарии или история изменились')
 for row in d['issues']:
  bug=doc.get_element_by_id(row['anchor'])
  need(sorted(bug.xpath('.//figure//a/@download'))==sorted(row.get('attachments',[])),'Состав вложений не совпадает '+row['id'])
  need(bool(bug.xpath('.//div[@class="platform-tabs"]'))==({'web','app'}<=set(row['variants'])),'Проверьте вкладки')
 for pair in d['comparisons']:
  for k in ['ref','actual']:need('shot-'+str(pair[k]) in known,'Нет снимка для сравнения')
 need(not re.search(rb'@@(content|index|asset/|player|theme|actions)@?',blob),'Шаблон не заполнен')
 return len(doc.xpath('//figure//a[@download]'))

def cache_file(d,ver,fn):
 suffix=sha256(str(fn.resolve()).casefold().encode()).hexdigest()[:12]
 return source(d['task']).parent/f'.report-v{ver}-{suffix}.json'

def publish(d,ver,out,current=None):
 """One HTML artifact. Browser tests belong to template maintenance only."""
 from compact import page_compact
 need(ver>0,'Некорректная версия')
 fn=target(d,ver,out)/report_name(d,ver)
 run=result_for(d,current)
 key=fingerprint(d,ver,run)
 cache=cache_file(d,ver,fn)
 if fn.is_file() and cache.is_file():
  try:old=read(cache)
  except (ValueError,OSError):old={}
  if old.get('key')==key and old.get('html')==digest(fn):
   print('Без изменений',fn);return fn
 result=page_compact(d,ver,diff(d),run)
 blob=result.encode('utf8')
 count=inspect_report(d,blob)
 # Do not replace a good report until every structural check passes.
 fn.parent.mkdir(parents=True,exist_ok=True)
 tmp=fn.with_suffix('.html.tmp')
 try:
  tmp.write_bytes(blob);os.replace(tmp,fn)
 finally:
  if tmp.is_file():tmp.unlink()
 save(cache,dict(key=key,html=sha256(blob).hexdigest()))
 print(fn,len(blob),'bytes ·',count,'files')
 return fn

def verify(d,ver,out):
 if ver is None:ver=current_version(d,out)
 need(ver>0,'Нет опубликованного отчёта')
 fn=target(d,ver,out)/report_name(d,ver)
 blob=fn.read_bytes()
 count=inspect_report(d,blob)
 checkfile=cache_file(d,ver,fn)
 if checkfile.exists():
  meta=read(checkfile)
  need(meta['key']==fingerprint(d,ver,result_for(d)) and meta['html']==sha256(blob).hexdigest(),'Сборка устарела. Выполните build.')
 print('Проверено',fn,count,'files')
