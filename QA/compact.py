"""Compact report UI. Historical builds still use their own rendering path."""
from build import *

def clean_text(s):return ' '.join(s.split())
def num(row):return str(int(row['id'].split('-')[-1])).zfill(2)
def coverage(d,r):
 part=el('<div class="scoped-grid"></div>')
 if any(t['bug']==r['id'] for t in d['retests']):
  E.SubElement(part,'h4').text='Первичная проверка · '+human_date(d.get('initialDate') or d['date'])
 part.append(el('<div class="m-head"><span>Окружение</span><span>Баг</span><span>Наблюдение</span></div>'))
 rows=r.get('observations',{})
 for key,label in d['platforms'].items():
  note=rows.get(key,{})
  state=note.get('state','fail' if key in r['platforms'] else 'unknown')
  status={'fail':'Воспроизвёлся','pass':'Не воспроизвёлся','unknown':'Нет данных','na':'Неприменимо','blocked':'Заблокировано'}[state]
  item=el('<div class="m-item"><b>'+h(label)+'</b><span class="m-state '+state+'">'+status+'</span><div></div></div>')
  line=item[-1];line.text=note.get('fact','')
  if not line.text and state=='fail':
   v=r['variants'].get('web' if key in ('pc','mobile') else 'app',r['variants']['all'])
   line.text=v['reproduced']
  if not line.text and state=='unknown':line.text='Отдельной проверки этого бага нет.'
  if note.get('shots'):
   links=el('<div class="shot-refs"></div>')
   for n in note['shots']:links.append(el(f'<a href="#shot-{int(n)}">Снимок {int(n)}</a>'))
   line.append(links)
  part.append(item)
 return part

def media_summary(label,count):
 summary=el('<summary></summary>')
 summary.append(icon('photo'))
 E.SubElement(summary,'span').text=label
 E.SubElement(summary,'span',{'class':'media-count'}).text=str(count)
 summary.append(icon('down'))
 return summary

def media_fold(label,count):
 block=el('<details data-media=""></details>')
 block.append(media_summary(label,count))
 return block

def media_label(images,videos):
 if images and videos:return 'Скриншоты и видео'
 if videos:return 'Видео'
 return 'Скриншот' if images==1 else 'Скриншоты'

def fold_media(root):
 # Preserve the order of consecutive galleries and the preceding image pair used by imported overlays.
 def media(node):
  return node is not None and bool({'gallery','film','diff'} & set(node.get('class','').split()))
 def counts(group):
  images=len(group.xpath('.//button[contains(@class,"picture")]'))
  videos=len(group.xpath('.//figure[contains(@class,"film")]'))
  return images,videos
 for part in root.xpath('.//details[@class="more-proofs"]'):
  part.set('data-media','')
  part.replace(part[0],media_summary(part[0].text_content(),sum(counts(part))))
 for item in root.xpath('.//div[contains(@class,"gallery")] | .//figure[contains(@class,"film")]'):
  if not media(item) or item.xpath('ancestor::details[@data-media]'):continue
  group=el('<details data-media=""></details>')
  heading=item.getprevious()
  item.addprevious(group)
  while media(item):
   following=item.getnext()
   group.append(item)
   item=following
  images,videos=counts(group)
  label=media_label(images,videos)
  if heading is not None and heading.tag=='h4' and not len(heading) and not heading.attrib:
   label=heading.text_content().strip() or label
   heading.getparent().remove(heading)
  group.insert(0,media_summary(label,images+videos))

def retest_time(row):
 value=dt.datetime.fromisoformat(row['time'].replace('Z','+00:00'))
 return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)

def retest_rows(d,r):
 # A later result for one device must not override results for other clients.
 history=[t for t in d['retests'] if t['bug']==r['id']]
 history.sort(key=retest_time)
 latest={t['platform']:t for t in history}
 platforms=set(r['platforms']) | set(latest)
 platforms.update(k for k,o in r.get('observations',{}).items() if o.get('state')=='fail')
 current={key:latest.get(key) for key in d['platforms'] if key in platforms}
 previous=[t for t in reversed(history) if t is not latest[t['platform']]]
 return current,previous

def badge(status,detail=''):
 tone={'Исправлен':'pass','Повторяется':'fail','Повторно открыт':'fail','Частично исправлен':'partial',
       'Заблокирован':'blocked','Не проверен':'unknown','Без ретеста':'clock'}[status]
 tag=el('<span class="rt-badge '+tone+'"></span>')
 tag.append(icon(tone));tag[0].tail=status
 if detail:E.SubElement(tag,'span').text=detail
 return tag

def retest_link(b,current):
 info=cls(b,'bug-label')
 if not any(current.values()):
  info.append(badge('Без ретеста'))
  return
 grouped={}
 for key,row in current.items():
  grouped.setdefault(row['status'] if row else 'Без ретеста',[]).append(NAMES[key][0])
 button=E.SubElement(info,'button',{'type':'button','class':'rt-link','aria-controls':b.get('id')+'-history',
       'title':'Открыть результаты ретеста по платформам'})
 for status,labels in grouped.items():
  button.append(badge(status,', '.join(labels) if len(grouped)>1 else ''))
 dates={human_date(x['time'][:10]) for x in current.values() if x}
 caption=E.SubElement(button,'span',{'class':'rt-caption'})
 caption.text='Ретест'+(' · '+next(iter(dates)) if len(dates)==1 else '')
 caption.append(icon('next'))

def retest_proofs(row):
 # The original files already live in the registry. Resolve their URLs only when opened.
 files=row['proof']
 images=sum(f['src'].startswith('data:image/') for f in files)
 panel=media_fold(media_label(images,len(files)-images),len(files))
 grid=E.SubElement(panel,'div',{'class':'rt-files','data-entry':row['uid']})
 for f in files:
  name=f['name']
  item=E.SubElement(grid,'div',{'class':'rt-proof'})
  if f['src'].startswith('data:image/'):
   fmt='JPG' if f['src'].startswith('data:image/jpeg') else 'PNG'
   button=E.SubElement(item,'button',{'class':'picture','type':'button','aria-label':'Увеличить '+name})
   E.SubElement(button,'img',alt=name,decoding='async')
  else:
   fmt='MP4'
   E.SubElement(item,'video',controls='',playsinline='',preload='none')
  bar=E.SubElement(item,'div',{'class':'rt-file-caption'})
  E.SubElement(bar,'span',{'class':'shottext'}).text=name
  E.SubElement(bar,'a',{'download':name,'class':'save' if fmt=='MP4' else 'png','title':'Скачать '+name}).text=fmt
 return panel

def timeline(d,r,current,previous):
 container=el('<div class="records11"></div>')
 def build_label(value):
  return value if re.match(r'сборка\b',value,re.I) else 'Сборка · '+value
 rows=[t for t in current.values() if t]
 builds={x['build'] for x in rows}
 heading=E.SubElement(container,'div',{'class':'rt-heading'})
 E.SubElement(heading,'h4').text='Последний результат по платформам'
 if len(builds)==1:E.SubElement(heading,'span').text=build_label(next(iter(builds)))
 def entry(key,x,older=False):
  line=el('<section class="rt-row"></section>')
  meta=E.SubElement(line,'div',{'class':'rt-meta'})
  E.SubElement(meta,'h4').text=d['platforms'][key]
  detail=E.SubElement(line,'div',{'class':'rt-detail'})
  if x is None:
   detail.append(badge('Без ретеста'))
   return line
  E.SubElement(meta,'time',datetime=x['time']).text=retest_time(x).strftime('%d.%m.%Y · %H:%M')
  if older or len(builds)>1:E.SubElement(meta,'span').text=build_label(x['build'])
  detail.append(badge(x['status']))
  if not older:
   last=next((t for t in previous if t['platform']==key),None)
   if last and last['status']!=x['status']:
    E.SubElement(detail,'span',{'class':'rt-prior'}).text='Было «'+last['status']+'»'
  if x['note']:E.SubElement(detail,'p').text=x['note']
  if x.get('proof'):detail.append(retest_proofs(x))
  return line
 for key,row in current.items():container.append(entry(key,row))
 if previous:
  earlier=E.SubElement(container,'details',{'class':'rt-earlier'})
  E.SubElement(earlier,'summary').text='Предыдущие результаты · '+str(len(previous))
  for row in previous:earlier.append(entry(row['platform'],row,True))
 initial=E.SubElement(container,'details',{'class':'rt-initial'})
 E.SubElement(initial,'summary').text='Первичная проверка · '+human_date(d.get('initialDate') or d['date'])
 E.SubElement(initial,'p').text=r['summary']
 E.SubElement(initial,'p').text=r['variants']['all']['reproduced']
 return container

def refresh_retest(b,book,issue):
 """Refresh the status and history in a single existing report card."""
 label=cls(b,'bug-label')
 for child in list(label):
  if child.tag=='small' or 'rt-link' in child.classes or 'rt-badge' in child.classes:label.remove(child)
 current,previous=retest_rows(book,issue)
 retest_link(b,current)
 anchor=issue['anchor']
 tabs=b.xpath('.//*[@role="tablist"]')[0]
 history_id=anchor+'-history'
 old=b.xpath('.//*[@data-page="history"]')
 if not old:
  button=el('<button type="button" data-view="history" role="tab" tabindex="-1" aria-selected="false">Ретесты</button>')
  button.set('id',history_id+'-tab');button.set('aria-controls',history_id)
  tabs.xpath('./button[@data-view="regress"]')[0].addprevious(button)
 panel=timeline(book,issue,current,previous)
 panel.attrib.update({'id':history_id,'class':'records11 extra11','role':'tabpanel',
                      'data-page':'history','aria-labelledby':history_id+'-tab','hidden':''})
 if old:
  initial=old[0].find('./details[@class="rt-initial"]')
  if initial is not None:panel.replace(panel[-1],initial)
  old[0].getparent().replace(old[0],panel)
 else:
  b.xpath('.//*[@data-page="regress"]')[0].addprevious(panel)
  matrix=cls(b,'scoped-grid')
  head=E.Element('h4');head.text='Первичная проверка · '+human_date(book.get('initialDate') or book['date'])
  matrix.insert(0,head)

def regression(d,r,c):
 v=r['variants']['all']
 div=el('<div class="run11"><h4>Как проверить исправление</h4><ol></ol></div>')
 for s in v['steps']:E.SubElement(div[-1],'li').text=s
 div.append(el('<p><b>Критерий приёмки</b><br>'+h(v['expected'])+'</p>'))
 if c:div.append(el('<details><summary>Связанный сценарий · '+h(c['id'])+' · '+h(c['name'])+'</summary><p>'+h(' '.join([c.get('role',''),c.get('precondition','')]))+'</p><p>'+h(c['actions'])+'</p><p>'+h(c['expected'])+'</p></details>'))
 return div

def visual(d,r,pairs):
 if pairs:
  box=el('<div class="cmp11"></div>')
  for i,v in enumerate(pairs):
   part=el(f'<section data-first="{int(v["ref"])}" data-second="{int(v["actual"])}" class="pair11" data-compare="'+str(v['idx'])+'"><h4>'+h(v['title'])+' · '+h(v.get('design',''))+'</h4></section>')
   part.append(el('<div class="boards11">'+''.join('<div><b>'+label+'</b><div><canvas aria-label="'+label+'"></canvas></div></div>' for label in [h(v.get("refLabel","Макет")),h(d['branch'] if d.get('branch') and d['branch']!='Не подтверждена' else 'Интерфейс'),'Разница'])+'</div>'))
   part.append(el('<div class="bar11"><label>Порог RGB <output>24</output> <input type="range" min="0" max="255" value="24"></label><label><input type="checkbox"> Наложение</label><label hidden>Доля интерфейса <input type="range" min="0" max="100" value="50"></label><button type="button">Сбросить</button></div>'))
   fold=media_fold('Сравнить снимки',2)
   fold.extend([part[1],part[2]])
   part.append(fold)
   part.append(el(f'<div class="score11" aria-live="polite">{v["changed"]} из {v["total"]} пикселей выше порога 24</div>'))
   part.append(el('<p>'+h(v.get('note',''))+'</p>'))
   part.append(el(f'<div class="shot-refs"><a href="#shot-{v["ref"]}">{h(v.get("refLabel","Макет"))} · {v["ref"]}</a><a href="#shot-{v["actual"]}">Интерфейс · {v["actual"]}</a></div>'))
   box.append(part)
  box.append(el('<details><summary>Как считали</summary><p>Сравниваются пиксели исходного масштаба. Розовым отмечено превышение порога хотя бы по одному каналу RGB. На результат влияют тени, сглаживание и наведение. Доля отличий не определяет серьёзность дефекта.</p></details>'))
  return box
 if r.get('sideBySide'):
  config=r['sideBySide']
  box=el('<div class="sample11"><div></div></div>')
  for n,label in zip(config['shots'],['Макет','Интерфейс']):
   box[0].append(el(f'<a href="#shot-{n}">{label} · {n}<img alt="{label}" data-photo="{int(n)}"></a>'))
  fold=media_fold('Сравнить снимки',2)
  fold.append(box[0]);box.append(fold)
  box.append(el('<p>'+h(config['note'])+'</p>'))
  return box

def card(d,r,report):
 b=issue(d,r);k=r['anchor'];dual='dual' in b.get('class','')
 c=next((v for v in d['checks'] if v['id']==r['criterion']),None)
 detail=cls(b,'unfold');detail.set('id','more-'+k)
 main=cls(detail,'main11');tabs=cls(detail,'tabs11')
 tabs.set('aria-label','Разделы бага '+num(r))
 if dual:tabs.set('class','platform-tabs')
 cls(b,'pick').set('aria-label','Выбрать баг '+num(r))
 cls(b,'n11').text=num(r)
 btn=cls(b,'fold');btn.set('aria-label','Раскрыть баг '+num(r));btn.set('aria-controls','more-'+k);btn.append(icon('down'))
 cls(b,'open-pf').append(icon('eye'))
 cls(b,'copy-pf').insert(0,icon('copy'))
 code=E.SubElement(main,'div',{'class':'issue-id'});code.text=r['id']+' · '
 if c:E.SubElement(code,'a',href='#case-'+c['id']).text=c['id']
 else:code.text+=r['criterion']
 def tab(view,name,panel,article=False):
  id=k+'-'+view;button=el(f'<button type="button" id="{id}-tab" data-view="{view}" role="tab" aria-controls="{id}" tabindex="-1" aria-selected="false">{name}</button>');tabs.append(button)
  panel.set('role','tabpanel');panel.set('aria-labelledby',id+'-tab');panel.set('id',id);panel.set('data-page',view)
  if article:
   panel.set('class',panel.get('class','')+' extra11');detail.append(panel)
  if view in ('web','details'):
   button.set('tabindex','0');button.set('aria-selected','true')
   if 'hidden' in panel.attrib:del panel.attrib['hidden']
  else:panel.set('hidden','')
 if dual:
  for name,label in [('web','Браузер'),('app','Приложение')]:
   tab(name,label,main.xpath('./div[@data-view="'+name+'"]')[0])
 else:tab('details','Описание',main)
 tab('matrix','Матрица',coverage(d,r),True)
 pairs=[dict(v,idx=i) for i,v in enumerate(report) if k in v.get('issues',[])]
 pairs.sort(key=lambda x:len(x['issues']))
 # Imported comparisons may point to another copy of the same picture.
 hashes={d['evidence'][f]['sha256']:int(re.search(r'(\d+)\.png$',f)[1]) for f in r.get('attachments',[]) if f.endswith('.png')}
 for pair in pairs:
  for key in ('ref','actual'):
   pair[key]=hashes.get(d['evidence'][screen(d,pair[key])]['sha256'],pair[key])
 cmp=visual(d,r,pairs)
 if cmp is not None:tab('pixels','Сравнение',cmp,True)
 if d['retests']:
  current,previous=retest_rows(d,r)
  retest_link(b,current)
  if any(current.values()):tab('history','Ретесты',timeline(d,r,current,previous),True)
 tab('regress','Регресс',regression(d,r,c),True)
 b.set('data-view','web' if dual else 'details')
 return b

def groups(d):
 result={'dev':[], 'other':[], 'technical':[]}
 for row in d['issues']:
  key='technical' if row.get('technical') else 'other' if row.get('incidental') else 'dev'
  result[key].append(row)
 return result

def human_date(value):
 try:return dt.date.fromisoformat(value).strftime('%d.%m.%Y')
 except (ValueError,TypeError):return str(value or '')

def link(label,url):
 a=el('<a target="_blank" rel="noopener noreferrer"></a>')
 a.set('href',url);a.text=label
 return a

def icon(kind):
 paths={
  'pass':'m5 12 4 4L19 6','fail':'M6 6l12 12M18 6 6 18','na':'M5 12h14',
  'unknown':'M8 8a4 4 0 1 1 6 3.5c-2 1-2 1.5-2 3M12 18v.2',
  'partial':'M12 4v16A8 8 0 1 0 12 4ZM12 4a8 8 0 1 1 0 16',
  'note':'M12 6v7m0 5v.2','blocked':'M5 5l14 14M21 12a9 9 0 1 0-18 0 9 9 0 0 0 18 0',
  'open':'M6 18 18 6M7 6h11v11','next':'m9 5 7 7-7 7','prev':'m15 5-7 7 7 7',
  'down':'m5 9 7 7 7-7','copy':'M9 9h11v11H9zM5 15H4V4h11v1',
  'photo':'M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2ZM3 16l5-5 5 5 3-3 5 5M17 9a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0',
  'attachment':'M20 11 11 20a6 6 0 1 1-8-8l10-10a4 4 0 0 1 6 6L9 18a2 2 0 1 1-3-3l9-9',
  'eye':'M2 12Q12 -3 22 12Q12 27 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0','clock':'M12 6v6l4 2M21 12a9 9 0 1 0-18 0 9 9 0 0 0 18 0',
 }
 return el('<svg class="glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="'+paths[kind]+'"></path></svg>')

def cover(d,sections):
 data=d.get('recap',{});info=d.get('planfixInfo') or {}
 root=el('<section id="overview" class="cover"><div class="intro"></div></section>')
 main=root[0]
 meta=E.SubElement(main,'div',{'class':'task-meta'})
 if d.get('planfix'):
  ticket=link('Planfix №'+d['task'],d['planfix']);ticket.set('class','ticket');ticket.append(icon('open'));meta.append(ticket)
 else:E.SubElement(meta,'b').text='Задача №'+d['task']
 for key in ('type','status'):
  if info.get(key):E.SubElement(meta,'span',title='Статус в Planfix' if key=='status' else 'Тип задачи').text=info[key]
 if info.get('release'):
  label='Релиз '+info['release']
  if info.get('releaseUrl'):meta.append(link(label,info['releaseUrl']))
  else:E.SubElement(meta,'span').text=label
 E.SubElement(main,'h1').text=d['title']
 summary=info.get('summary') or d.get('summary')
 if summary:E.SubElement(main,'p',{'class':'lead'}).text=summary
 if d.get('release') and not info.get('release'):
  E.SubElement(meta,'span').text='Релиз '+str(d['release'])
 stamp=E.SubElement(main,'div',{'class':'dates'})
 E.SubElement(stamp,'span').text='Проверка '+human_date(d.get('date'))
 if info:E.SubElement(stamp,'span').text='Planfix на '+human_date(info['asOf'])
 decision=data.get('decision') or d.get('decision') or 'Приёмка не завершена'
 # The verdict comes from the QA recommendation, never from the tracker or a test count.
 mood='plain'
 if re.search('доработ|отклон|не принима|не рекоменд|вернуть',decision,re.I):mood='warn'
 elif re.search(r'\b(принять|принято|принята|принят)\b',decision,re.I) and not re.search(r'\bне\b|нельзя|услов|после|частич',decision,re.I):mood='ok'
 box=el('<div class="outcome '+mood+'"><div class="outcome-label"><i></i>Вердикт QA</div></div>')
 box[0][0].append(icon({'ok':'pass','warn':'note','plain':'clock'}[mood]))
 E.SubElement(box,'strong').text=decision
 totals=list(data.get('totals',[]))
 if not totals and d.get('checks'):totals.append([len(d['checks']),'проверок'])
 if decision!='Приёмка не завершена' and not any(re.search('дефект|баг|наход',str(t),re.I) for _,t in totals):
  totals.append((len(sections['dev']),'по задаче' if sections['dev'] else 'дефектов'))
  if sections['other']:totals.append((len(sections['other']),'попутно'))
 stats=E.SubElement(box,'div',{'class':'numbers'}) if totals else None
 for number,label in totals:
  target=None
  if re.search('дефект|баг|по задаче',label,re.I) and sections['dev']:target='dev'
  elif 'попутно' in label and sections['other']:target='other'
  elif d['checks'] and re.search('сценари|критери|проверк|платформ',label,re.I):target='qa'
  item=E.SubElement(stats,'a',href='#'+target) if target else E.SubElement(stats,'div')
  E.SubElement(item,'b').text=str(number)
  E.SubElement(item,'span').text=str(label)
 root.append(box)
 return root

def section_head(root,nav,anchor,label,short=None,count=None):
 head=E.SubElement(root,'div',{'class':'section-head'})
 title=E.SubElement(head,'h2',id=anchor);title.text=label
 a=E.SubElement(nav,'a',{'href':'#'+anchor,'class':'group'});a.text=short or label
 if count is not None:
  E.SubElement(a,'span').text=str(count)
  E.SubElement(title,'span').text=str(count)
 return head

def facts(root,items):
 table=el('<dl class="lines"></dl>')
 for label,line in items:
  if line is None or (isinstance(line,str) and not line.strip()):continue
  row=E.SubElement(table,'div')
  E.SubElement(row,'dt').text=label
  value=E.SubElement(row,'dd')
  if isinstance(line,str):value.text=line
  else:value.append(line)
 if len(table):root.append(table)

def report_info(d,run):
 info=d.get('planfixInfo') or {};data=d.get('recap',{})
 used={s.rstrip('/') for s in [d.get('planfix'),info.get('releaseUrl')] if s}
 rows=[]
 if info.get('note'):
  note=el('<span></span>');note.text=info['note']
  if info.get('commentUrl'):
   note.text+=' ';note.append(link('Комментарий в Planfix',info['commentUrl']));used.add(info['commentUrl'].rstrip('/'))
  rows.append(('Уточнение',note))
 builds=el('<div class="build-refs"></div>')
 for title,key in [('Ветка','branch'),('Клиент','frontend'),('API','backend')]:
  val=d.get(key)
  if not val or val=='Не подтверждена':continue
  item=E.SubElement(builds,'div')
  E.SubElement(item,'span').text=title
  full=bool(re.fullmatch('[0-9a-fA-F]{40,64}',val))
  commit=next(((text,url) for text,url in d.get('references',[]) if full and url.startswith('https://') and url.rstrip('/').endswith('/commit/'+val) and url.rstrip('/') not in used),None)
  if commit:
   label,url=commit;used.add(url.rstrip('/'))
   source=link(val[:9],url);source.set('title',label);source.append(icon('open'));item.append(source)
  else:E.SubElement(item,'code').text=val[:9] if full else val
  b=E.SubElement(item,'button',{'type':'button','class':'copy-build','data-value':val,'aria-label':'Скопировать · '+title,'title':'Скопировать · '+val})
  b.append(icon('copy'))
 if len(builds):rows.append(('Сборка',builds))
 tests=data.get('tests','')
 if run and run.get('total'):tests=f'Профильные тесты — {run["passed"]} из {run["total"]}. '+tests
 rows.extend([('Окружение',data.get('scope')),('Автотесты',tests),('Условия',d.get('provenance'))])
 for label,links in [('В Planfix',info.get('related',[])),('Источники',d.get('references',[]))]:
  group=el('<div class="source-list"></div>')
  for title,url in links:
   if not url.startswith('https://') or url.rstrip('/') in used:continue
   a=link(title,url);a.append(icon('open'));group.append(a);used.add(url.rstrip('/'))
  if len(group):rows.append((label,group))
 part=el('<section class="report-info"></section>')
 facts(part,rows)
 return part

STATES={'pass':'Пройдено','fail':'Ошибка','partial':'Частично','note':'Замечание','blocked':'Заблокировано','unknown':'Нет данных','na':'Неприменимо'}
NAMES={'pc':('ПК','ПК'),'mobile':('Моб. веб','Веб'),'a14':('Android 14','A14'),'a16':('Android 16','A16')}

def selection(label,key,options):
 control=el('<label class="picker"></label>')
 if len(options)<=2:control.set('hidden','')
 pick=E.SubElement(control,'select',{'aria-label':label,'id':key,'autocomplete':'off'})
 for value,title in options:E.SubElement(pick,'option',value=value).text=title
 control.append(icon('down'));return control

def checks(root,nav,d):
 placed=set()
 if not d['checks']:return placed
 head=section_head(root,nav,'qa','Проверки',count=len(d['checks']))
 form=E.SubElement(head,'div',{'class':'check-filters'})
 platforms=list(d['platforms'].items())
 status={c.get('cells',{}).get(k,{}).get('status','unknown') for c in d['checks'] for k,_ in platforms}
 if len(status)<=1 and len(platforms)<=1:form.set('hidden','')
 form.append(selection('Платформа','platform-filter',[('','Все платформы')]+[(k,NAMES.get(k,(label,))[0]) for k,label in platforms]))
 form.append(selection('Результат проверки','state-filter',[('','Все статусы')]+[(k,v) for k,v in STATES.items() if k in status]))
 group=el('<div class="check-sheet"><table aria-label="Сценарии и результаты по платформам"><thead><tr><th scope="col">Сценарий</th></tr></thead></table></div>')
 table=group[0];tr=table[0][0]
 for key,label in platforms:
  name,tiny=NAMES.get(key,(label,label))
  th=E.SubElement(tr,'th',{'data-platform':key,'scope':'col','title':label,'aria-label':label})
  E.SubElement(th,'span').text=name;E.SubElement(th,'small').text=tiny
 for i,c in enumerate(d['checks']):
  body=E.SubElement(table,'tbody',{'id':'case-'+c['id']})
  row=E.SubElement(body,'tr',{'class':'scenario'})
  name=E.SubElement(row,'th',scope='row')
  btn=E.SubElement(name,'button',{'type':'button','aria-expanded':'false','aria-controls':'case-details-'+str(i)})
  btn.append(icon('next'));E.SubElement(btn,'span').text=c['name']
  desc=E.SubElement(body,'tr',hidden='',id='case-details-'+str(i))
  content=E.SubElement(desc,'td',colspan=str(1+len(platforms)))
  inner=E.SubElement(content,'div',{'class':'case-details'})
  tag=E.SubElement(inner,'b');tag.text=c['id']+(' · Быстрая проверка' if c.get('smoke') else '')
  facts(inner,[('Условия',' '.join(filter(None,[c.get('role'),c.get('precondition')]))),('Действия',c['actions']),('Ожидание',c['expected'])])
  results=[]
  for key,label in platforms:
   cell=c.get('cells',{}).get(key,{})
   state=cell.get('status','unknown')
   desc_text=label+' · '+STATES[state]
   td=E.SubElement(row,'td',{'data-platform':key,'data-state':state,'title':desc_text})
   badge=E.SubElement(td,'span',{'class':'state '+state,'aria-label':desc_text,'role':'img'})
   badge.append(icon(state))
   detail=el('<span></span>')
   E.SubElement(detail,'b').text=STATES[state]
   detail[0].tail=(' · '+cell['detail']) if cell.get('detail') else ''
   for anchor in cell.get('issues',[]):
    bug=next((b for b in d['issues'] if b['anchor']==anchor),None)
    if bug:E.SubElement(detail,'a',href='#'+anchor).text=' Баг №'+num(bug) if not bug.get('technical') else ' Стенд №'+num(bug)
   results.append((NAMES.get(key,(label,))[0],detail))
  facts(inner,results)
  for (key,_),entry in zip(platforms,inner[-1]):entry.set('data-platform',key)
  if c.get('proofFiles'):
   files=list(dict.fromkeys(c['proofFiles']))
   clip=E.SubElement(btn,'span',{'class':'has-proof','title':'Вложения · '+str(len(files))})
   clip.append(icon('attachment'))
   add_media(d,inner,[f for f in files if f not in placed],'all')
   for file in files:
    if file not in placed:continue
    n=int(re.search(r'(\d+)\.',file)[1]);video=file.endswith('.mp4')
    a=E.SubElement(inner,'a',{'class':'shared-file'},href=('#video' if video else '#shot-')+str(n),title=d['evidence'][file]['caption'])
    a.text=('Видео ' if video else 'Снимок ')+str(n)
   placed.update(files)

 group.append(el('<div class="no-cases" hidden>Нет проверок с таким результатом. <button type="button">Сбросить фильтры</button></div>'))
 legend=E.SubElement(group,'div',{'class':'legend'})
 for k,v in STATES.items():
  if k in status:
   tag=E.SubElement(legend,'span');sym=E.SubElement(tag,'i',{'class':'state '+k});sym.append(icon(k));sym.tail=v
 E.SubElement(legend,'output',{'aria-live':'polite'})
 root.append(group)
 return placed

def other_proofs(root,d,placed):
 # Older datasets may have groups without a case ID. Retain them beside the checks.
 def more(title):
  part=E.SubElement(root,'details',{'class':'more-proofs'})
  E.SubElement(part,'summary').text=title
  return part
 for group in d.get('controlMedia',[]):
  names=[n for n in dict.fromkeys(group['files']) if n not in placed]
  if names:
   add_media(d,more(group['title']),names,'all')
   placed.update(names)
 for legacy in d.get('sections',{}).values():
  if not legacy.get('full'):continue
  block=el(legacy['full']);galleries=block.xpath('./div[contains(@class,"gallery")]')
  if galleries:
   part=more(block.findtext('h3') or 'Снимки')
   for item in galleries:part.append(item)

def structure(d,report,run):
 root=el('<main></main>')
 nav=el('<nav aria-label="Содержание"><a class="group" href="#overview">Итог</a></nav>')
 sections=groups(d);data=d.get('recap',{})
 root.append(cover(d,sections))
 bugs={row['anchor']:row for row in sections['dev']+sections['other']}
 risks={k:t for k,t in data.get('risks',[]) if k in bugs}
 top=el('<div class="takeaway"></div>')
 facts(top,[('Результат',data.get('success')),('Ограничения',data.get('gaps'))])
 if len(top):root.append(top)
 toolbar=True
 for anchor,caption,short in [('dev','Баги задачи','Баги'),('other','Попутные находки','Попутно'),('technical','Технические замечания','Стенд')]:
  rows=sections[anchor]
  if not rows:continue
  head=section_head(root,nav,anchor,caption,short,len(rows))
  if toolbar:
   head.append(el(controls(d,'report-tools.html')));toolbar=False
   if len(d['issues'])==1:head[-1].set('hidden','')
  if anchor=='technical':
   root.append(el('<p class="caption11">Замечания относятся только к стенду. На пользователей и вердикт QA не влияют.</p>'))
  if anchor=='other':root.append(el('<p class="caption11">Связь с изменениями по задаче не подтверждена.</p>'))
  for row in rows:
   b=card(d,row,report)
   info=cls(b,'bug-label')
   risk=risks.get(row['anchor'])
   if risk and clean_text(risk)!=clean_text(row['title']):E.SubElement(info,'p',{'class':'bug-impact'}).text=risk
   root.append(b)
 questions=list(d.get('questions',[]))
 for legacy in d.get('sections',{}).values():
  if not legacy.get('full'):continue
  block=el(legacy['full'])
  if 'question' in block.get('class','').split():
   questions.append({'text':block.findtext('h3'),'reason':' '.join(x.text_content() for x in block.findall('p'))})
 if questions:section_head(root,nav,'design','Вопросы дизайнеру','Вопросы',len(questions))
 for i,item in enumerate(questions,1):
  q=item if isinstance(item,dict) else {'text':item}
  block=el(f'<article id="question-{i}" class="question"><h3>'+h(q['text'])+'</h3></article>')
  if q.get('reason'):block.append(el('<p>'+h(q['reason'])+'</p>'))
  block.append(el('<button type="button" class="tool plain-question">Скопировать вопрос</button>'))
  add_media(d,block,q.get('attachments',[]),'all')
  root.append(block)
 placed=checks(root,nav,d)
 other_proofs(root,d,placed)
 info=report_info(d,run)
 if len(info):
  section_head(root,nav,'info','Условия и источники','Детали')
  root.append(info)
 if not d['checks']:cls(root,'intro').set('id','qa')
 return root,nav


def prepare_assets(d,root):
 """Store each attachment once and use the PNG header for layout hints."""
 assets={};sizes={}
 def encode(name):
  if name not in assets:
   info=d['evidence'][name];raw=file(d,name).read_bytes()
   need(sha256(raw).hexdigest()==info['sha256'],name+' изменён')
   if name.endswith('.png'):
    sizes[name]=int.from_bytes(raw[16:20],'big'),int.from_bytes(raw[20:24],'big')
   assets[name]='data:'+info['mime']+';base64,'+base64.b64encode(raw).decode()
  return assets[name]
 for a in root.xpath('.//figure//a[@download]'):
  name=a.get('download')
  figure=a.xpath('ancestor::figure[1]')[0]
  media=figure.xpath('.//*[@src and (self::img or self::video)]')
  if media and media[0].get('src')==a.get('href') and a.get('href','').startswith('@@asset/'):
   a.attrib.pop('href');a.set('data-media-link','local')
  if not name.endswith('.png'):continue
  n=int(re.search(r'(\d+)\.png$',name)[1]);figure.set('id',f'shot-{n}')
  img=figure.find('.//img')
  if img is None:continue
  encode(name)
  w,h=sizes[name]
  img.set('decoding','async');img.set('loading','lazy')
  if w and h:
   img.set('width',str(w));img.set('height',str(h))
   if h>w*1.25:figure.set('data-tall','')
 # Allow the final three narrow crops or phone screens to share a row on desktop.
 for group in root.xpath('.//div[@class="gallery" and count(figure)=1]'):
  prev=group.getprevious()
  if prev is None or prev.get('class')!='gallery' or len(prev)!=2:continue
  trio=[*prev,group[0]]
  if all('data-tall' in f.attrib for f in trio) or all(int(f.find('.//img').get('width',0))<=420 and 'data-tall' not in f.attrib for f in trio):
   prev.append(group[0]);group.getparent().remove(group)
 return encode

def page_compact(d,report,run):
 src=controls(d,'full.html')
 root,nav=structure(d,report,run)
 getdata=prepare_assets(d,root)
 fold_media(root)
 reduced=[{key:r[key] for key in ('id','anchor','title','criterion','priority','severity','platforms','summary','attachments','visual','incidental','technical') if key in r} for r in d['issues']]
 payload={k:d.get(k) for k in ['task','title','release','date','initialDate','branch','frontend','backend','checks','platforms','retests']}
 payload.update(issues=reduced,comparisons=report,full=True,cases=list(cases(d)),statuses=STATUSES,auto=run)
 chrome=H.fromstring(src)
 chrome.xpath('//title')[0].text=d['title']+' · №'+d['task']+' · Отчёт QA'
 src=html(chrome)
 src=src.replace('<main>@@content@@</main>',html(root)).replace('<nav aria-label="Содержание">@@index@@</nav>',html(nav))
 need('@@content@@' not in src and '@@index@@' not in src,'Шаблон не подставлен')
 theme=text(T/'theme.css')+'\n'+text(T/'v11.css')
 player=text(T/'player.js')
 if any(r.get('layout') for r in d['issues']):
  theme+='\n'+text(T/'imported.css')
  player+='\n'+text(T/'imported.js')
 src=src.replace('@@theme@@',theme).replace('@@player@@',player)
 extra='</script>'+'<script id="registry" type="application/json">'+inline(payload)+'</script><script>'+controls(d,'v11.js')
 src=src.replace('@@actions@@',controls(d,'actions.js').replace('@@TASK@@',d['task'])+extra)
 src=re.sub(r'@@asset/([^@]+)@@',lambda a:getdata(a.group(1)),src)
 return '<!doctype html>\n'+src
