"""Exercise new tasks without writing any records to the actual registry."""
import struct,zlib
import shutil,subprocess,sys,tempfile,json,datetime
from pathlib import Path
P=Path(__file__).resolve().parent.parent
def read(f):return json.loads(f.read_text('utf8'))
def invoke(*args,bad=False):
 if args[0] in ('build','update-bug','verify'):args=(*args,'--html')
 r=subprocess.run([sys.executable,'qa.py',*args],cwd=tmp,text=True,capture_output=True,encoding='utf8',env={**__import__('os').environ,'PYTHONIOENCODING':'utf8'})
 if (r.returncode!=0)!=bad:raise AssertionError(str(args)+r.stdout+r.stderr)
 return r.stdout
def write(d):
 f=tmp/'data.json';f.write_text(json.dumps(d,ensure_ascii=False),encoding='utf8');return str(f)

def check_retest_view():
 # A newer event on one client must not mark the entire bug as fixed.
 sys.path.insert(0,str(P))
 from compact import retest_rows,retest_link,timeline,fold_media,el
 issue=dict(id='T-1',platforms=['pc','mobile','a14'],summary='Первичный факт',variants={'all':dict(reproduced='Повторяется')})
 def entry(key,status,when):
  return dict(platform=key,bug='T-1',status=status,time=when,build='T',note='Тест')
 records=[entry('pc','Повторяется','2026-01-08T12:00:00+03:00'),
          entry('pc','Исправлен','2026-01-08T10:00:00Z'),
          entry('mobile','Заблокирован','2026-01-08T11:00:00Z')]
 data=dict(initialDate='2026-01-01',date='2026-01-08',platforms={'pc':'ПК','mobile':'Веб','a14':'Android 14'},retests=records)
 current,older=retest_rows(data,issue)
 assert older==records[:1] and current=={'pc':records[1],'mobile':records[2],'a14':None}
 card=el('<article id="demo"><div class="bug-label"></div></article>')
 retest_link(card,current)
 assert [x.text for x in card.xpath('.//*[@class="rt-badge pass"]/span')]==['ПК']
 assert 'Заблокирован' in card.text_content() and 'Без ретеста' in card.text_content()
 panel=timeline(data,issue,current,older)
 assert len(panel.xpath('./section'))==3 and 'Было «Повторяется»' in panel.text_content()
 assert '01.01.2026' in panel.findtext('./details[@class="rt-initial"]/summary')
 assert len(panel.xpath('./details[@class="rt-earlier" and not(@open)]/section'))==1
 # Historical templates keep paired galleries and overlay controls adjacent.
 legacy=el('<main><h4>Телефон</h4><div class="gallery pair phones"><button class="picture"></button></div><details class="diff"></details><figure class="film"></figure></main>')
 fold_media(legacy)
 assert legacy.xpath('./details[@data-media and not(@open)]/summary/span/text()')==['Телефон','2']
 assert legacy.xpath('.//details[@class="diff"]/preceding-sibling::*[1][contains(@class,"gallery")]')

check_retest_view()
with tempfile.TemporaryDirectory() as folder:
 tmp=Path(folder)
 for f in ['qa.py','history.py','build.py','compact.py','diagnostics.py','mdreport.py']:shutil.copy2(P/f,tmp/f)
 shutil.copytree(P/'templates',tmp/'templates')
 invoke('init','--task','PC','--title','Учебный ПК','--platforms','pc','--no-planfix')
 sample=read(P/'examples/content.json')
 sample['checks'][0]['cells']={'pc':sample['checks'][0]['cells']['pc']}
 sample['recap']['scope']='Только ПК'
 sample['issues'][0].pop('environment')
 invoke('save','--task','PC','--file',write(sample))
 invoke('save','--task','PC','--file',write(sample))
 assert not (tmp/'Отчёты').exists() and not (tmp/'regression').exists()
 assert len(read(tmp/'tasks/PC/results.json')['issues'])==1
 assert json.loads(invoke('status','--task','PC'))['report'] is None
 invoke('build','--task','PC','--existing',bad=True)
 invoke('build','--task','PC','--retest','first',bad=True)
 invoke('build','--task','PC','--out',str(tmp/'copy'),bad=True)
 assert not (tmp/'Отчёты').exists() and not (tmp/'copy').exists()
 invoke('build','--task','PC')
 pc=tmp/'Отчёты/PC — Учебный ПК/PC-Report.html'
 # Windows may use a short TEMP path while the CLI resolves its long name.
 assert pc.samefile(json.loads(invoke('status','--task','PC'))['report'])
 assert 'Отчёт v' not in pc.read_text('utf8')
 invoke('build','--task','PC','--out',str(tmp/'copy'),bad=True)
 assert not (tmp/'copy').exists()
 assert all(t['platforms']==['pc'] for t in read(tmp/'regression/index.json')['cases'])
 assert read(tmp/'regression/index.json')['cases'][1]['criterionId']=='PC-C-01'
 invoke('init','--task','DEMO','--title','Учебный пример','--branch','sample')
 invoke('build','--task','DEMO','--file',str(P/'examples/content.json'))
 report=tmp/'Отчёты/DEMO — Учебный пример/DEMO-Report.html'
 assert 'QA-DEMO-001' in report.read_text('utf8') and '{{task}}' not in report.read_text('utf8')
 # The next tests have their own registry, independent from the example.
 tmp2=tmp/'clean'
 tmp2.mkdir()
 for name in ['qa.py','history.py','build.py','compact.py','diagnostics.py','mdreport.py']:shutil.copy2(P/name,tmp2/name)
 shutil.copytree(P/'templates',tmp2/'templates')
 tmp=tmp2
 for k in ['999001','999002']:
  invoke('init','--task',k,'--title','Тестовый пример','--release','34','--platforms','all')
  invoke('checkpoint','--task',k,'--stage','prepare','--note','стенд готов','--next','lint')
  invoke('status','--task',k)
  assert read(tmp/'tasks'/k/'progress.json')['stages']['prepare']['next']=='lint'
  invoke('build','--task',k)
  folder=tmp/'Отчёты'/(k+' — Тестовый пример')
  assert [f.name for f in folder.iterdir()]==[k+'-Report.html']
  c=dict(id='C-1',name='Открыть меню',actions='Нажать кнопку',expected='Есть меню',smoke=True,cells={'pc':dict(status='pass',detail='Открылось')})
  invoke('add','--task',k,'--file',write({'checks':[c]}))
  invoke('add','--task',k,'--file',write({'checks':[c]}),bad=True)
 assert len(read(tmp/'regression/index.json')['cases'])==2
 invoke('plan','--release','34','--quick')
 assert len(read(tmp/'regression/release-34-quick.json')['cases'])==2
 invoke('assign','--task','999001','--release','none')
 invoke('plan','--release','34')
 assert len(read(tmp/'regression/release-34-full.json')['cases'])==1
 media={};ev=tmp/'tasks'/k/'evidence'
 for n,view in [(11,'web'),(15,'web'),(16,'web'),(12,'app'),(17,'app'),(18,'app')]:
  name=k+'-screen-'+str(n)+'.png';media[name]=dict(view=view,caption='Тестовое вложение')
  def chunk(kind,data):
   return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data))
  w,h=(448,930) if n>16 else (400,180)
  pix=bytes([35+n*4,105,167])*w
  (ev/name).write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,2,0,0,0))+chunk(b'IDAT',zlib.compress((b'\0'+pix)*h))+chunk(b'IEND',b''))
 variants={s:dict(steps=['Открыть проект с двумя участниками и создать новую задачу.','Перейти в список задач и выбрать созданную запись.','Нажать кнопку действий справа от названия.'],expected='Откроется меню с командами «Изменить» и «Скопировать ссылку».',actual='После нажатия кнопка меняет цвет. Меню с доступными действиями не появляется.',reproduced='При повторном нажатии результат тот же.') for s in ('all','web','app')}
 b=dict(id='QA-'+k+'-001',anchor='b1',summary='Воспроизвелось на ПК и Android 14.',priority='P1',severity='Major',title='В списке задач не открывается меню действий с записью',owner='Событие нажатия перехватывает строка списка. Меню можно открыть со страницы задачи.',environment={'Ветка':'sample','Браузер':'Тестовый браузер, масштаб 100%','Система':'Android 14'},envPlatforms={'Система':'app','Браузер':'web'},criterion='C-1',platforms=['pc','a14'],variants=variants,side='front',attachments=list(media))
 invoke('add','--task',k,'--file',write(dict(issues=[b],media=media,comparisons=[dict(title='Меню',design='M1',ref=11,actual=12,boxA=[0,0,300,129],boxB=[0,0,300,129],issues=['b1'],note='Тест')])))
 invoke('build','--task',k)
 t=dict(uid='example-1',time=datetime.datetime.now(datetime.timezone.utc).isoformat(),platform='pc',bug=b['id'],status='Исправлен',note='Пример',proof=[],build='A')
 def imp(bad=False):invoke('import-retest','--task',k,'--file',write(dict(schema='yg-retest-1',entries=[t],task=k)),bad=bad)
 imp();imp()
 t['status']='Повторяется';imp(True)
 assert len(read(tmp/'tasks'/k/'results.json')['retests'])==1
 invoke('record','--task',k,'--bug',b['id'],'--platform','a14','--build','B','--status','Повторяется','--note','Пример с вложением','--proof',str(ev/name))
 assert len(read(tmp/'tasks'/k/'results.json')['retests'])==2
 # Completed retests and corrections use one stable path, even for old CLI calls.
 target=folder/(k+'-Report.html')
 assert list(folder.iterdir())==[target]
 first=target.read_bytes()
 invoke('build','--task',k,'--version','2',bad=True)
 invoke('build','--task',k,'--existing')
 invoke('import-run','--file',write(dict(schema='yg-regression-1',build='build',rows=[dict(id=b['id'],platform='pc',status='fail')])))
 invoke('verify','--task',k)
 assert target.read_bytes()!=first and list(folder.iterdir())==[target]
 prev=target.stat().st_mtime_ns
 invoke('build','--task',k,'--retest','second-run')
 invoke('build','--task',k)
 assert target.stat().st_mtime_ns==prev
 assert not list(target.parent.glob('*.zip')) and not list(target.parent.glob('*-QA-*.html'))
 for _ in range(2):invoke('build','--task',k,'--file',write({'issues':[b],'questions':[{'text':'Что считается результатом?'}]}))
 state=read(tmp/'tasks'/k/'results.json')
 assert len(state['issues'])==1 and len(state['retests'])==2 and len(state['questions'])==1
 # Leaving out questions preserves imported data. An explicit list replaces it.
 from qa import fill
 old=dict(state,sections={'old':{'full':'<article class="item question"><h3>Вопрос</h3></article>'},
                          'keep':{'full':'<article class="info"><p>Описание</p></article>'}})
 fill(old,{'summary':'Правка текста'})
 assert 'old' in old['sections'] and old['questions']==state['questions']
 for questions in ([{'text':'Как раскрывается название?'}],[]):
  replaced=fill(dict(old,sections=old['sections'].copy()),{'questions':questions})
  assert replaced['questions']==questions and list(replaced['sections'])==['keep']
  assert replaced['retests']==state['retests']
 invoke('build','--task',k,'--file',write({'recap':{'risks':[['missing','Тест']]}}),bad=True)
 assert read(tmp/'tasks'/k/'results.json')==state
 # Stand-only findings stay visible without entering the verdict or the defect counts.
 from lxml import html
 def render_group(issues,risks):
  payload=dict(issues=issues,recap=dict(decision='Принять',risks=risks))
  invoke('build','--task',k,'--file',write(payload))
  page=target
  return html.fromstring(page.read_text('utf8'))
 tech=dict(b,technical=True)
 doc=render_group([tech],[['b1','Проблема тестового стенда']])
 assert doc.xpath('//h2/@id')[:3]==['technical','design','qa']
 assert doc.xpath('//nav/a[@href="#technical"]/text()')==['Стенд'] and doc.xpath('//h2[@id="technical"]/text()')==['Технические замечания']
 assert not doc.xpath('//*[@class="bug-impact"]') and 'Стенд' not in doc.get_element_by_id('overview').text_content()
 assert 'Принять' in doc.get_element_by_id('overview').text_content()
 assert doc.xpath('//*[@class="numbers"]/div[span="дефектов"]/b/text()')==['0'] and not doc.xpath('//*[@class="numbers"]/a[@href="#technical"]')
 assert 'Багов с записями' not in doc.get_element_by_id('overview').text_content()
 assert 'Повторяется' in doc.get_element_by_id('b1').text_content()
 invoke('build','--task',k,'--file',write(dict(issues=[dict(tech,incidental=True)])),bad=True)
 invoke('build','--task',k,'--file',write(dict(issues=[dict(tech,technical='false')])),bad=True)
 def another(n,other):
  return dict(b,id='QA-'+k+'-00'+str(n),anchor='b'+str(n),incidental=other,attachments=[],visual=False)
 doc=render_group([tech,another(2,False),another(3,True)],[['b1','Стенд'],['b2','Продукт']])
 assert doc.xpath('//h2/@id')[:3]==['dev','other','technical']
 assert doc.xpath('//*[@class="bug-impact"]/text()')==['Продукт'] and doc.xpath('//*[@id="b2"]//*[@class="bug-impact"]')
 assert doc.xpath('//*[@class="numbers"]/a[@href="#dev" or @href="#other"]/b/text()')==['1','1']
 assert doc.xpath('//*[contains(@class,"outcome")]/strong/text()')==['Принять'] and len(doc.xpath('//table/tbody'))==1
 assert not render_group([b],[]).xpath('//*[@id="technical"]')
 # Planfix is a dated, read-only snapshot. It is independent of the QA verdict and release assignment.
 pf='https://example.planfix.ru/task/'
 ticket=pf+k
 snapshot=dict(asOf='2026-01-15',type='Фича',status='Разработка',release='v1.2.0',releaseUrl=pf+'111',
               summary='Открыть <меню> & выбрать пункт',note='Уточнение',commentUrl=ticket+'/?comment=123',
               related=[['Фронтенд №112',pf+'112'],['Баг №113',pf+'113']])
 invoke('build','--task',k,'--file',write(dict(planfix=ticket,planfixInfo=snapshot,references=[['Повтор',ticket],['Макет','https://example.org/design']])))
 def info():
  page=html.fromstring(target.read_text('utf8'))
  assert not page.xpath('//details[.//a[contains(@href,"planfix")]]')
  return [page] if page.xpath('//*[@class="task-meta"]/*[.="Фича" or .="В работе" or .="Разработка"]') else []
 block,=info()
 assert block.xpath('.//a[starts-with(@href,"https://")]/@href')==[ticket,pf+'111',ticket+'/?comment=123',pf+'112',pf+'113','https://example.org/design']
 assert all(t in block.text_content() for t in ['15.01.2026','Разработка','Фича','v1.2.0',snapshot['summary'],'Уточнение'])
 assert not block.xpath('.//a[.="Повтор"]') and not block.xpath('.//меню') and snapshot['summary'] in block.get_element_by_id('overview').text_content()
 # One shared image stays reachable across checks. Older unassigned proofs remain available.
 shots=[k+'-screen-13.png',k+'-screen-14.png']
 for image in shots:shutil.copyfile(ev/name,ev/image)
 controls=[dict(title='Первый пример',files=shots[:1]),dict(title='Второй пример',files=shots[1:])]
 with_proof=dict(c,proofFiles=shots)
 invoke('build','--task',k,'--file',write(dict(checks=[with_proof])),bad=True)
 invoke('build','--task',k,'--file',write(dict(checks=[with_proof],media={n:dict(caption='Учебный снимок') for n in shots},controlMedia=controls)))
 page=html.fromstring(target.read_text('utf8'))
 assert page.xpath('//*[@class="case-details"]//figure/@id')==['shot-13','shot-14']
 assert not page.xpath('//*[@id="media" or @class="album" or @class="print" or @class="full-md" or contains(@class,"zip-")]')
 assert page.xpath('//*[@id="b1-web"]/details[@data-media]/*[@class="gallery"][1]/figure/@id')==['shot-11','shot-15','shot-16']
 assert not page.xpath('//nav/a[@href="#media"]')
 other=dict(c,id='C-2',proofFiles=shots[:1])
 invoke('build','--task',k,'--file',write(dict(checks=[dict(c,proofFiles=shots[:1]),other])))
 partial=html.fromstring(target.read_text('utf8'))
 assert len(partial.xpath('//*[@id="shot-13"]'))==1 and partial.xpath('//*[@class="shared-file"]/@href')==['#shot-13']
 assert partial.xpath('//details[@class="more-proofs"]//figure/@id')==['shot-14']
 invoke('build','--task',k,'--file',write(dict(checks=[with_proof])))
 if '--browser' in sys.argv:
  # Exercise the reusable UI only with synthetic content from this temporary registry.
  standalone=tmp/'standalone'
  standalone.mkdir()
  for module in ('qa.py','history.py','build.py','compact.py','diagnostics.py','mdreport.py'):
   shutil.copyfile(tmp/module,standalone/module)
  detached=standalone/target.relative_to(tmp)
  detached.parent.mkdir(parents=True)
  shutil.copyfile(target,detached)
  status=json.loads(subprocess.check_output([sys.executable,'-X','utf8','qa.py','status','--task',k],cwd=standalone))
  assert detached.samefile(status['report']) and status['source'] is None
  subprocess.run([sys.executable,'qa.py','update-bug','--html','--task',k,'--bug',b['id'],'--platform','pc','--build','C','--status','Исправлен','--note','Проверка в HTML'],cwd=standalone,check=True)
  assert not (standalone/'tasks').exists() and 'Проверка в HTML' in detached.read_text('utf8')
  subprocess.run(['node',str(P/'tests/template.cjs'),str(pc),str(report),str(target),str(detached),str(pc.parents[2]/'regression/index.html')],check=True)
 assert read(tmp/'tasks'/k/'results.json')['release']=='34'
 saved=target.read_bytes()
 for values in [dict(releaseUrl='javascript:void(0)'),dict(commentUrl=pf+'123?comment=123'),dict(asOf='2026-02-30'),
                dict(related=[['Баг','https://external.example/task/11']]),dict(email='private')]:
  invoke('build','--task',k,'--file',write(dict(planfixInfo=dict(snapshot,**values))),bad=True)
 invoke('build','--task',k,'--file',write(dict(planfix=pf+'101',planfixInfo=snapshot)),bad=True)
 assert target.read_bytes()==saved
 invoke('build','--task',k,'--file',write(dict(planfixInfo=dict(asOf='2026-01-16',status='В работе'))))
 assert 'В работе' in info()[0].text_content() and 'v1.2.0' not in info()[0].text_content()
 invoke('build','--task',k,'--file',write(dict(planfixInfo=None,references=[])))
 assert not info() and 'Planfix №'+k in target.read_text('utf8')
 # History remains complete when a nonstandard device case leaves regression.
 scope=tmp/'tasks'/k/'regression-scope.json'
 scope.write_text(json.dumps({'nonDefaultDeviceCases':[b['id']]}),encoding='utf8')
 for mode in ['quick','full']:
  invoke('plan','--task',k,*(['--quick'] if mode=='quick' else []))
  planned=read(tmp/'regression'/('task-'+k+'-'+mode+'.json'))['cases']
  assert b['id'] not in [r['id'] for r in planned] and k+'-C-1' in [r['id'] for r in planned]
 invoke('verify','--task',k)
 assert list(folder.iterdir())==[target]
 invoke('build','--task',k,'--existing','--file',write({'title':'Уточнённое название','questions':[]}))
 assert 'Уточнённое название' in target.read_text('utf8') and len(list((tmp/'Отчёты').glob(k+' — *')))==1
 page=html.fromstring(target.read_text('utf8'))
 assert not page.xpath('//h2[@id="design"]') and 'Что считается результатом?' not in page.text_content()
 book=json.loads(page.get_element_by_id('registry').text)
 assert 'version' not in book and len(book['issues'])==3 and len(book['retests'])==2
 invoke('build','--task',k,'--retest','third-run')
 invoke('build','--task',k,'--retest','second-run')
 assert list(folder.iterdir())==[target] and not (tmp/'tasks'/k/'report-runs.json').exists()
 assert len(read(tmp/'tasks'/k/'results.json')['retests'])==2
 (ev/name).write_bytes(b'broken')
 invoke('build','--task',k,bad=True)
 # A saved test, an existing HTML and a known issue are three distinct conditions.
 key='WEB-4'
 invoke('init','--task',key,'--title','Учебная задача','--platforms','pc','--no-planfix')
 draft=read(P/'examples/content.json')
 draft['checks'][0]['cells']={'pc':draft['checks'][0]['cells']['pc']}
 draft['issues'][0]['priority']='P3'
 draft['issues'].append(dict(draft['issues'][0],id='QA-WEB-4-002',anchor='b2',priority='P4'))
 data=tmp/'tasks'/key/'results.json'
 invoke('save','--task',key,'--file',write(draft))
 single=['--task',key,'--bug','QA-WEB-4-001','--platform','pc','--status','Исправлен','--build','A','--note','Результат <новый>']
 invoke('update-bug',*single,bad=True)
 assert not read(data)['retests'] and not list((tmp/'Отчёты').glob(key+'*'))
 invoke('record',*single)
 assert len(read(data)['retests'])==1 and not list((tmp/'Отчёты').glob(key+'*'))
 invoke('build','--task',key)
 # Recreate the old naming scheme with synthetic data, including the legacy registry ID.
 folder=tmp/'Отчёты'/(key+' — Учебная задача')
 stable=folder/(key+'-Report.html')
 mark=b'<script id="registry" type="application/json">{'
 assert stable.read_bytes().count(mark)==1
 for n in (2,10):
  (folder/f'{key}-Report-v{n}.html').write_bytes(stable.read_bytes().replace(mark,mark+f'"version":{n},'.encode()))
 assert stable.samefile(json.loads(invoke('status','--task',key))['report'])
 stable.unlink()
 latest=folder/(key+'-Report-v10.html')
 assert latest.samefile(json.loads(invoke('status','--task',key))['report'])
 invoke('build','--task',key,'--version','2',bad=True)
 other_files={f:f.read_bytes() for f in folder.iterdir() if f!=latest}
 before=latest.read_bytes()
 original_data=read(data)
 second=['--task',key,'--bug','QA-WEB-4-002','--platform','pc','--status','Повторяется','--build','B','--note','Пункт <два>']
 invoke('update-bug',*second,'--retest','new-run',bad=True)
 invoke('update-bug',*second,'--bug','QA-WEB-4-099',bad=True)
 assert latest.read_bytes()==before and read(data)==original_data
 invoke('update-bug',*second)
 updated=latest.read_bytes()
 assert updated!=before and len(other_files)==1 and len(list(folder.iterdir()))==2
 assert all(f.read_bytes()==v for f,v in other_files.items())
 def outside_card(blob):
  page,registry=blob.split(b'<script id="registry"',1)
  left,right=page.split(b'data-code="QA-WEB-4-002"')
  return left,right.split(b'</article>',1)[1],registry.split(b'</script>',1)[1]
 assert outside_card(updated)==outside_card(before)
 assert 'Пункт <два>' in html.fromstring(updated.decode('utf8')).get_element_by_id('b2-history').text_content()
 after=read(data)
 assert after['retests'][:-1]==original_data['retests'] and after['retests'][-1]['bug']=='QA-WEB-4-002'
 assert dict(after,retests=original_data['retests'])==original_data
 invoke('verify','--task',key)
 invoke('save','--task',key,'--file',write(dict(summary='Закончена проверка')))
 assert latest.read_bytes()==updated
 invoke('build','--task',key,'--existing')
 invoke('build','--task',key,'--retest','third')
 assert 'Пункт <два>' in html.fromstring(latest.read_text('utf8')).get_element_by_id('b2-history').text_content()
 assert 'version' not in json.loads(html.fromstring(latest.read_text('utf8')).get_element_by_id('registry').text)
 invoke('update-bug',*single)
 invoke('verify','--task',key)
 assert set(folder.iterdir())=={latest,*other_files} and all(f.read_bytes()==v for f,v in other_files.items())
 print('OK: save without HTML, record only, update one issue in v10, preserve other cards and older files')
 print('OK: init, add, deduplication, release/quick, assign, compare, media, retest, conflict, run import, stable report path, technical findings, cache, validation and content updates')
