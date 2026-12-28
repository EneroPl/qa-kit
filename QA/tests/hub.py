"""Offline QA Bot contract. No workstation secrets, production addresses or actual browser."""
from contextlib import redirect_stdout,redirect_stderr
from copy import deepcopy
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import history
import hub
import qa


def reject(fn,*args,**kwargs):
    try:
        fn(*args,**kwargs)
    except qa.Problem as exc:
        return str(exc)
    raise AssertionError('Expected rejection')


with patch.dict(os.environ,{'QA_HUB_URL':'https://unrelated.invalid'},clear=True):
    assert hub.configured_url()==hub.DEFAULT=='https://48.102.180.57'
    assert '/start' in hub.PAIR and '/pair' not in hub.PAIR
for invalid in ('http://example.invalid','https://user@host','https://host/path','https://host#x',
                'https://host?next','http://127.0.0.1.other.invalid','https://host:99999'):
    reject(hub.origin,invalid)
assert hub.origin('http://[::1]:8123') and hub.origin('https://example.invalid')
sample='qa_'+secrets.token_urlsafe(24)
for platform,module in [('darwin','keyring.backends.macOS'),('linux','keyring.backends.SecretService')]:
    records={}
    class Memory:
        def get_password(self,name,user):
            return records.get((name,user))
        def set_password(self,name,user,value):
            records[name,user]=value
    with patch.object(hub,'sys',SimpleNamespace(platform=platform)), \
         patch.dict(sys.modules,{module:SimpleNamespace(Keyring=Memory)}):
        hub.credential('https://example.invalid',sample)
        assert hub.credential('https://example.invalid')==sample
        assert not hub.credential('https://example.invalid:8443')
        assert all(k[0].startswith('QA Bot:') for k in records)
if sys.platform=='win32':
    with tempfile.TemporaryDirectory() as folder,patch.object(Path,'home',return_value=Path(folder)):
        hub.credential('https://example.invalid',sample)
        path,=Path(folder).rglob('*.dpapi')
        assert sample.encode() not in path.read_bytes()
        assert hub.credential('https://example.invalid')==sample and not hub.credential('https://other.invalid')
        reject(hub.dpapi,path.read_bytes(),b'other',False)


class Bot(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass
    def answer(self,status,data,mime='application/json'):
        raw=data if isinstance(data,bytes) else hub.packed(data)
        self.send_response(status)
        if status==302:
            self.send_header('Location',s.url+'/forbidden')
        self.send_header('Content-Length',str(len(raw)))
        self.send_header('Content-Type',mime)
        self.end_headers()
        self.wfile.write(raw)
    def do_GET(self):
        s.calls.append(self.path)
        if self.headers.get('Authorization')!='Bearer '+s.token:
            return self.answer(401,{})
        if hasattr(s,'docs'):
            if self.path=='/api/reports':
                keys=('id','task','rid','tag','date','source')
                return self.answer(200,[{k:v for k,v in row.items() if k in keys} for row in s.docs.values()])
            for key,row in s.docs.items():
                if self.path=='/api/reports/'+key:
                    return self.answer(200,{k:row[k] for k in ('id','task','rid','tag','date')})
                if self.path=='/api/reports/'+key+'/report.json':
                    return self.answer(200,dict(row,**getattr(s,'override',{})))
                name=self.path.rsplit('/',1)[-1]
                if self.path=='/api/reports/'+key+'/media/'+name and name in s.images:
                    return self.answer(200,s.images[name],'image/jpeg')
        if self.path=='/api/requests/unreported?limit=2&after=901':
            entry=dict(bug='904',task='901',release='800',revision=s.id,title='Bug: date',
                       description='Example\npassword: test\nSecond',extra='not part of the contract')
            return self.answer(200,dict(total=1,items=[entry],next=None))
        if self.path=='/api/requests/unreported?limit=5&bug=904':
            return self.answer(200,dict(total=0,items=[],next=None,scope=dict(bug='904',task='901',release='800'),
                                        existing=[dict(bug='904',id=s.id,item='PF-904')]))
        if self.path=='/api/requests/unreported?limit=1&task=901':
            return self.answer(200,dict(total=1,items=[],next='904',scope=dict(task='901',release='800'),
                                        existing=[dict(bug='904',id=s.id,item='PF-904')]))
        if self.path=='/api/requests/unreported?limit=1&after=904&task=901':
            entry=dict(bug='905',task='901',release='800',revision=s.id,title='Bug: time',description='Example')
            return self.answer(200,dict(total=1,items=[entry],next=None,scope=dict(task='901',release='800'),existing=[]))
        if self.path=='/api/requests/unreported?limit=5&task=902':
            return self.answer(200,dict(total=0,items=[],next=None))
        if self.path==s.base+'/items/PF-904':
            return self.answer(200,dict(id='PF-904',planfixId='904',kind='bug',summary='Date'))
        if self.path.startswith('/api/requests/'):
            key=self.path.split('/')[-1]
            return self.answer(200,{'id':s.id}) if key in s.saved and s.receipts else self.answer(404,{})
        if self.path==s.base+'/items/B-01':
            return self.answer(200,dict(s.row,kind=s.kind))
        if self.path==s.base+'/media/'+s.filename:
            return self.answer(200,s.image,'image/jpeg')
        if self.path==s.base+'/report.json':
            return self.answer(200,{'id':s.id,'items':[dict(s.row,kind='bug'),dict(kind='design')]})
        return self.answer(404,{})
    def do_POST(self):
        s.calls.append(self.path)
        raw=self.rfile.read(int(self.headers.get('Content-Length','0')))
        auth=self.headers.get('Authorization')
        if self.path=='/api/pair':
            assert not auth and not self.headers.get('Cookie') and self.headers.get_content_type()=='application/json'
            if not s.code or json.loads(raw)['code']!=s.code:
                return self.answer(401,{})
            s.code=None
            s.token='qa_'+secrets.token_urlsafe(24)
            return self.answer(200,{'token':s.token})
        if auth!='Bearer '+s.token:
            return self.answer(401,{})
        if self.path in ('/api/requests/unreported','/api/requests/unreported?bug=904','/api/requests/unreported?task=901'):
            card=json.loads(raw)
            if card['bug']=='905':
                return self.answer(409,{})
            if card['summary']=='Date':
                return self.answer(503,{})
            return self.answer(200,dict(id=s.id,bug=card['bug'],task='901',release='800'))
        if self.path==s.base+'/open':
            return self.answer(200,{'url':s.link})
        if self.path!='/api/reports':
            return self.answer(404,{})
        key=self.headers['Idempotency-Key']
        assert 12<=len(key)<=100
        s.keys.append(key)
        if s.status:
            return self.answer(s.status,{'error':s.token})
        if self.headers.get_content_type()=='application/json':
            report=json.loads(raw)
        else:
            mime=self.headers['Content-Type'].encode()
            parts=list(BytesParser(policy=default).parsebytes(b'Content-Type: '+mime+b'\r\n\r\n'+raw).iter_parts())
            assert [p.get_param('name',header='content-disposition') for p in parts]==['report']+['file']*len(s.files)
            assert not parts[0].get_filename()
            report=json.loads(parts[0].get_payload(decode=True))
            assert {p.get_filename():p.get_payload(decode=True) for p in parts[1:]}==s.files
        if key in s.saved and s.saved[key]!=report:
            return self.answer(409,{})
        s.saved[key]=report
        if report['issues']:
            s.row=report['issues'][0]
        if s.lose:
            self.close_connection=True
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        return self.answer(201,{'id':s.id})


s=SimpleNamespace(calls=[],keys=[],saved={},token='',id=secrets.token_hex(16),status=None,
                  code=secrets.token_urlsafe(24),kind='bug',lose=False,receipts=True)
s.base='/api/reports/'+s.id
s.image=b'\xff\xd8\xff'+bytes(20)
s.filename=hub.digest(s.image)+'.jpg'
s.files={'one.jpg':s.image,'two.mp4':b'0000ftypisom'+bytes(20)}
example=json.loads((ROOT/'examples/desktop.json').read_text('utf8'))
offline=dict(unavailable='Учебная проверка транспорта без независимого исполнителя.')
example['supervision']=offline
store={}
def vault(url,token=None):
    if token:
        store[url]=token
    return store.get(url)



def exercise_supplements(run_cli,c):
    """A synthetic calendar acceptance. No external service or user evidence."""
    # Task 901 stands in for the 10 + SPAN-09 production regression.
    meta=dict(task='901',rid='800',tag='test.1',branch='canary',frontend='ui-123',backend='api-456')
    def doc(n,**overrides):
        report=dict(meta,id=f'{n:032x}',date=f'2026-01-{n:02d}T00:00:00.000Z',
                    checks=[],items=[],decision='Нужна доработка. SPAN-01/pc',retests=[])
        report.update(overrides)
        return report
    def cell(status,detail):
        return dict(status=status,detail=detail)
    def check(i):
        return dict(id=f'SPAN-{i:02d}',name='Общий календарь' if i==9 else f'Пункт {i}',
                    expected='Виден период',cells=dict(pc=cell('pass','Период показан'),
                                                       mobile=cell('pass','Период показан')))
    raw=[b'\xff\xd8\xff'+bytes([i])*20 for i in range(10)]
    images={hub.digest(blob)+'.jpg':blob for blob in raw}
    attachments=[dict(name=name,mime='image/jpeg',device='pc',label=f'Снимок {i}')
                 for i,name in enumerate(images)]
    bug=dict(id='B-01',kind='bug',criterion='SPAN-01',priority='P2',severity='Minor',
             title='Теряется период',actual='Период обрезан',summary='Общий календарь исключён. Период обрезан.',
             systems=[dict(platform='pc',deviceType='desktop')],attachments=attachments,
             platforms=['pc'],history=['Повторяется'])
    question=dict(kind='developer',id='Q-01',title='Как API выбирает календарь?',summary='На второй учётке нет ответа.')
    retest=dict(bug='B-01',platform='pc',status='Повторяется',systemIndex=0,note='Обрезан',build='ui-123')
    base=doc(2,checks=[check(i) for i in range(1,12) if i!=9],items=[bug,question],retests=[retest],
             context='Общий календарь исключён. API на второй учётке уточнить.\nSPAN-02 ограничен.\nSPAN-10 ограничен.')
    base['checks'][0]['cells']['pc']=cell('fail','Период обрезан')
    base['checks'][1]['cells']['mobile']=cell('blocked','Недоступен режим SPAN-02')
    base['checks'][-2]['cells']['pc']=cell('partial','Ограничение SPAN-10')
    more=doc(3,decision='Быстрая проверка. Пройдено 1.',checks=[
        dict(id='SPAN-03',name='Пункт 3',cells=dict(pc=cell('pass','Дополнительная сверка')))])
    other=[doc(4,branch='stage'),doc(5,frontend='ui-other'),doc(6,backend='other'),
           doc(7,rid='801',tag='test.2'),doc(8,task='902'),doc(9,source='planfix')]
    s.docs={r['id']:r for r in [doc(1),base,more,*other]}
    linked=hub.item(c,base['id'],'B-01',criterion=True)
    assert linked['sourceCheck']['id']=='SPAN-01' and 'cells' not in linked['sourceCheck']
    assert 'SPAN-10' not in str(linked)
    reject(hub.item,c,base['id'],'Q-01')
    s.images=images
    prior=s.files
    s.files=images
    payload=dict(requestKey=secrets.token_hex(16),supervision=offline,facts=dict(task='901',release='test.1',branch='canary',
        frontend='ui-123',backend='api-456',mode='supplement',checks=[check(9)]))
    def execute(action,request=payload):
        return run_cli([action],hub.packed(request))
    start=len(s.keys)
    before=len(s.calls)
    reject(hub.send,c,payload,{},None,approved=False)
    assert len(s.calls)==before
    assert execute('send')[2] and len(s.keys)==start
    preview,_,error=execute('preview')
    assert not error,error
    assert 'handoff' not in preview
    assert preview['base']==base['id'] and preview['additions']==[more['id']]
    assert preview['checks']==11 and preview['files']==10 and preview['issues']==1
    assert preview['coverage']['required']==22 and preview['coverage']['passed']==19
    assert preview['coverage']['verdict']=='fix' and preview['removed']==['Общий календарь исключён.']
    assert not preview['missing'] and preview['review']
    assert not any('/media/' in path for path in s.calls[before:])
    assert not any(r['id'] in path for path in s.calls[before:] for r in other[3:])
    payload['continuation']=dict(review=preview['review'])
    for override in (dict(task='777'),dict(tag='test.2'),dict(rid='802'),dict(id='a'*32)):
        s.override=override
        assert execute('send')[2] and len(s.keys)==start
    del s.override
    original=base['decision']
    base['decision']+=' · SPAN-12/pc unknown без наблюдения'
    incomplete=execute('preview')[0]
    assert incomplete['missing'] and not incomplete['review'] and execute('send')[2]
    base['decision']=original
    saved=base['checks'][0].pop('expected')
    for action in ('preview','send'):
        problem=execute(action)[2]
        assert problem and 'SPAN-01/pc' in problem and len(s.keys)==start,problem
    base['checks'][0]['expected']=saved
    saved=base['checks'][1].pop('expected')
    assert execute('preview')[0]['missing'] and execute('send')[2]
    base['checks'][1]['expected']=saved
    conflict=deepcopy(payload)
    conflict['facts']['issues']=[dict(id='B-01',title='Совсем другой дефект',actual='Факт')]
    assert execute('send',conflict)[2] and len(s.keys)==start
    explicit=deepcopy(payload)
    explicit['continuation'].update(base=base['id'],additions=[more['id']])
    assert execute('preview',explicit)[0]['base']==base['id']
    excluded=deepcopy(payload)
    excluded['facts']['checks'][0]['cells']['mobile']=cell('blocked','Нет доступа')
    blocked=execute('preview',excluded)[0]
    assert not blocked['removed'] and 'Общий календарь исключён' in blocked['context']
    excluded['continuation']['resolved']={'SPAN-09':['Общий календарь исключён.']}
    assert execute('preview',excluded)[2]
    first=next(iter(images))
    s.images=dict(images)
    s.images[first]=b'\xff\xd8\xff'+bytes(30)
    assert 'SHA-256' in execute('send')[2]
    del s.images[first]
    assert execute('send')[2] and len(s.keys)==start
    s.images=images
    base['tag']='wrong'
    assert execute('send')[2] and len(s.keys)==start
    base['tag']=meta['tag']
    s.docs[more['id']]=dict(more,checks=[check(4)])
    assert execute('send')[2] and len(s.keys)==start
    s.docs[more['id']]=more
    bad=deepcopy(payload)
    bad['facts']['frontend']='missing'
    assert execute('send',bad)[2] and len(s.keys)==start
    import supervisor
    reviewed=deepcopy(payload)
    del reviewed['supervision']
    proof=dict(independent=True,stamp=supervisor._transition(reviewed,'result')['stamp'],findings=[])
    reviewed['supervision']=supervisor._transition(dict(reviewed,answer=proof),'result',sources={'T':'test'},readings={})['supervision']
    stale=deepcopy(reviewed)
    stale['facts']['checks'][0]['cells']['pc']['detail']='Другое наблюдение.'
    assert execute('send',stale)[2] and len(s.keys)==start
    before=len(s.calls)
    with patch.object(hub,'open_browser') as browser:
        result,_,err=execute('send',reviewed)
        assert not err and result['saved'] and result['reportUrl'].endswith('/r/'+s.id+'/'),err
        browser.assert_called_once()
    assert len(s.keys)==start+1 and sum('/media/' in path for path in s.calls[before:])==10
    text=Path(result['handoff']['path']).read_text('utf8')
    assert all(word in text for word in ('Общий календарь','SPAN-02','SPAN-10','B-01'))
    assert 'Общий календарь исключён' not in text
    sent=s.saved[s.keys[-1]]
    assert sent['recap']['decision'].startswith('Нужна доработка.')
    checks={row['id']:row for row in sent['checks']}
    assert len(sent['checks'])==len(checks)==11 and checks['SPAN-09']==check(9)
    assert checks['SPAN-03']['cells']['pc']['detail']=='Дополнительная сверка'
    assert checks['SPAN-03']['cells']['mobile']['detail']=='Период показан'
    assert checks['SPAN-02']['cells']['mobile']['status']=='blocked'
    assert checks['SPAN-10']['cells']['pc']['status']=='partial'
    assert 'Общий календарь исключён' not in str(sent)
    assert 'API на второй учётке' in sent['context'] and 'без повторного прогона' in sent['context']
    assert sent['questions'][0]['id']=='Q-01' and sent['retests']==[retest]
    retained,=sent['issues']
    assert retained['id']=='B-01' and retained['summary']=='Период обрезан.'
    assert [(a['file'],a['label'],a['device']) for a in retained['attachments']]==[
        (a['name'],a['label'],a['device']) for a in attachments]
    latest=doc(10,checks=sent['checks'],items=[dict(retained,kind='bug',attachments=attachments),question],
               context=sent['context'],retests=sent['retests'],decision=sent['recap']['decision'])
    s.docs[latest['id']]=latest
    repeat,_,err=execute('send')
    assert not err and repeat['unchanged'] and repeat['id']==latest['id'] and len(s.keys)==start+1
    assert repeat['handoff']['bugs']==1
    assert execute('preview')[0]['unchanged']
    # A separate acceptance can turn green only after its last real gap closes.
    gap=doc(12,checks=[check(9)],context='На телефоне недоступен просмотр. API на второй учётке уточнить.',
            decision='Приёмка остаётся открытой. SPAN-09/mobile blocked')
    gap['checks'][0]['cells']['mobile']=cell('blocked','Нет доступа')
    s.docs[gap['id']]=gap
    case=deepcopy(payload)
    case['facts']['checks']=[dict(id='SPAN-09',cells={'mobile':cell('pass','Виден период')})]
    case['continuation']=dict(resolved={'SPAN-09':['На телефоне недоступен просмотр.']})
    legacy=execute('preview',case)[0]
    assert legacy['missing'] and not legacy['review'] and legacy['coverage']['verdict']=='other'
    case['continuation']['plan']=[history.scenario_plan(check(9))]
    summary=execute('preview',case)[0]
    assert summary['coverage']['verdict']=='ok' and summary['coverage']['passed']==2
    assert 'недоступен просмотр' not in summary['context'] and 'API на второй' in summary['context']
    assert len(s.keys)==start+1
    # Public bot documents expose the matrix, not the original input plan.
    def roundtrip(facts,changes,*,legacy=True):
        saved=hub.md.publication(dict(meta,mode='full',**facts))
        decision=saved['recap']['decision']
        if legacy:  # Earlier versions kept matrix metadata without the audit marker.
            decision=decision.replace(' Аудит не завершён.','')
        previous=doc(14,checks=saved['checks'],decision=decision)
        s.docs={previous['id']:previous}
        request=dict(facts=dict(payload['facts'],checks=changes))
        return execute('preview',request)[0]
    complete=[check(i) for i in range(1,8)]
    facts=dict(plan=[history.scenario_plan(row) for row in complete],checks=deepcopy(complete[:6]))
    for row in facts['checks']:
        row['cells']['pc']=cell('blocked','Сессия недоступна')
    missing=roundtrip(facts,complete[:6])
    assert missing['checks']==7 and missing['coverage']['required']==14
    assert missing['coverage']['verdict']=='other' and 'SPAN-07' in missing['decision']
    assert roundtrip(facts,complete)['coverage']['verdict']=='ok'
    assert roundtrip(facts,complete,legacy=False)['coverage']['verdict']=='other'
    cond=dict(role='Читатель',precondition='Общий календарь')
    facts=dict(plan=[dict(history.scenario_plan(complete[0]),**cond),history.scenario_plan(complete[1])],
               checks=deepcopy(complete[:2]))
    facts['checks'][0]['role']='Редактор'
    facts['checks'][1]['cells']['pc']=cell('blocked','Ожидаем доступ')
    assert roundtrip(facts,complete[1:2])['coverage']['verdict']=='other'
    assert roundtrip(facts,[dict(complete[0],**cond),complete[1]])['coverage']['verdict']=='ok'
    facts['checks'][0].update(cond)
    facts['checks'][0]['cells']['pc']=cell('blocked','Нет доступа')
    assert roundtrip(facts,complete[:2])['coverage']['verdict']=='other'
    facts['checks'][0]['cells']['pc']=cell('na','Нет доступа')
    assert roundtrip(facts,complete[1:2])['coverage']['verdict']=='other'
    assert len(s.keys)==start+1
    del s.docs,s.images
    s.files=prior


def exercise_cases(run_cli,c):
    """Two training tasks. All POSTs go to this test's loopback server."""
    def scenario(n):
        return dict(id=f'C-{n}',name=f'Смена цвета {n}',actions=[f'Выберите цвет {n}.','Сохраните.'],
                    expected=f'Виден цвет {n}.',cells={'pc':{'status':'pass','detail':'Цвет виден.'}})
    task=dict(task='901',release='800',title='Палитра',branch='canary',frontend='build-45',
              backend='test-server',casePreparation='Подготовьте пустую палитру.',
              checks=[scenario(n) for n in range(1,7)])
    def send(data,files=None):
        data=dict(data,supervision=offline)
        command=['send']+(['--media-stdin'] if files else [])
        raw=hub.media_input(data,files) if files else hub.packed(data)
        before=len(s.keys)
        result,_,err=run_cli(command,raw)
        assert not err and result['saved'] and len(s.keys)==before+1
        return s.saved[s.keys[-1]],result

    pristine=deepcopy(task)
    sent,_=send(task)
    assert pristine==task
    cards=sent['testCases']
    assert set(cards)=={'preparation','cases'} and len(cards['cases'])==5
    assert cards['cases'][0]==dict(id='C-1',title='Смена цвета 1',
                                   steps=task['checks'][0]['actions'],expected='Виден цвет 1.')
    assert cards['preparation']==task['casePreparation']
    assert sent['checks']==task['checks'] and sent['branch']=='canary'
    selected=['C-6','C-4','C-3','C-2','C-1']
    first=dict(id='B1',title='Пропал цвет',actual='Цвет исчезал.',expected='Цвет сохраняется.',
               criterion='C-1',platforms=['pc'],steps='1. Выберите цвет.\n2. Сохраните.',
               environment='canary',variants={'ios':dict(steps=['Непроверенная платформа'])})
    second=dict(id='B2',title='Обрезано имя',planfixId=905,steps=['Введите длинное имя.'],
                platforms=['pc','android'],actual='Имя обрезано.',expected='Имя видно целиком.',
                variants={'android':dict(steps=['Откройте при 360 px.'],actual='Не виден край.')})
    two=dict(task,task='902',caseIds=selected,issues=[first,second],questions=[
        dict(id='Q1',text='Какой допустимый цвет?',to='design',reason='Требование неоднозначно.')])
    sent,_=send(two)
    bundle=sent['testCases']
    assert [r['id'] for r in bundle['cases']]==selected
    a,b=bundle['bugs']
    assert a==dict(issueId='B1',title=first['title'],steps=['Выберите цвет.','Сохраните.'],
                   expected=first['expected'],actual=first['actual'])
    assert b['planfixId']=='905' and b['issueId']=='B2' and '360 px' in b['steps'][-1]
    assert 'Не виден край.' in b['actual'] and 'Непроверенная платформа' not in str(bundle)
    assert not any(k in str(bundle) for k in ('canary','test-server','build-45','Q1','systems'))
    assert len(sent['questions'])==1 and len(sent['checks'])==6

    # The same content is present in multipart. Supplying a later Planfix ID
    # never changes the local issue ID, steps or original observation.
    linked=deepcopy(two)
    linked['issues'][0].update(planfixId='904',attachments=[
        dict(file='one.jpg',device='pc'),dict(file='two.mp4',device='pc')])
    multipart,_=send(linked,s.files)
    assert multipart['testCases']==dict(bundle,bugs=[dict(a,planfixId='904'),b])
    assert len(multipart['issues'][0]['attachments'])==2
    reject(hub.md.report,dict(two,mode='bug'))
    assert 'cases' not in hub.md.report(dict(two,mode='quick'))['testCases']
    assert 'cases' not in hub.md.report(dict(two,mode='regression'))['testCases']
    for edit in (dict(caseIds=['C-1']*5),dict(checks=task['checks'][:4]),
                 dict(casePreparation='Запустите canary.'),dict(caseIds=['C-1']*4+['unknown'])):
        incomplete,result=send(dict(task,**edit))
        assert result['caseWarning'] and not incomplete.get('testCases',{}).get('cases')
    duplicate=deepcopy(task['checks'][:5])
    duplicate[-1].update(actions=duplicate[0]['actions'],expected=duplicate[0]['expected'])
    assert not hub.md.report(dict(task,checks=duplicate)).get('testCases',{}).get('cases')
    duplicate.append(scenario(6))
    duplicate[4]['actions']=[step.upper() for step in duplicate[4]['actions']]
    assert hub.md.report(dict(task,checks=duplicate))['testCases']['cases'][-1]['id']=='C-6'
    blocked=deepcopy(task['checks'][:5])
    blocked[0]['cells']={'pc':'blocked'}
    assert not hub.md.report(dict(task,checks=blocked))['testCases'].get('cases')
    assert not hub.md.report(dict(task,casePreparation='Возьмите test-server.')).get('testCases',{}).get('cases')
    reject(hub.md.report,dict(task,issues=[dict(first,confirmed=False)]))
    for invalid in (dict(steps=[]),dict(actual='',summary='Пересказ'),
                    dict(planfixId='901'),dict(actual='Исправлен.'),dict(steps=['Открыть build-45.']),
                    dict(expected='Требуется сборка 21.')):
        report=hub.md.report(dict(task,issues=[dict(first,**invalid)]))
        assert not report['testCases'].get('bugs') and len(report['issues'])==1
    bare,notice=send(dict(task,issues=[dict(first,steps=[])]))
    assert 'B1' in notice['caseWarning'] and not bare['testCases'].get('bugs')

    # Additional materials must not invalidate a report close to the JSON limit.
    limit=len(hub.packed({k:v for k,v in hub.md.report(task).items() if k!='testCases'}))
    with patch.object(hub.md,'LIMIT',limit):
        only,result=send(task)
        assert result['caseWarning'] and 'testCases' not in only and only['checks']==task['checks']

    base=dict(task='902',rid='800',tag='test.1',id='a'*32,branch=task['branch'],frontend=task['frontend'],
        backend=task['backend'],date='2026-01-04T00:00:00.000Z',checks=sent['checks'],
        items=[dict(bug,kind='bug') for bug in sent['issues']],decision='Нужна доработка.',
        testCases=bundle,retests=[])
    s.docs={base['id']:base}
    s.images={}
    more=dict(facts=dict(task='902',release='800',mode='supplement',branch=task['branch'],
        frontend=task['frontend'],backend=task['backend'],checks=[scenario(7)],
        issues=[dict(first,planfixId='904')]))
    preview,_,err=run_cli(['preview'],hub.packed(more))
    assert not err and preview['review'] and preview['testCases']==dict(ids=selected,bugs=['B1','B2'])
    more['continuation']=dict(review=preview['review'])
    before=len(s.keys)
    local,_,err=run_cli(['preview','--handoff'],hub.packed(more))
    assert not err and len(s.keys)==before
    combined,delivery=send(more)
    assert delivery['handoff']==local['handoff']
    text=Path(delivery['handoff']['path']).read_text('utf8')
    assert all(x in text for x in ('Смена цвета 6','Смена цвета 7','B1','B2','№904','№905'))
    assert text.index('Смена цвета 6')<text.index('Смена цвета 4')<text.index('Смена цвета 7')
    assert text.count('### B1')==1 and 'Непроверенная платформа' not in text
    assert len(combined['checks'])==7
    assert combined['testCases']==multipart['testCases']
    assert combined['issues'][0]['planfixId']=='904'
    # A retest fact is not the original manifestation.
    retest=deepcopy(combined)
    retest['issues'][0]['actual']='Теперь цвет сохраняется.'
    assert hub.md.release_cases(retest,retest,[base])['bugs'][0]['actual']==first['actual']
    wrong=deepcopy(base)
    wrong['testCases']['bugs'][0]['title']='Другой баг'
    assert [r['issueId'] for r in hub.md.release_cases(retest,retest,[wrong])['bugs']]==['B2']
    del s.docs,s.images


def exercise():
    c=hub.Client(s.url)
    def send(data,files=None):
        return hub.send(c,data,files or {},None)
    reject(c.request,'GET','/api/releases')
    reject(c.request,'POST','/api/reports/inbox')
    reject(hub.send,c,{}, {},None)
    assert 'отключена' in reject(hub.send,c,example,{},None,approved=False)
    assert not s.calls and not list(Path.cwd().iterdir())
    def run_cli(args,line=b''):
        out=io.StringIO()
        err=io.StringIO()
        stream=io.TextIOWrapper(io.BytesIO(line))
        with patch.dict(os.environ,{'QA_KIT_ORIGIN':s.url}),patch.object(sys,'stdin',stream), \
             redirect_stdout(out),redirect_stderr(err):
            try:
                hub.main(args)
            except qa.Problem as exc:
                return None,err.getvalue(),str(exc)
        return json.loads(out.getvalue()),err.getvalue(),None
    initial=run_cli(['init'])[0]
    assert not initial['configured'] and initial['origin']==s.url
    command=['pair','--stdin']
    code=s.code
    for bad in ('',code[:-1],code+'x',sample,secrets.token_hex(32),'https://example.invalid'):
        result,err,problem=run_cli(command,(bad+'\n').encode())
        assert result is None and err.strip()==hub.PAIR_READY and problem
        assert not bad or bad not in err+problem
    assert code not in reject(hub.main,['pair',code])
    assert not s.calls
    result,err,problem=run_cli(command,(code+'\r\n').encode())
    assert result=={'paired':True} and not problem and err.strip()==hub.PAIR_READY
    assert run_cli(['init'])[0]['configured'] and store[s.url]==s.token
    old=s.token
    s.code=secrets.token_urlsafe(24)
    result,err,problem=run_cli(command,(s.code+'\n').encode())
    assert not err and result is None and '--replace' in problem and len(s.calls)==1
    replace=command+['--replace']
    result,err,problem=run_cli(replace,(code+'\n').encode())
    assert result is None and '401' in problem and code not in err+problem and store[s.url]==old
    with patch.object(sys,'stdin',SimpleNamespace(isatty=lambda:True)), \
         patch.object(hub.getpass,'getpass',return_value=s.code) as hidden, \
         patch.dict(os.environ,{'QA_KIT_ORIGIN':s.url}),redirect_stdout(io.StringIO()) as output:
        hub.main(replace)
        hidden.assert_called_once_with('\n'+hub.PAIR_READY+'\n')
        assert json.loads(output.getvalue())=={'paired':True}
    assert old!=s.token
    page=run_cli(['missing','--limit','2','--after','901'])[0]
    assert page==dict(total=1,next=None,items=[dict(bug='904',revision=s.id,task='901',release='800',
                                                   title='Bug: date',description='Example\nSecond')])
    reject(c.request,'GET',hub.MISSING+'?limit=2&secret=1')
    reject(c.request,'POST',hub.MISSING+'?limit=2')
    card=dict(bug='904',revision=s.id,summary='Line break')
    start=len(s.calls)
    assert run_cli(['backfill'],hub.packed(card))[2]
    for extra in (dict(systems=[]),dict(task='999'),dict(environment='stage'),dict(actual='password: q'),
                  dict(steps=['']),dict(revision='bad')):
        reject(hub.backfill,c,[card,dict(card,bug='905',**extra)])
    assert len(s.calls)==start
    reply=run_cli(['backfill','--approve'],hub.packed([card,dict(card,bug='905')]))[0]
    assert reply==dict(results=[dict(bug='904',id=s.id,saved=True),dict(bug='905',saved=False,status=409)],remaining=0)
    assert hub.backfill(c,dict(card,summary='Date'))['results'][0]['saved'] is True
    assert hub.backfill(c,dict(card,summary='Date',expected='Other'))['results'][0]['saved'] is None
    assert s.calls.count(hub.MISSING)==4
    scoped=run_cli(['missing','--bug','904'])[0]
    assert scoped['existing']==[dict(bug='904',id=s.id,item='PF-904')] and not scoped['items']
    assert run_cli(['missing','--task','902'])[2]
    assert run_cli(['missing','--task','901&bug=904'])[2]
    first=run_cli(['missing','--task','901','--limit','1'])[0]
    assert not first['items'] and first['next']=='904'
    second=run_cli(['missing','--limit','1','--after',first['next'],'--task','901'])[0]
    assert second['items'][0]['bug']=='905'
    assert run_cli(['backfill','--approve','--bug','905'],hub.packed(card))[2]
    for flag,number in [('--bug','904'),('--task','901')]:
        answer=run_cli(['backfill','--approve',flag,number],hub.packed(card))[0]
        assert answer['results'][0]['saved'] and s.calls[-1]==hub.MISSING+'?'+flag[2:]+'='+number
    with patch.object(hub,'credential',return_value=old):
        assert '401' in reject(hub.receipt,c,'a'*12)
    s.link=s.url+'/open#'+secrets.token_urlsafe(24)
    example['issues'][0]['planfixId']=904
    example['iosHandoff']={'host':'unknown'}
    with patch.object(hub,'open_browser') as browser:
        result=run_cli(['send'],hub.packed(example))[0]
        assert s.row['planfixId']=='904'
        page=s.url+'/r/'+s.id+'/'
        delivery=result.pop('handoff')
        ios=result.pop('iosHandoff')
        assert ios['count']==1 and 'B-01' in Path(ios['path']).read_text('utf8')
        assert 'iosHandoff' not in s.saved[s.keys[-1]]
        assert delivery['cases']==1 and delivery['bugs']==1 and delivery['gaps']==1
        assert 'handoff' not in s.saved[s.keys[-1]]
        text=Path(delivery['path']).read_text('utf8')
        assert 'Pixel 7' in text and '№904' in text and 'iPhone' in text
        assert all(x not in text for x in ('develop','demo API','demo 41','Q-01','3.34.0','вернуться жестом'))
        assert result==dict(saved=True,id=s.id,opened=True,reportUrl=page)
        assert s.saved[s.keys[-1]]['recap']['decision'].startswith('Нужна доработка.')
        before_calls=len(s.calls)
        for v in ('ok',' OK ','other'):
            assert 'C-01/pc' in reject(hub.send,c,dict(example,verdict=v),{},None)
        assert len(s.calls)==before_calls
        wrong=dict(example,recap={'decision':'Задача принята'},decision='Задача принята',summary='Задача принята')
        assert hub.md.report(wrong)['recap']==s.saved[s.keys[-1]]['recap']
        browser.assert_called_once_with(s.link)
        assert s.link not in str(result) and s.token not in str(result)
        browser.reset_mock()
        s.link='https://other.invalid/open#'+secrets.token_urlsafe(24)
        result=send(example)
        assert result['saved'] and not result['opened'] and s.keys[-1]==s.keys[-2]
        assert result['reportUrl']==page and s.link not in str(result)
        browser.assert_not_called()
        s.link=s.url+'/open#'+secrets.token_urlsafe(24)
        browser.side_effect=OSError(s.link)
        with patch.object(qa,'handoff_file',side_effect=OSError()):
            failure=send(example)
            assert failure['saved'] and not failure['opened'] and failure['handoffWarning']
        assert 'handoff' not in send(dict(example,handoff=False))
        browser.side_effect=None
        request=deepcopy(example)
        request['issues'][0]['attachments']=[{'file':'one.jpg','device':'android'}]
        request['questions'][0]['attachments']=[{'file':'two.mp4','device':'pc'}]
        frames=hub.media_input(request,s.files)
        decoded,files=hub.read_input(io.BytesIO(frames),True)
        assert files==s.files and decoded==request
        reject(hub.read_input,io.BytesIO(frames[:-1]),True)
        assert send(decoded,files)['saved']
        assert s.keys[-1]!=s.keys[-2]
        s.lose=True
        count=len(s.keys)
        assert send(decoded,files)['reportUrl']==page and len(s.keys)==count+1
        assert s.calls[-2]=='/api/requests/'+s.keys[-1] and s.keys[-1]==s.keys[-2]
        s.receipts=False
        result=send(example)
        assert result['saved'] is None and result['requestKey']==s.keys[-1] and len(s.keys)==count+2
        assert 'reportUrl' not in result
        s.lose=False
        s.receipts=True
        assert hub.receipt(c,result['requestKey'])==s.id
        confirmed=run_cli(['receipt'],hub.packed({'requestKey':result['requestKey']}))[0]
        assert confirmed==dict(saved=True,id=s.id,reportUrl=page) and len(s.keys)==count+2
        clean=dict(task='901',checks=[dict(id='C1',name='Icon',cells={'pc':'pass'})])
        reject(hub.md.report,clean)
        clean['checks'][0]['cells']['pc']=dict(status='pass',detail='Значок виден')
        import supervisor
        proof=dict(independent=True,stamp=supervisor._transition(clean,'result')['stamp'],findings=[])
        review=supervisor._transition(dict(clean,answer=proof),'result',sources={'T':'test'},readings={})['supervision']
        for flags in ([],['--approve']):
            result=run_cli(['send','--platforms','pc',*flags],hub.packed(dict(clean,supervision=review)))[0]
            assert result==dict(saved=True,id=s.id,opened=True,reportUrl=page)
        assert s.keys[-1]==s.keys[-2] and not s.saved[s.keys[-1]]['issues']
        # A retry and a second independent run may have exactly the same facts.
        before=len(s.saved)
        first,second=secrets.token_hex(16),secrets.token_hex(16)
        for key in (first,first,second):
            payload=dict(requestKey=key,facts=clean,supervision=review)
            result=run_cli(['send'],hub.packed(payload))[0]
            assert result['saved'] and s.keys[-1]==key
        assert len(s.saved)==before+2 and s.saved[first]==s.saved[second]
        assert 'requestKey' not in s.saved[first]
        requests=len(s.calls)
        assert 'Без разрешения' in run_cli(['backfill'],hub.packed(card))[2]
        assert len(s.calls)==requests
        dev=deepcopy(request)
        dev['featureDevelopment']=True
        dev['checks'][0]['cells']={p:dict(status='pass',detail='Синий') for p in ('pc','a17')}
        dev['recap']={'decision':'После исправления цвет сохраняется.'}
        dev['issues'][0].update(foundDuringDevelopment=True,developmentFix='Сохранили цвет.',
                                attachments=[dict(file='one.jpg',device='android',label='До'),
                                             dict(file='two.mp4',device='android',label='После')])
        dev['questions']=[]
        dev['retests']=[dict(bug='B-01',platform=p,build='42',note='Цвет синий',status='Исправлен',
                             system=dict(original,build='42'),conditionMet=True,expectedMet=True)
                        for p,original in zip(('pc','a17'),dev['issues'][0]['systems'])]
        previous=s.row
        result=run_cli(['send','--media-stdin'],hub.media_input(dev,s.files))[0]
        assert result['saved']
        text=Path(result['handoff']['path']).read_text('utf8')
        assert 'Цвет стал серым.' in text and 'Исправление подтверждено в ходе разработки' in text
        assert text.count('### B-01')==1 and 'Исправлен' in text
        item=hub.item(c,s.id,'B-01')
        assert item['foundDuringDevelopment'] and item['fixedDuringDevelopment']
        prepared,=s.saved[s.keys[-1]]['testCases']['bugs']
        assert prepared['actual']==dev['issues'][0]['actual'] and 'Цвет синий' not in str(prepared)
        assert item['actual']==dev['issues'][0]['actual'] and len(s.saved[s.keys[-1]]['retests'])==2
        assert [row['systemIndex'] for row in s.saved[s.keys[-1]]['retests']]==[0,1]
        android=s.saved[s.keys[-1]]['retests'][1]
        assert android['platform']=='android' and 'Android 17' in android['note']
        assert item['systems'][1]['osVersion']=='17'
        assert [a['label'] for a in item['attachments']]==['До','После']
        assert run_cli(['find',s.id,'--platform','android'])[0][0]['fixedDuringDevelopment']
        s.row=previous
    assert not list(Path.cwd().iterdir())
    row=hub.item(c,s.id,'B-01')
    assert row['id']=='B-01'
    s.kind='developer'
    reject(hub.item,c,s.id,'B-01')
    s.kind='bug'
    s.row['attachments']=[dict(name=s.filename,mime='image/jpeg',device='android')]
    paths=len(s.calls)
    reject(hub.download,c,s.id,'B-01','../other')
    assert len(s.calls)==paths
    view=hub.material(c,s.id,'B-01',s.filename)
    path=Path(view['path'])
    try:
        assert path.read_bytes()==s.image
    finally:
        hub.clear(view['handle'])
    assert not path.exists()
    s.image+=b'changed'
    reject(hub.download,c,s.id,'B-01',s.filename)
    doc=hub.document(c,s.id,'report.json')
    for criteria in [{'model':'Pixel 7','osVersion':'17'},{'platform':'pc','os':'Windows'}]:
        assert history.select(doc,criteria)[0]['id']=='B-01'
    assert not history.select(doc,{'model':'Pixel 7','os':'Windows'})
    s.status=503
    assert send(dict(example,title='New'))['saved'] is None
    assert not list(Path.cwd().iterdir())
    s.status=None
    changed=dict(example,title='Changed',requestKey=s.keys[0])
    for status in (409,401,302,413,415,422):
        s.status=status if status!=409 else None
        failed=send(changed)
        assert not failed['saved'] and str(status) in failed['reason']
        assert 'reportUrl' not in failed
        path,=Path.cwd().glob('*.md')
        # The Windows runner can expose a short path for the same temporary directory.
        reported=Path(failed['backup'])
        assert reported.is_absolute() and reported.samefile(path)
        text=path.read_text('utf8')
        assert s.token not in text and 'B-01' in text and 'Q-01' in text and 'Pixel 7' in text
        if status==409:
            assert send(changed)['backup']==failed['backup'] and len(list(Path.cwd().glob('*.md')))==1
        path.unlink()
    assert '/forbidden' not in s.calls and '/api/reports/inbox' not in s.calls
    assert s.calls.count('/api/pair')==3
    s.link=s.url+'/open#'+secrets.token_urlsafe(24)
    s.status=None
    with patch.object(hub,'open_browser'):
        exercise_cases(run_cli,c)
    exercise_supplements(run_cli,c)
    assert not list(Path.cwd().iterdir())


with ThreadingHTTPServer(('127.0.0.1',0),Bot) as server,tempfile.TemporaryDirectory() as home:
    s.url='http://127.0.0.1:'+str(server.server_port)
    worker=Thread(target=server.serve_forever,daemon=True)
    worker.start()
    original=Path.cwd()
    logs=io.StringIO()
    try:
        os.chdir(home)
        with tempfile.TemporaryDirectory() as output, patch.object(qa,'ROOT',Path(output)), \
             patch.object(hub,'credential',vault),redirect_stdout(logs),redirect_stderr(logs):
            exercise()
            assert all(p.name.startswith(('Task-Cases-','iOS-Check-')) for p in Path(output).iterdir())
        assert not logs.getvalue()
    finally:
        os.chdir(original)
        server.shutdown()
        worker.join()
print('OK: isolated QA Bot, pairing, revoked credentials, JSON, multipart, idempotency, receipt, open, filters, media integrity, backup')
print('OK: 10 + SPAN-09, full report, 10 original attachments, previous supplements, gaps, status and duplicate protection')
print('OK: release cases, late bug registration, original failures, five checks, supplement, JSON and media')
print('OK: automatic task file, full and unchanged supplements, fixed bugs, offline file errors independent of POST')
