"""Read-only HTML component helpers for synthetic template tests. No export command."""
from qa import *
from html import escape as h
import base64,datetime as dt
from lxml import html as H,etree as E
from copy import deepcopy
from hashlib import sha256
T = ROOT/'templates'
def text(path):return path.read_text('utf8')
def inline(value):
 return json.dumps(value,ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c').replace('>',r'\u003e').replace('&',r'\u0026')
def file(d,name):
 need(Path(name).name==name,'Неизвестное вложение теста')
 return Path(d['fixtureDir'])/name
def use_tracker(d):
 return bool(d.get('planfix')) and not d.get('noPlanfix',False)

def cases(d):
 def make(k,title,pre,acts,expected,quick,platforms,kind):
  return dict(id=k,task=d['task'],taskTitle=d['title'],release=d['release'],title=title,pre=pre,actions=acts,expected=expected,smoke=quick,platforms=platforms,kind=kind,planfix=d['planfix'] if use_tracker(d) else '')
 for x in d['checks']:
  cells=x.get('cells',{})
  targets=[p for p in d['platforms'] if cells.get(p,{}).get('status')!='na'
           and (d.get('platformMode')!='auto' or p in cells or not cells)]
  yield make(d['task']+'-'+x['id'],x['name'],' '.join(s for s in (x.get('role'),x.get('precondition')) if s),x['actions'],x['expected'],x.get('smoke',False),targets,'Требование')
 for x in d['issues']:
  v=x['variants']['all']
  kind='Техническое замечание' if x.get('technical') else 'Попутно' if x.get('incidental') else 'Дефект'
  r=make(x['id'],x['title'],x['summary'],'\n'.join(str(i)+'. '+s for i,s in enumerate(v['steps'],1)),v['expected'],x['priority'] in ('P0','P1','P2'),x['platforms'],kind)
  r['variants']=x['variants'];yield r
def screen(d,i):return i if isinstance(i,str) else f"{d['task']}-screen-{i:02d}.png"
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
