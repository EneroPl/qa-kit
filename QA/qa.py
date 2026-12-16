"""Local QA registry and runner. All paths are relative to this distribution."""
import sys, argparse, subprocess as sp, json, os, re, shutil, hashlib, datetime as dt
from pathlib import Path
from html import escape as h
ROOT=Path(__file__).resolve().parent
TASKS=ROOT/'tasks';T=ROOT/'templates';BANK=ROOT/'regression'
PLATFORMS={'pc':'ПК','mobile':'Мобильный веб','a14':'Android 14','a16':'Android 16'}
STATUSES=['Исправлен','Повторяется','Частично исправлен','Повторно открыт','Не проверен','Заблокирован']
def stamp():return dt.datetime.now().astimezone().isoformat(timespec='seconds')
def write(f,s):
 f.parent.mkdir(exist_ok=True,parents=True)
 tmp=f.with_suffix(f.suffix+'.tmp')
 tmp.write_text(s,encoding='utf8');os.replace(tmp,f)
def save(f,x):write(f,json.dumps(x,ensure_ascii=False,indent=2))
def read(f):return json.loads(f.read_text('utf-8-sig'))
def text(f):return f.read_text('utf8')
def inline(x):return json.dumps(x,ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c').replace('>',r'\u003e').replace('&',r'\u0026')
def need(ok,msg):
 if not ok:raise ValueError(msg)
def code(s):
 need(isinstance(s,str) and re.fullmatch(r'[\w.-]{1,64}',s) and not s.startswith('.') and '..' not in s,'Некорректный код')
 return s
def source(k):return TASKS/code(k)/'results.json'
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

def report_path(d,out=None):
 """Use one permanent path. Keep existing links to the last numbered report."""
 folder=report_folder(d)
 name=d['task']+'-Report.html'
 pattern=re.compile(re.escape(d['task'])+r'-Report-v([1-9]\d*)\.html')
 def find(directory):
  path=directory/name
  if path.exists() or path.is_symlink():return path
  legacy=((int(m[1]),p) for p in directory.glob('*.html') if (m:=pattern.fullmatch(p.name)))
  return max(legacy,default=(0,path))[1]
 path=find(folder)
 if out and Path(out).resolve()!=folder.resolve():
  need(not path.exists() and not path.is_symlink(),'Отчёт уже есть в папке задачи. Обновите его без --out.')
  folder=Path(out)
  path=find(folder)
  need(path.is_file(),'Первый отчёт создаётся в папке задачи. Выполните build без --out.')
 need(not path.is_symlink() and (not path.exists() or path.is_file()) and path.resolve().parent==folder.resolve(),'Недопустимый путь отчёта')
 return path

def load(k):
 d=read(source(k));need(d['task']==k,'ID задачи отличается от пути')
 check(d);return d
def current_report(d):
 import mdreport
 md=mdreport.path_for(d)
 return md if md.is_file() else report_path(d)
def platform_scope(value):
 """An empty declaration means infer from facts. It never means all clients."""
 if value=='auto':return None
 if value=='all':return list(PLATFORMS)
 keys=[k.strip() for k in value.split(',')] if isinstance(value,str) else value
 need(isinstance(keys,list) and keys and all(isinstance(k,str) and k in PLATFORMS for k in keys)
      and len(set(keys))==len(keys),'Платформы — pc,mobile,a14,a16, all или auto, без повторов')
 return keys

def set_scope(d,value):
 keys=platform_scope(value)
 d['platformMode']='auto' if keys is None else 'explicit'
 labels=d.get('platforms',{})
 d['platforms']={k:labels.get(k,PLATFORMS[k]) for k in (keys if keys is not None else labels)}

def resolve_scope(d):
 # Preserve the custom labels and declared targets of historical registries.
 labels=d['platforms']
 need(isinstance(labels,dict) and set(labels)<=set(PLATFORMS),'Проверьте названия платформ')
 need(d.get('platformMode','explicit') in ('auto','explicit'),'Проверьте способ выбора платформ')
 facts=set()
 for c in d['checks']:
  for k,v in c.get('cells',{}).items():
   if v['status']!='na':facts.add(k)
 for b in d['issues']:
  facts.update(b['platforms'])
  for k,v in b.get('observations',{}).items():
   need(k in PLATFORMS,'Неизвестная платформа наблюдения')
   if v.get('state')!='na':facts.add(k)
 facts.update(t['platform'] for t in d['retests'])
 need(facts<=set(PLATFORMS),'Неизвестная платформа')
 if d.get('platformMode')=='auto':
  d['platforms']={k:labels.get(k,PLATFORMS[k]) for k in PLATFORMS if k in facts}
 else:
  need(bool(labels),'Задайте хотя бы одну платформу')
  need(facts<=set(labels),'Есть данные вне выбранных платформ — '+', '.join(sorted(facts-set(labels))))
 # Do not silently lose unassigned checks when a pack has no platform facts.
 if d['checks'] and not d['platforms']:
  raise ValueError('Укажите --platforms или результаты по применимым платформам')

def use_tracker(d):
 return bool(d.get('planfix')) and not d.get('noPlanfix',False)

def report_data(d):
 """A denied tracker stays out of the current export without rewriting old evidence."""
 if not d.get('noPlanfix'):return d
 from urllib.parse import urlsplit
 host=urlsplit(d.get('planfix') or '').hostname
 def visible(url):
  domain=urlsplit(url).hostname or ''
  return domain!=host and not re.search(r'(^|\.)planfix\.',domain)
 return dict(d,planfix='',planfixInfo=None,references=[[t,u] for t,u in d.get('references',[]) if visible(u)])

def check_planfix(d):
 info=d.get('planfixInfo')
 if info is None:return
 need(isinstance(info,dict) and info,'Нужны данные Planfix или null')
 # Only accept task and comment links from the same workspace.
 task=re.fullmatch(r'(https://[a-zA-Z0-9.-]+/task/)([0-9]+)/?',d.get('planfix',''))
 need(task and (not d['task'].isdigit() or task[2]==d['task']),'Проверьте номер и ссылку на задачу Planfix')
 def valid_link(url):
  return isinstance(url,str) and re.fullmatch(re.escape(task[1])+r'[0-9]+/?',url)
 fields={'asOf','type','status','release','releaseUrl','summary','note','commentUrl'}
 need(not set(info)-fields-{'related'},'Неизвестное поле planfixInfo')
 for key in fields.intersection(info):
  need(isinstance(info[key],str) and info[key].strip(),'Пустое поле planfixInfo.'+key)
 need(re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',info.get('asOf','')),'Укажите дату чтения Planfix в asOf')
 dt.date.fromisoformat(info['asOf'])
 if 'releaseUrl' in info:need(info.get('release') and valid_link(info['releaseUrl']),'Проверьте релиз Planfix')
 if 'commentUrl' in info:
  need(info.get('note') and re.fullmatch(re.escape(task[1]+task[2])+r'/?\?comment=[0-9]+',info['commentUrl']),'Проверьте ссылку на комментарий Planfix')
 links=info.get('related',[])
 need(isinstance(links,list),'Поле related должно быть списком')
 need(links or set(info)&{'type','status','release','summary','note'},'Нет сведений из Planfix')
 for pair in links:
  need(isinstance(pair,list) and len(pair)==2 and isinstance(pair[0],str) and pair[0].strip() and valid_link(pair[1]),'Проверьте связанную задачу Planfix')
def check(d):
 code(d['task'])
 need(not d.get('planfix') or d['planfix'].startswith('https://'),'Проверьте ссылку на задачу')
 need(type(d.get('noPlanfix',False)) is bool,'noPlanfix должен быть логическим')
 if 'summary' in d:need(isinstance(d['summary'],str),'Проверьте описание задачи')
 check_planfix(d)
 resolve_scope(d)
 need(d['schema']==1 and d['title'].strip(),'Проверьте schema и title')
 for key in ['issues','checks']:
  ids=[code(x['id']) for x in d[key]];need(len(set(ids))==len(ids),'Повтор ID в '+key)
 for c in d['checks']:
  need(c.get('actions') and c.get('expected'),'Пустой сценарий '+c['id'])
 for b in d['issues']:
  need(type(b.get('technical',False)) is bool,'Поле technical должно быть логическим')
  need(not (b.get('technical') and b.get('incidental')),'Выберите один раздел для '+b['id'])
  need(b.get('summary') and b.get('title') and b.get('severity') and b.get('priority'),'Не заполнена карточка '+b['id'])
  need(all(n in d['evidence'] for n in b.get('attachments',[])),'Вложение не зарегистрировано '+b['id'])
  need(b['variants']['all']['steps'] and b['variants']['all']['expected'],'Пустая карточка '+b['id'])
 anchors=[code(b['anchor']) for b in d['issues']]
 need(len(set(anchors))==len(anchors),'Дублируются якоря карточек')
 for b in d['issues']:
  need(re.fullmatch(r'[a-z]+\d+',b['anchor']) and b['id'].startswith('QA-'+d['task']+'-') and b['id'].split('-')[-1].isdigit(),'Проверьте ключ бага')
  need(b['platforms'] and set(b['platforms'])<=set(d['platforms']),'Неизвестная платформа')
  need(b['criterion'] in {x['id'] for x in d['checks']},'Проверьте критерий '+b['id'])
  for x in b['variants'].values():need(isinstance(x['steps'],list) and all(x.get(t) for t in ['steps','expected','actual','reproduced']),'Неполное описание бага')
  if not b.get('layout'):
   need(b['priority'] in ('P1','P2','P3','P4') and b['severity'] in ('Blocker','Critical','Major','Minor','Trivial'),'Оценка бага '+b['id'])
   need(b.get('side','unknown') in ('front','back','unknown'),'Сторона исправления '+b['id'])
   need(not b.get('visual') or any(name.endswith('.png') for name in b.get('attachments',[])),'Для визуального дефекта нужен PNG '+b['id'])
   dual=bool({'pc','mobile'}.intersection(b['platforms']) and {'a14','a16'}.intersection(b['platforms']))
   need(dual or set(b['variants'])=={'all'},'Для одной группы платформ нужен только variants.all')
   if dual:
    need(set(b['variants'])=={'all','web','app'},'Для двух платформ добавьте варианты web и app')
 controls={file for group in d.get('controlMedia',[]) for file in group.get('files',[])}
 for c in d['checks']:
  refs=c.get('proofFiles',[])
  need(isinstance(refs,list) and all(isinstance(name,str) and name in controls for name in refs),'Проверьте ссылки на контрольные материалы '+c['id'])
  for k,v in c.get('cells',{}).items():
   need(k in PLATFORMS and v['status'] in ('pass','note','fail','partial','unknown','na','blocked','skip'),'Неверная ячейка '+c['id'])
   need(v.get('detail') and set(v.get('issues',[]))<=set(anchors),'Проверьте ссылки и факты '+c['id'])
 for item in d.get('controlMedia',[]):
  need(item['title'] and item['files'] and all(name in d['evidence'] and d['evidence'][name].get('view','all')=='all' for name in item['files']),'Проверьте контрольные снимки')
 for link,message in d.get('recap',{}).get('risks',[]):
  need(link in anchors and message,'Нет карточки риска '+link)
 for q in d.get('questions',[]):
  need((q if isinstance(q,str) else q.get('text','')).strip(),'Пустой вопрос')
 for v in d['comparisons']:
  need(set(v.get('issues',[]))<=set(anchors),'Ошибка привязки макета')
 need(len(set(x['id'] for x in cases(d)))==len(d['issues'])+len(d['checks']),'Повторяется ID сценария')
def register_media(d,media):
 for name,meta in media.items():
  need(re.fullmatch(re.escape(d['task'])+r'-(screen-\d+\.png|\d+\.mp4)',name),'Файл должен называться TASK-screen-01.png или TASK-01.mp4')
  folder=(source(d['task']).parent/'evidence').resolve();f=(folder/name).resolve()
  need(f.parent==folder,'Неверный путь')
  raw=f.read_bytes();png=name.endswith('.png')
  need(raw.startswith(b'\x89PNG\r\n\x1a\n') if png else raw[4:8]==b'ftyp','Неверный тип '+name)
  need(meta.get('caption') and meta.get('view','all') in ('web','app','all'),'Укажите caption и view')
  need(name not in d['evidence'],'Файл зарегистрирован ранее')
  d['evidence'][name]=dict(meta,sha256=hashlib.sha256(raw).hexdigest(),mime='image/png' if png else 'video/mp4')
def registry():return [load(f.parent.name) for f in sorted(TASKS.glob('*/results.json'))]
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
def regression_cases(d):
 # Preserve the complete case list in historical reports and recorded runs.
 path=source(d['task']).parent/'regression-scope.json'
 excluded=read(path).get('nonDefaultDeviceCases',[]) if path.is_file() else []
 need(isinstance(excluded,list) and all(isinstance(x,str) for x in excluded),'Проверьте nonDefaultDeviceCases')
 links={b['id']:d['task']+'-'+b['criterion'] for b in d['issues']}
 side={links[b['id']] for b in d['issues'] if b.get('incidental') or b.get('technical')}
 direct={links[b['id']] for b in d['issues'] if not (b.get('incidental') or b.get('technical'))}
 ignored=set(excluded)|(side-direct)
 ignored.update(d['task']+'-'+c['id'] for c in d['checks'] if c.get('incidental') or c.get('technical') or str(c.get('task',d['task']))!=d['task'])
 for row in cases(d):
  if row['id'] in ignored or not row['platforms'] or row['kind'] in ('Попутно','Техническое замечание'):continue
  if row['id'] in links:row['criterionId']=links[row['id']]
  yield row

def write_source(d):
 check(d);file=source(d['task'])
 if file.exists():
  if read(file)==d:return
  content=file.read_bytes()
  dest=file.parent/'versions'/(hashlib.sha256(content).hexdigest()[:16]+'.json')
  dest.parent.mkdir(exist_ok=True);dest.write_bytes(content)
 save(file,d)
def selected_cases(d,quick=False,scope=None):
 for row in regression_cases(d):
  if quick and not row['smoke']:continue
  if scope:
   row['platforms']=[key for key in row['platforms'] if key in scope]
   if not row['platforms']:continue
   if row.get('variants'):
    group='web' if set(row['platforms'])<={'pc','mobile'} else 'app' if set(row['platforms'])<={'a14','a16'} else 'all'
    if group in row['variants'] and group!='all':
     v=row['variants'][group]
     row.update(actions='\n'.join(v['steps']),expected=v['expected'],variants={group:v})
  yield row

def package(ds,name='index',quick=False,run=None,scope=None):
 records=[r for d in ds for r in selected_cases(d,quick,scope)]
 need(len({r['id'] for r in records})==len(records),'Повторяются ID в базе')
 data=dict(cases=records,releases=sorted(set([str(d['release']) for d in ds if d['release']])),created=stamp(),auto=run)
 file=BANK/(name+'.html')
 datafile=BANK/(name+'.json')
 if datafile.is_file() and file.is_file():
  try:prior=read(datafile)
  except (ValueError,OSError):prior={}
  if all(prior.get(k)==data[k] for k in ('cases','releases','auto')) and file.stat().st_mtime_ns>=(T/'regression.html').stat().st_mtime_ns:return
 save(datafile,data)
 write(file,text(T/'regression.html').replace('@@DATA@@',inline(data)))
 print(str(file),len(records),'сценариев, из них быстрых',sum(bool(c['smoke']) for c in records))
def run_tests(ds,checkout,quick):
 base=Path(checkout).resolve()
 tests=sorted({s for d in ds for s in ((d.get('quickTests') if quick else None) or d.get('tests',[]))})
 data={'time':stamp(),'tasks':[d['task'] for d in ds],'mode':'quick' if quick else 'full','root':str(base),'files':tests,'status':'not_run'}
 if not tests:
  print('Нет привязанных автотестов. Сформирован ручной план.')
  return data
 for s in tests:
  need(re.fullmatch(r'[\w./-]+\.test\.[tj]sx?',s) and (base/s).resolve().is_relative_to(base) and (base/s).is_file(),'Проверьте путь теста '+s)
 marker=base/'qa-revision.txt'
 if (base/'.git').exists():
  data['commit']=sp.check_output(['git','rev-parse','HEAD'],cwd=base,text=True).strip()
  data['changes']=bool(sp.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=base))
  data['branch']=sp.check_output(['git','branch','--show-current'],cwd=base,text=True).strip()
 elif marker.exists():data['commit']=text(marker).strip()
 else:raise ValueError('Не определена сборка. Укажите рабочую копию или снимок с qa-revision.txt.')
 node=shutil.which('node');tool=base/'node_modules/vitest/vitest.mjs'
 need(node and tool.exists(),'Нужны Node.js и установленные зависимости фронтенда')
 path=BANK/'runs'/dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
 path.mkdir(parents=True,exist_ok=False)
 result=path/'vitest.json'
 proc=sp.run([node,str(tool),'run',*tests,'--reporter=json','--outputFile='+str(result)],cwd=base,stdout=sp.PIPE,stderr=sp.STDOUT,env={**os.environ,'NO_COLOR':'1'},timeout=600)
 (path/'console.log').write_bytes(proc.stdout)
 data['exitCode']=proc.returncode
 if result.exists():
  doc=read(result)
  from diagnostics import test_summary
  data.update(test_summary(doc))
  ran={Path(r['name']).resolve() for r in doc['testResults']}
  data['missing']=[f for f in tests if (base/f).resolve() not in ran]
  data['status']='pass' if proc.returncode==0 and not data['missing'] and data['passed']==data['total'] and data['total']>0 else 'fail'
 else:data['status']='error'
 save(path/'run.json',data)
 print('Vitest',data['status'],data.get('passed'), '/',data.get('total'),path)
 if data.get('firstFailures'):print(inline(data['firstFailures']))
 return data
def content(path,d):
 # Tokens are substituted after parsing JSON, including keys in the media map.
 def expand(v):
  if isinstance(v,str):return v.replace('{{task}}',d['task']).replace('{{branch}}',d['branch'])
  if isinstance(v,list):return [expand(i) for i in v]
  if isinstance(v,dict):return {expand(k):expand(i) for k,i in v.items()}
  return v
 return expand(read(path))

def fill(d,extra):
 # A content pack can be applied repeatedly. Identity and retest history stay in the registry.
 if 'platforms' in extra:set_scope(d,extra['platforms'])
 if d.get('noPlanfix'):need(not extra.get('planfix') and not extra.get('planfixInfo'),'Planfix отключён для задачи')
 fields={'title','summary','planfix','planfixInfo','branch','frontend','backend','date','decision','verdict','recap','questions',
         'controlMedia','comparisons','tests','quickTests','references','provenance'}
 unknown=set(extra)-fields-{'issues','checks','media','platforms'}
 need(not unknown,'Неизвестные поля '+', '.join(sorted(unknown)))
 for name,meta in extra.get('media',{}).items():
  d['evidence'].pop(name,None)
  register_media(d,{name:meta})
 if 'planfix' in extra and extra['planfix']!=d.get('planfix'):d.pop('planfixInfo',None)
 if 'questions' in extra:
  need(isinstance(extra['questions'],list),'Передайте список вопросов')
  # A replacement also supersedes questions imported as legacy HTML sections.
  from lxml.html import fragment_fromstring
  sections=d.get('sections',{})
  for key,section in list(sections.items()):
   if section.get('full') and 'question' in fragment_fromstring(section['full']).classes:
    del sections[key]
 for name in fields.intersection(extra):d[name]=extra[name]
 for name in ['checks','issues']:
  items={x['id']:x for x in d[name]}
  updated=extra.get(name,[])
  need(len({x['id'] for x in updated})==len(updated),'Дублирующийся ID '+name)
  for x in updated:
   need('layout' not in x,'Нужны данные карточки без встроенного HTML')
   if name=='issues' and x['id'] in items:
    need(items[x['id']]['anchor']==x['anchor'],'Нельзя менять якорь зарегистрированного бага')
   items[x['id']]=x
  d[name]=list(items.values())
 check(d)
 return d

def main():
 if sys.argv[1:2]==['hub']:
  import hub
  return hub.main(sys.argv[2:])
 p=argparse.ArgumentParser(description='Локальные проверки и Markdown. Команды сервера — qa.py hub --help')
 version_file=ROOT/'qa-acceptance'/'VERSION'
 p.add_argument('--kit-version',action='version',version=text(version_file).strip() if version_file.exists() else 'unknown',help='Показать версию комплекта')
 p.add_argument('command',choices='doctor summary status checkpoint init assign add save bank plan run cycle build record update-bug import-retest import-run diff verify'.split())
 p.add_argument('--task');p.add_argument('--title');p.add_argument('--release');p.add_argument('--quick',action='store_true')
 p.add_argument('--branch',default='Не подтверждена');p.add_argument('--planfix',default='')
 p.add_argument('--platforms',help='pc,mobile,a14,a16, all или auto')
 p.add_argument('--no-planfix',action='store_true',help='Запретить работу с Planfix для задачи')
 p.add_argument('--ports',help='Порты локального стенда для doctor');p.add_argument('--sdk',type=Path)
 p.add_argument('--checkout',default=str(ROOT.parent/'frontend'))
 p.add_argument('--existing',action='store_true',help='Обновить отчёт или перенести имеющийся HTML по фактам')
 p.add_argument('--html',action='store_true',help='Режим совместимости с прежним генератором HTML')
 p.add_argument('--reviewed',action='store_true',help='После сверки ручных изменений пересобрать Markdown из базы')
 # Old build commands may address the current file, but cannot create a numbered copy.
 p.add_argument('--version',type=int,help='Известная версия при первом переносе в Markdown')
 p.add_argument('--retest',metavar='RUN_ID',help=argparse.SUPPRESS)
 p.add_argument('--file',type=Path);p.add_argument('--out',type=Path,help='Папка ранее созданного отчёта')
 p.add_argument('--bug');p.add_argument('--platform',choices=PLATFORMS);p.add_argument('--build');p.add_argument('--status',choices=STATUSES);p.add_argument('--note',default='');p.add_argument('--proof',type=Path,action='append',default=[])
 p.add_argument('--stage',choices=['prepare','tests','desktop','mobile','report'])
 p.add_argument('--next',dest='next_action',default='')
 a=p.parse_args();cmd=a.command;k=a.task
 if a.no_planfix and a.planfix:raise ValueError('Выберите --no-planfix или --planfix')
 if a.platforms is not None:need(a.platforms.strip() and cmd in ('doctor','init','save','build','cycle','plan','run'),'Здесь нельзя менять платформы')
 if a.no_planfix or a.planfix:need(cmd in ('doctor','init','save','build','cycle'),'Здесь нельзя менять режим Planfix')
 if cmd in ('summary','doctor'):
  import diagnostics
  if cmd=='summary':
   need(a.file,'Укажите --file с логом или JSON Vitest')
   result=diagnostics.summary(a.file)
  else:
   d=load(k) if k else {}
   scope=platform_scope(a.platforms) if a.platforms else d.get('platforms')
   result=diagnostics.doctor(a.checkout,scope,a.no_planfix or d.get('noPlanfix'),a.sdk,a.ports)
  print(inline(result));return
 if a.retest is not None:
  code(a.retest)
  a.existing=True
 if a.existing:need(cmd in ('build','cycle'),'Обновление всего отчёта доступно через build')
 if a.release:
  import mdreport
  if not re.fullmatch(mdreport.TAG,a.release):code(a.release)
 if a.html:need(cmd in ('build','cycle','verify','update-bug'),'Здесь нельзя выбрать HTML')
 if a.reviewed:need(cmd=='build' and a.existing and not a.html,'После сверки используйте build --existing --reviewed')
 if a.out:need(a.html,'Markdown сохраняется только в папке задачи')
 if cmd in ('add','save','import-retest','import-run'):need(a.file,'Нужен --file')
 if cmd in ('save','update-bug'):need(a.version is None and not a.out,'В этом режиме нельзя выбирать версию или путь отчёта')
 if cmd not in ('bank','plan','run','import-run'):need(k,'Укажите --task')
 if cmd in ('status','checkpoint'):
  if cmd=='status' and not source(k).is_file():
   path=current_report({'task':k,'title':''})
   if path.is_file():
    print(inline(dict(task=k,report=str(path),source=None)))
    return
  d=load(k)
  track=source(k).parent/'progress.json'
  progress=read(track) if track.is_file() else {'task':k,'stages':{}}
  if cmd=='checkpoint':
   need(a.stage and a.note and a.note.strip(),'Укажите --stage и --note')
   progress['stages'][a.stage]=dict(time=stamp(),build=a.build or d.get('frontend'),note=a.note,next=a.next_action)
   progress['last']=a.stage
   save(track,progress)
   print(inline({'task':k,'saved':a.stage,'next':a.next_action}));return
  pending=[c['id'] for c in d['checks'] if any(
   c.get('cells',{}).get(key,{}).get('status','unknown') in ('unknown','blocked','partial')
   for key in d['platforms'])]
  path=current_report(d)
  print(inline(dict(progress,report=str(path) if path.is_file() else None,release=d.get('release'),branch=d['branch'],frontend=d.get('frontend'),backend=d.get('backend'),
        platforms=list(d['platforms']),mode=d.get('platformMode','explicit'),noPlanfix=d.get('noPlanfix',False),
        checks=len(d['checks']),issues=len(d['issues']),retests=len(d['retests']),pending=len(pending),firstPending=pending[:10])))
  return
 if cmd=='init':
  need(a.title and k,'Нужны --task и --title')
  need(not source(k).exists(),'Задача уже создана')
  need(not a.planfix or a.planfix.startswith('https://'),'Проверьте адрес Planfix')
  d=dict(schema=1,task=k,title=a.title,release=a.release,branch=a.branch,planfix=a.planfix,
         noPlanfix=a.no_planfix,date=stamp()[:10],checks=[],issues=[],tests=[],retests=[],comparisons=[],evidence={})
  set_scope(d,a.platforms or 'auto')
  write_source(d)
  (source(k).parent/'evidence').mkdir(exist_ok=True)
  return
 elif cmd in ('add','assign','import-retest','record','update-bug'):
  d=None if cmd=='update-bug' and not source(k).exists() else load(k)
  if cmd=='assign':
   need(a.release,'Укажите релиз или «none»');d['release']=None if a.release=='none' else a.release
  elif cmd=='add':
   extra=content(a.file,d)
   if 'platforms' in extra:set_scope(d,extra['platforms'])
   if d.get('noPlanfix'):need(not extra.get('planfix') and not extra.get('planfixInfo'),'Planfix отключён для задачи')
   register_media(d,extra.get('media',{}))
   for field in ['summary','decision','frontend','backend','recap','provenance','references','controlMedia','quickTests','planfixInfo']:
    if field in extra:d[field]=extra[field]
   d.setdefault('questions',[]).extend(extra.get('questions',[]))
   for field in ['checks','issues','tests','comparisons']:d[field].extend(extra.get(field,[]))
  else:
   import history
   if cmd in ('record','update-bug'):
    import uuid,base64
    need(a.bug and a.platform and a.build and a.status and a.note and a.note.strip(),'Укажите --bug, --platform, --build, --status и --note')
    attachments=[]
    for path in a.proof:
     ext=path.suffix.lower()
     typ={'.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.mp4':'video/mp4'}.get(ext)
     need(typ and path.stat().st_size<=32*1024*1024,'Проверьте формат файла и размер до 32 МБ')
     attachments.append(dict(name=path.name,src='data:'+typ+';base64,'+base64.b64encode(path.read_bytes()).decode('ascii')))
    item=dict(uid=str(uuid.uuid4()),bug=a.bug,platform=a.platform,status=a.status,build=a.build,note=a.note,time=stamp(),proof=attachments)
    if cmd=='update-bug':
     import mdreport
     if a.html:
      need(not mdreport.path_for(d or {'task':k,'title':''}).exists(),'Активный отчёт уже в Markdown')
      import build
      build.update_bug(k,d,item)
     else:mdreport.update_bug(k,d,item)
     return
    history.merge(d,dict(task=k,schema='yg-retest-1',entries=[item]))
   else:history.merge(d,read(a.file))
  write_source(d)
  if cmd=='record':return
 elif cmd=='import-run':
  payload=read(a.file)
  need(payload.get('schema')=='yg-regression-1','Неизвестный формат прогона')
  valid={(c['id'],p) for d in registry() for c in regression_cases(d) for p in c['platforms']}
  need(payload['rows'] and payload['build'].strip(),'Нет результатов или сборки')
  need(all((c['id'],c['platform']) in valid and c['platform'] in PLATFORMS and c['status'] in ('pass','fail','blocked','skip') for c in payload['rows']),'Проверьте сценарии и статусы')
  save(BANK/'runs'/('manual-'+hashlib.sha256(a.file.read_bytes()).hexdigest()[:16]+'.json'),payload)
 elif cmd in ('cycle','build','save','diff','verify'):
  import mdreport
  if cmd=='diff' or a.html:import build
  d=load(k)
  if a.html:need(not mdreport.path_for(d).exists(),'Активный отчёт уже в Markdown')
  if cmd=='diff':print(json.dumps(build.diff(d),ensure_ascii=False,indent=2))
  elif cmd=='verify' and not a.html:
   path=mdreport.path_for(d)
   meta,_=mdreport.parse(mdreport.decode(path.read_bytes()),k,version=a.version)
   need(meta.get('Релиз')==(d.get('release') or None),'Проверьте привязку релиза')
   print(path)
  elif cmd=='verify':build.verify(report_data(d),a.version,a.out)
  else:
   if cmd=='cycle':print('cycle теперь только собирает отчёт. Для прогона используйте run.')
   extra=content(a.file,d) if a.file else {}
   if a.platforms:
    need('platforms' not in extra,'Укажите платформы один раз')
    set_scope(d,a.platforms)
   if a.no_planfix:d['noPlanfix']=True
   if a.planfix:
    need('planfix' not in extra,'Укажите ссылку один раз')
    if d.get('noPlanfix'):d.pop('planfixInfo',None)
    d['noPlanfix']=False
    extra['planfix']=a.planfix
   if extra:fill(d,extra)
   else:check(d)
   if cmd=='save':
    write_source(d)
    print('Сохранено без отчёта',source(k))
    return
   if not a.html:
    mdreport.build(d,a.existing,a.version,a.reviewed)
    return
   build.publish(report_data(d),a.version,a.out,a.existing)
   if a.file or a.platforms or a.no_planfix or a.planfix:write_source(d)
   package(registry())
  return
 ds=registry()
 if cmd in ('plan','run'):
  need(a.release or k,'Укажите --release или --task')
  ds=[d for d in ds if (not k or d['task']==k) and (not a.release or str(d['release'])==a.release)]
  scope=platform_scope(a.platforms) if a.platforms else None
  ds=[d for d in ds if any(selected_cases(d,a.quick,scope))]
  need(ds,'Нет назначенных сценариев для этого прогона. Проверьте задачу, релиз, платформы и режим.')
  auto=run_tests(ds,a.checkout,a.quick) if cmd=='run' else None
  name=('task-'+code(k) if k else 'release-'+code(a.release))+('-quick' if a.quick else '-full')
  if scope:name+='-'+'-'.join(scope)
  package(ds,name,a.quick,auto,scope)
  if auto and auto['status'] in ('error','fail'):raise SystemExit(1)
 else:package(ds)
if __name__=='__main__':
 try:main()
 except (OSError,ValueError,KeyError,TypeError,sp.SubprocessError) as err:sys.exit('QA: '+str(err))
