"""Synthetic journal tests. No account, workspace data, production server or tracker."""
from copy import deepcopy
from contextlib import redirect_stdout
import io
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from threading import Thread
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import qa
import hub
import history
import journal as j
import journal_io as api
import mdreport as md

RID='a'*32
SOURCE=dict(id='S1',label='Календарь, пункт 4',revision='r2')
UNIT=dict(case='C1',platform='pc')
PC=dict(platform='pc',deviceType='desktop',browser='Firefox')
REPORT='/api/reports/'+RID
BASE=REPORT+'/journals'
SEARCH='/api/tasks/901/journals'
REVIEW=dict(id='b'*16,**UNIT,finding='Не было проверки формы.',cause='Проверили только время.',
            evidence='Видеозапись E1.',prevention='Проверить оба эффекта.',
            verification='Проверить дефектную и исправленную версии.')


def reject(fn,*args,**kwargs):
    try:
        fn(*args,**kwargs)
    except qa.Problem:
        return
    raise AssertionError('Expected journal rejection')


def example(mode='full',*,unit=UNIT):
    log=j.start(mode,task=901,sources=[SOURCE])
    j.record(log,'scope','Только ПК.',origin='user')
    j.record(log,'plan','Время сохранено.',source='S1',effect='time',**unit)
    j.record(log,'plan','Форма закрыта.',source='S1',effect='dialog',phase='transition',**unit)
    j.record(log,'setup','Редактор. Проверены web-42 и api-12.',system=PC,**unit)
    j.record(log,'action','Отпустили мышь.',**unit)
    assert j.measure(log,lambda:True,effect='dialog',phase='transition',**unit)
    j.record(log,'observe','В карточке 11:00.',effect='time',status='pass',evidence='E1',**unit)
    j.record(log,'cleanup','Исходное время восстановлено.')
    c=dict(id='C1',name='Перенос',expected='Время сохранено, форма закрыта.',
           actions=['Перенесите встречу.'],cells=dict(pc=dict(status='pass',detail='Форма не открывалась.')))
    facts=dict(mode=mode,task='901',title='Календарь',release='800',frontend='web-42',backend='api-12',
               branch='develop',checks=[c],handoff=False)
    if mode in ('full','regression'):
        facts['plan']=[dict(id='C1',platforms=['pc'],expected=c['expected'])]
    if 'bug' in unit:
        facts.update(issues=[dict(id='B1',title='Лишняя форма',criterion='C1',steps=['Перенести'],
                          expected='Формы нет.',actual='Открылась форма.',systems=[PC])],
                     selectedBugs=['B1'],retests=[dict(bug='B1',status='Исправлен',platform='pc',
                        system=PC,build='42',note='Форма не открылась.',conditionMet=True,expectedMet=True)])
    return dict(facts=facts,journal=log,requestKey=secrets.token_hex(16))


def prepare(data):
    return j.prepare(data,md.publication(data))


def control():
    generated=j.start('full',sources=[SOURCE],plan=[dict(id='C1',source='S1',role='Редактор',
                platforms=['pc','mobile'],expected='Время сохранено.',
                effects=[dict(id='form',expected='Форма закрыта.',phase='transition',platforms=['pc'])])])
    assert [(e['platform'],e['effect']) for e in generated['events'] if e['kind']=='plan']==[
            ('pc','main'),('pc','form'),('mobile','main')]
    planned=example()
    spec=planned['facts']['plan'][0]
    spec.update(source='S1',effects=[dict(id='dialog',phase='transition',expected='Форма закрыта.')])
    flow=planned['journal']=j.start('full',sources=[SOURCE],plan=[spec])
    j.record(flow,'action','Перенос.',**UNIT)
    j.measure(flow,lambda:True,effect='dialog',phase='transition',**UNIT)
    j.measure(flow,lambda:True,effect='main',phase='final',**UNIT)
    assert prepare(planned)['events'][-1]['status']=='pass'
    flow['events']=[e for e in flow['events'] if e.get('effect')!='dialog']
    reject(prepare,planned)
    data=example()
    trace=prepare(data)
    assert trace['complete'] and not any(e['kind']=='decision' for e in data['journal']['events'])
    assert not j.prepare({'facts':data['facts']},md.publication(data))
    assert not j.prepare(dict(data,journal=False),md.publication(data))
    doc=j.finish(trace,RID)
    assert api.analyze(doc)[0]['open']==[]
    for value in ('pass','fail','missing','snapshot','summary','wrong-attempt','unrelated'):
        case=deepcopy(data)
        events=case['journal']['events']
        observation=events[5]
        if value=='pass':
            assert prepare(case)['complete']
            continue
        if value=='fail':
            observation['status']='fail'
            reject(prepare,case)
            case['facts']['checks'][0]['cells']['pc']['status']='fail'
            reject(prepare,case)
            case['facts']['issues']=[dict(id='B1',criterion='C1',systems=[PC],title='Лишняя форма',actual='Открыта.')]
            assert api.analyze(j.finish(prepare(case),RID))[0]['failed']==['dialog']
            continue
        if value=='missing':
            del events[5]
        if value=='snapshot':
            observation['phase']='final'
        if value=='summary':
            observation['origin']='summary'
        if value=='wrong-attempt':
            observation['attempt']=2
        if value=='unrelated':
            observation['case']='C2'
        reject(prepare,case)
    # No artificial dialog check for unrelated features or approved alternatives.
    independent=example()
    for event in independent['journal']['events']:
        if event.get('effect')=='dialog':
            event.update(effect='duplicates',phase='final',text='Ровно один заказ.')
    assert prepare(independent)['complete']
    independent['journal']['events'].pop(5)
    reject(prepare,independent)
    permitted=example()
    permitted['journal']['events'][2]['text']='Открылась предусмотренная форма.'
    permitted['facts']['checks'][0]['expected']='Форма открыта по запросу пользователя.'
    permitted['facts']['plan'][0]['expected']=permitted['facts']['checks'][0]['expected']
    assert prepare(permitted)['complete']
    partial=example()
    partial['journal']['events'].pop(5)
    partial['facts']['checks'][0]['cells']['pc']['status']='partial'
    p=prepare(partial)
    assert not p['complete'] and j.summary(p)['gaps']
    repeated=example()
    log=repeated['journal']
    log['events'][5]['status']='fail'
    log['events'].pop()
    j.record(log,'change','Исправление обработчика в новой сборке.',**UNIT)
    j.record(log,'action','Перенесли ещё раз.',attempt=2,**UNIT)
    for effect,phase in [('dialog','transition'),('time','final')]:
        j.measure(log,lambda:True,effect=effect,phase=phase,attempt=2,**UNIT)
    j.record(log,'cleanup','Восстановлено.')
    assert api.analyze(j.finish(prepare(repeated),RID))[0]['failed']==['dialog']
    log['events'].pop(7)
    reject(prepare,repeated)
    for mode in ('bug','quick'):
        focused=example(mode,unit=dict(UNIT,bug='B1',systemIndex=0))
        decision=prepare(focused)['events'][-1]
        assert decision['system']==PC and decision['bug']=='B1' and decision['systemIndex']==0
        focused['journal']['events'][5]['systemIndex']=1
        reject(prepare,focused)
    for mode in ('full','quick','regression'):
        assert prepare(example(mode))['complete']
    devices=example()
    log=devices['journal']
    actions=[e for e in log['events'] if e.get('case')]
    for event in actions:
        event['systemIndex']=0
    log['events'][-1:-1]=[dict(e,systemIndex=1,at=j.now()) for e in actions]
    for event in log['events']:
        if 'at' in event:
            event['at']=log['started']
        if event['kind']=='setup' and event['systemIndex']==1:
            event['system']=dict(PC,browser='Chrome')
    assert len(api.analyze(j.finish(prepare(devices),RID)))==2
    split=deepcopy(devices)
    next(e for e in split['journal']['events'] if e['kind']=='observe' and e['systemIndex']==1)['status']='fail'
    split['facts']['checks'][0]['cells']['pc'].update(status='fail',detail='В Chrome открывается форма.')
    split['facts']['issues']=[dict(id='B1',criterion='C1',systems=[PC],title='Лишняя форма',actual='Открыта.')]
    reject(prepare,split)  # A Firefox card does not explain the failure in Chrome.
    split['facts']['issues'][0]['systems']=[dict(PC,browser='Chrome')]
    outcomes={e['systemIndex']:e for e in prepare(split)['events'] if e['kind']=='decision'}
    assert outcomes[0]['status']=='pass' and 'B1' not in outcomes[0]['text']
    assert outcomes[1]['status']=='fail' and 'B1' in outcomes[1]['text']
    log['events'].pop(-2)
    reject(prepare,devices)
    extra=example('supplement')
    merged=md.publication(example())
    merged['checks'].append(dict(merged['checks'][0],id='prior'))
    source='c'*32
    log=j.prepare(extra,merged,base=source)
    assert j.finish(log,RID)['base']==source and 'base' not in j.finish(log,source)
    assert not any(e.get('case')=='prior' for e in log['events'])
    reject(j.prepare,dict(extra,journal=dict(extra['journal'],base=RID)),merged,base=source)
    steps=[]
    auto=j.start('quick')
    j.perform(auto,lambda:steps.append(1),'Выбрать время.',**UNIT)
    assert steps==[1] and auto['events'][0]['origin']=='driver'
    reject(j.measure,auto,lambda:None,effect='time',phase='final',**UNIT)
    assert auto['events'][-1]['kind']=='gap'
    assert not j.measure(auto,lambda:False,effect='time',phase='final',**UNIT)
    assert not any('journal' in key for key in md.publication(data))
    for text in ('token=not-a-secret','X qa_'+'z'*32,'test@invalid.example','/Users/demo/file',
                 'https://example.invalid','<b>raw</b>','Authorization: Bearer fake','GET /api',
                 'user: prompt','+7 999 333 22 11','data:image/png;base64,xxx'):
        reject(j.record,log,'scope',text)
    reject(j.record,log,'action','Действие',**UNIT,serial='private')
    reject(j.record,log,'action','Действие',**UNIT,origin='guess')
    reject(j.record,log,'scope','Условие',source='unknown')
    reject(j.validate,dict(log,events=log['events']+[dict(log['events'][0],at=1)]))
    reject(j.validate,dict(log,events=[log['events'][0]]*3001))
    reject(j.validate,dict(log,events=[dict(log['events'][0],text='Я'*990)]*300))
    reject(j.validate_review,dict(REVIEW,evidence='token=private'))
    reject(prepare,dict(data,journal=dict(data['journal'],task='902')))
    reject(prepare,dict(data,journal=dict(data['journal'],mode='bug')))
    print('OK: original plan, actions, transition, retries, controls, evidence, retest scope and privacy')


def calendar_case():
    """Six synthetic scenarios, three clients, one defect across eleven cells."""
    inputs=example()
    facts=inputs['facts']
    facts.update(plan=[],checks=[],handoff={},iosHandoff={'host':'unknown'})
    log=inputs['journal']=j.start('full',task='901',sources=[SOURCE])
    j.record(log,'scope','Приёмка календаря.')
    j.record(log,'setup','Учебная сборка без изменения прокрутки.')
    secondary={}
    for case in ('CAL','DAY','SH','SW','ZOOM','FIT'):
        clients=['android','a17'] if case in ('ZOOM','FIT') else ['pc','android','a17']
        status='pass' if case in ('SW','FIT') else 'fail'
        expected='Видно утро.' if status=='fail' else 'Положение сохраняется.'
        detail='Показана ночь.' if status=='fail' else 'Положение сохранено.'
        if status=='fail' and case!='CAL':
            secondary[case]=list(clients)
        cells={}
        facts['plan'].append(dict(id=case,expected=expected,platforms=clients))
        facts['checks'].append(dict(id=case,name='Вход '+case,expected=expected,
                                    actions=['Открыть '+case],cells=cells))
        for p in clients:
            unit=dict(case=case,platform=p)
            cells[p]=dict(status=status,detail=detail,method='ui')
            j.record(log,'plan',expected,source='S1',effect='main',**unit)
            j.record(log,'action','Открыли расписание.',**unit)
            j.record(log,'observe',detail,status=status,effect='main',**unit)
    j.record(log,'cleanup','Учебная сессия закрыта.')
    facts['context']='Исправление пока не включено в проверенную сборку.'
    facts['issues']=[dict(id='B1',criterion='CAL',relatedChecks=secondary,title='Сетка открывается ночью',
                          steps=['Открыть расписание'],expected='Видно утро.',actual='Показана ночь.',
                          systems=[PC,dict(platform='android',osVersion='15'),dict(platform='a17')])]
    return inputs


def failure_control():
    source=calendar_case()
    facts=source['facts']
    report=md.publication(source)
    links=md.failure_summary(report)
    assert len(links)==11 and all(ids==['B1'] for ids in links.values())
    assert 'ZOOM/pc' not in links and 'DAY/a17' in links and 'SH/android' in links
    assert md.coverage(facts)['failed']==11 and 'unlinkedFailures' not in md.coverage(facts)
    trace=prepare(source)
    failed=[e for e in trace['events'] if e['kind']=='decision' and e['status']=='fail']
    assert trace['complete'] and len(failed)==11 and all('B1' in e['text'] for e in failed)
    assert len(report['issues'])==1 and report['recap']['decision'].startswith('Нужна доработка.')
    files=qa.prepare_handoffs(facts,report)
    no_files={k:v for k,v in facts.items() if k!='iosHandoff'}
    assert not qa.prepare_handoffs(dict(no_files,handoff=False),report)
    assert 'DAY · ПК, Android, Android 17' in md.fallback(report,'Недоступен учебный сервер.')
    task,summary=files['handoff']
    ios,assignment=files['iosHandoff']
    assert summary['bugs']==assignment['count']==1 and task.count('### B1')==ios.count('## B1')==1
    assert all('Вход '+key in task for key in ('DAY','SH','ZOOM'))
    assert 'Android 17' in ios and 'Показана ночь.' in ios and 'подтверждённых багов нет' not in task
    assert 'iosHandoff' not in qa.prepare_handoffs(dict(facts,iosHandoff={'host':'macos'}),report)
    assert 'iosHandoff' not in qa.prepare_handoffs(dict(facts,iosHandoff={'ios':'complete'}),report)
    partial=dict(facts,iosHandoff=dict(host='other',ios='partial',checked=['B1']))
    assert not qa.prepare_handoffs(partial,report)['iosHandoff'][1]['count']
    broken=deepcopy(source)
    broken['facts'].update(issues=[],questions=[dict(text='Что с поставкой?',to='developer')])
    assert len(md.coverage(broken['facts'])['unlinkedFailures'])==11
    reject(md.publication,broken)
    reject(md.task_assignment,facts,dict(report,issues=[]))
    reject(qa.prepare_handoffs,facts,dict(report,issues=[]))
    reject(j.prepare,source,dict(report,issues=[]))
    # Direct send must repeat preflight, including the journal and local documents.
    with tempfile.TemporaryDirectory() as scratch, patch.object(qa,'ROOT',Path(scratch)):
        root=Path(scratch)
        for cmd in (['preflight'],['task-handoff'],['ios-handoff','--platforms','android,a17','--host','other']):
            test=subprocess.run([sys.executable,'-B',str(ROOT/'qa.py'),*cmd],input=hub.packed(broken),
                                capture_output=True,cwd=root)
            assert test.returncode and b'CAL/pc' in test.stderr and not test.stdout
        assert not list(root.iterdir())
    bug=facts['issues'][0]
    one_missing=deepcopy(facts)
    one_missing['issues'][0]['relatedChecks']['DAY'].remove('android')
    one_missing['issues'].append(dict(id='B2',criterion='SH',title='Другое проявление',
                                      systems=[dict(platform='android',osVersion='15')],actual='Другая ошибка.'))
    assert md.coverage(one_missing)['unlinkedFailures']==['DAY/android']
    reject(md.publication,one_missing)
    for edit in (dict(relatedChecks={}),dict(relatedChecks={'SH':['android']}),
                 dict(relatedChecks={'SW':['pc']}),dict(criterion='SW',relatedChecks={}),
                 dict(systems=bug['systems'][:2]),dict(systems=[PC,dict(platform='a17')]),
                 dict(technical=True),dict(incidental=True),dict(confirmed=False)):
        reject(md.publication,dict(facts,issues=[dict(bug,**edit)]))
    mismatch=deepcopy(source)
    next(e for e in mismatch['journal']['events'] if e['kind']=='observe')['status']='pass'
    invalid_file=deepcopy(source)
    invalid_file['facts']['issues'][0]['steps']=[]
    for wrong in (broken,mismatch,invalid_file):
        with patch.object(hub.Client,'request') as request,patch.object(qa,'handoff_file') as save:
            reject(hub.send,hub.Client(),wrong,{},None)
            request.assert_not_called()
            save.assert_not_called()
    assert md.publication(dict(source,journal=False))['issues']
    reject(md.publication,dict(broken,journal=False))
    # Metadata survives a Bot round trip. Updating one platform does not remove another.
    base=dict(report,id=RID,rid='800',task='901',items=[dict(report['issues'][0],kind='bug')])
    fresh=dict(mode='supplement',checks=[dict(id='DAY',cells={'pc':dict(status='pass',detail='Видно утро.')})])
    merged,retained,_,_=history.combine([base],fresh,{})
    new=md.publication(merged,retained=retained,sources=[base])
    assert new['issues'][0]['relatedChecks']['DAY']==['android','a17']
    assert len(md.failure_summary(new))==10 and 'iosHandoff' not in qa.prepare_handoffs(fresh,new)
    assert report['issues'][0]['relatedChecks']['DAY']==['pc','android','a17']
    fresh['checks'][0]['cells']['pc'].update(status='fail',detail='Другая ошибка.')
    reject(md.publication,history.combine([base],fresh,{})[0])
    fresh['checks'][0]['cells']['pc']['detail']='Опять показана ночь.'
    fresh['issues']=[dict(id='B1',relatedChecks={'DAY':['pc']})]
    linked=md.publication(history.combine([base],fresh,{})[0])
    assert len(md.failure_summary(linked))==11 and len(linked['issues'])==1
    assert set(linked['issues'][0]['relatedChecks']['DAY'])=={'android','a17','pc'}
    # A gap is neither a failed assertion nor evidence that a defect is absent.
    for state in ('partial','unknown','blocked','skip','note'):
        gap=example()
        gap['facts']['checks'][0]['cells']['pc']['status']=state
        output=md.publication(gap)
        assert not output['issues'] and not md.failure_summary(output)
        assert 'подтверждённых багов нет' not in md.task_assignment(dict(gap['facts'],handoff={}),output)[0]
        gap['journal']['events'][5]['status']='fail'
        reject(prepare,gap)
    print('OK: 11 failures in 16 cells, single linked issue, journal, both handoffs, no unlinked sends, supplements')


class Server(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass
    def answer(self,status,obj):
        body=hub.packed(obj)
        self.send_response(status)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def handle_request(self):
        state=self.server
        path=urlsplit(self.path).path
        params=parse_qs(urlsplit(self.path).query)
        state.calls.append((self.command,self.path))
        if self.headers.get('Authorization')!='Bearer '+state.token:
            return self.answer(401,{})
        if self.command=='POST':
            value=json.loads(self.rfile.read(int(self.headers['Content-Length'])) or b'{}')
            if path=='/api/reports':
                assert 'journal' not in value
                state.submitted=value
                return self.answer(201,{'id':RID})
            if path==REPORT+'/open':
                return self.answer(200,{'url':state.url+'/open#'+'x'*32})
            if state.error:
                return self.answer(state.error,{})
            key=self.headers.get('Idempotency-Key')
            assert key==(value['run'] if path==BASE else value['id'])
            target=state.logs if path==BASE else state.reviews
            if key in target and target[key]!=value:
                return self.answer(409,{})
            status=200 if key in target else 201
            target[key]=value
            return self.answer(503 if state.lose else status,dict(report=RID,run=key) if path==BASE else {'id':key})
        if path==SEARCH:
            return self.answer(*state.pages[self.path])
        if path==REPORT:
            return self.answer(200,state.meta)
        if path==REPORT+'/report.json':
            return self.answer(200,dict(state.meta,checks=state.checks))
        if path==BASE:
            return self.answer(200,{'runs':[{k:r[k] for k in ('run','started','ended','complete','mode')}
                                            for r in state.logs.values()]})
        def matches(r):
            return all(k not in r or r[k]==v[0] for k,v in params.items())
        if path.endswith('/reviews'):
            return self.answer(200,{'reviews':[r for r in state.reviews.values() if matches(r)]})
        run=path.rsplit('/',1)[-1]
        if run not in state.logs or state.hide:
            return self.answer(404,{})
        doc=state.logs[run]
        return self.answer(200,{**doc,'events':[e for e in doc['events'] if matches(e)],**state.override})
    do_GET=do_POST=handle_request


def cli(*args,data=None):
    output=io.StringIO()
    with patch.object(sys,'stdin',io.TextIOWrapper(io.BytesIO(hub.packed(data or {})))),redirect_stdout(output):
        qa.main(['journal',*args])
    return json.loads(output.getvalue())


def transition_control():
    """A later correction cannot prove that the very first selection preserved the saved one."""
    def run(start,selected,final,*,missing=False):
        auto=start=='auto'
        want={'B'} if auto else {'A','B'}
        expected='Заменён автоматический выбор.' if auto else 'Сохранены оба значения.'
        spec=dict(id='C1',source='S1',platforms=['pc'],precondition=start,expected=expected,
                  effects=[dict(id='first',phase='transition',expected=expected)])
        log=j.start('full',task=901,sources=[SOURCE],plan=[spec])
        j.record(log,'setup','Значение A выбрано.',system=PC,**UNIT)
        j.record(log,'action','Добавили B один раз.',**UNIT)
        failed=not missing and selected!=want
        if missing:
            j.record(log,'gap','Первое состояние не снято.',effect='first',**UNIT)
        else:
            j.record(log,'observe','Сразу видно '+','.join(sorted(selected)),effect='first',
                     phase='transition',status='fail' if failed else 'pass',**UNIT)
        j.record(log,'action','Повторно открыли сохранённую запись.',**UNIT)
        j.record(log,'observe','После открытия видно '+','.join(sorted(final)),effect='main',
                 status='pass' if final==want else 'fail',**UNIT)
        j.record(log,'cleanup','Данные удалены.')
        status='fail' if failed or final!=want else 'unknown' if missing else 'pass'
        check=dict(id='C1',name='Первый выбор',precondition=start,expected=expected,
                   cells={'pc':dict(status=status,detail='После открытия видно '+','.join(sorted(final)))})
        facts=dict(mode='full',task='901',frontend='demo',backend='api',plan=[spec],checks=[check])
        if status=='fail':
            facts['issues']=[dict(id='B1',criterion='C1',title='Первый выбор удалён',
                                 actual='Сразу остаётся только B.',systems=[PC])]
        return dict(facts=facts,journal=log)

    for initial in ('auto','standard','custom'):
        days={'B'} if initial=='auto' else {'A','B'}
        good=run(initial,days,days)
        assert prepare(good)['complete'] and md.coverage(good['facts'])['verdict']=='ok'
    for final in ({'B'},{'A','B'}):
        bad=run('standard',{'B'},final)
        trace=prepare(bad)
        assert api.analyze(j.finish(trace,RID))[0]['failed'][0]=='first'
        assert md.failure_summary(md.publication(bad))=={'C1/pc':['B1']}
        partial=deepcopy(bad)
        partial['journal']['events']=[e for e in partial['journal']['events']
                                      if e['kind']!='observe' or e['effect']!='main']
        incomplete=prepare(partial)
        assert not incomplete['complete'] and any(
            e['kind']=='gap' and 'main' in e['text'] for e in incomplete['events'])
        assert incomplete['events'][-1]['status']=='fail'
        bad['facts'].pop('issues')
        reject(prepare,bad)
        bad['facts']['checks'][0]['cells']['pc']['status']='pass'
        reject(prepare,bad)
    incomplete=run('standard',set(),{'A','B'},missing=True)
    assert not prepare(incomplete)['complete'] and md.coverage(incomplete['facts'])['verdict']=='other'
    assert not md.publication(incomplete)['issues']
    incomplete['facts']['checks'][0]['cells']['pc']['status']='pass'
    reject(prepare,incomplete)
    for status in ('pass','fail'):
        late=run('standard',{'A','B'} if status=='pass' else {'B'},{'A','B'})
        events=late['journal']['events']
        i=next(i for i,e in enumerate(events) if e['kind']=='observe')
        untimed=deepcopy(late)
        del untimed['journal']['events'][i]['at']
        reject(prepare,untimed)
        events[i],events[i+1]=events[i+1],dict(events[i],at=events[i+1]['at'])
        reject(prepare,late)
    print('OK: saved and automatic choices, first action, final read, missing and late observations')


def adjacent_control():
    """Independent example: a form fix leaves viewing intact but silently drops typed limits."""
    for mode in ('bug','quick'):
        original=dict(UNIT,bug='B1',systemIndex=0)
        log=j.start(mode,task=901,sources=[dict(id='S1',label='Настройки лимита, раздел 1')])
        j.record(log,'scope','ПК, Firefox. Изменена проверка значения при закрытии.',origin='user')
        expected='Лимит остался равен 3.'
        action='Открыть настройки и закрыть без правок.'
        j.record(log,'plan',expected,source='S1',effect='main',**original)
        j.record(log,'setup','Исходный лимит 3.',system=PC,**original)
        j.record(log,'action',action,**original)
        j.record(log,'observe',expected,effect='main',status='pass',**original)
        facts=dict(mode=mode,task='901',title='Лимит',release='800',frontend='web-42',backend='api-12',
                   selectedBugs=['B1'],handoff=False,
                   checks=[dict(id='C1',name='Просмотр настроек',expected=expected,actions=[action],
                                cells=dict(pc=dict(status='pass',detail=expected)))],
                   issues=[dict(id='B1',title='Просмотр сбрасывает лимит',criterion='C1',steps=[action],
                                expected=expected,actual='Лимит сброшен.',systems=[PC])],
                   retests=[dict(bug='B1',status='Исправлен',platform='pc',system=PC,build='42',
                                 note=expected,conditionMet=True,expectedMet=True)])
        data=dict(facts=facts,journal=log,requestKey=secrets.token_hex(16))
        for key,method,outcome in [('K','Клавиатура','fail'),('S','Стрелка','pass')]:
            unit=dict(case=key,platform='pc')
            reason='Ручной ввод даёт строку для новой проверки числа.' if key=='K' else 'Контроль того же значения числом.'
            link=dict(bug='B1',systemIndex=0,reason=reason)
            expected='После открытия лимит равен 4.'
            observed='После открытия лимит равен '+('3.' if outcome=='fail' else '4.')
            facts['checks'].append(dict(id=key,name=method,expected=expected,adjacentTo=link,
                                      cells={'pc':dict(status=outcome,detail=observed)}))
            j.record(log,'scope',reason,source='S1',effect='main',**unit)
            j.record(log,'plan',expected,effect='main',source='S1',**unit)
            j.record(log,'setup','Исходный лимит 3.',system=PC,**unit)
            j.record(log,'action',method+' — установить 4, сохранить, открыть.',system=PC,**unit)
            j.record(log,'observe',observed,effect='main',status=outcome,**unit)
        j.record(log,'cleanup','Настройки восстановлены.')
        facts['issues'].append(dict(id='B2',criterion='K',title='Лимит не сохранён',
                                    steps=['Ввести 4 с клавиатуры и открыть повторно.'],
                                    expected=expected,actual='Вернулось 3.',systems=[PC]))
        trace=prepare(data)
        out=md.publication(data)
        assert trace['complete'] and len(out['checks'])==3 and len(out['issues'])==2
        assert md.failure_summary(out)=={'K/pc':['B2']} and 'adjacentTo' not in qa.inline(out)
        assert [(e['bug'],e['status']) for e in out['retests']]==[('B1','Исправлен')]
        assert any('Смежная проверка для B1' in e['text'] and 'B2' in e['text'] for e in trace['events'])
        assert [row['bug'] for row in history.retest_plan(facts)['targets']]==['B1']
        good=deepcopy(data)
        good['facts']['issues'].pop()
        good['facts']['checks'][1]['cells']['pc'].update(status='pass',detail=expected)
        good['facts']['checks'][1]['adjacentTo'].pop('systemIndex')
        next(e for e in good['journal']['events'] if e.get('case')=='K' and e['kind']=='observe').update(
            status='pass',text=expected)
        assert prepare(good)['complete'] and not md.failure_summary(md.publication(good))
        paired=deepcopy(data)
        paired['facts']['issues'][1]['relatedChecks']={'S':['pc']}
        paired['facts']['checks'][2]['cells']['pc'].update(status='fail',detail='Вернулось 3.')
        next(e for e in paired['journal']['events'] if e.get('case')=='S' and e['kind']=='observe').update(
            status='fail',text='Вернулось 3.')
        assert prepare(paired)['complete'] and md.failure_summary(md.publication(paired))=={
            'K/pc':['B2'],'S/pc':['B2']}
        dual=paired['facts']
        chrome=dict(PC,browser='Chrome')
        dual['issues'][0]['systems'].append(chrome)
        dual['retests'][0]['systemIndex']=0
        dual['retests'].append(dict(dual['retests'][0],systemIndex=1,system=chrome))
        dual['checks'][2]['adjacentTo']['systemIndex']=1
        reject(md.publication,paired)
        dual['issues'][1]['systems'].append(chrome)
        assert md.failure_summary(md.publication(paired))=={'K/pc':['B2'],'S/pc':['B2']}
        dual['issues'][1]['systems'].append(dict(PC,browser='Safari'))
        reject(md.publication,paired)
        dual['issues'][1]['systems'].pop()
        dual['checks'][2]['adjacentTo'].pop('systemIndex')
        reject(md.publication,paired)
        for change in (dict(bug='B2'),dict(reason=' '),dict(reason='a'*301),dict(systemIndex=2)):
            wrong=deepcopy(data)
            wrong['facts']['checks'][1]['adjacentTo'].update(change)
            reject(prepare,wrong)
        for damage in ('missing','unlinked','foreign','other-client','other-device','no-journal-fact',
                       'changed-browser','extra-retest','wrong-selection'):
            wrong=deepcopy(data)
            f=wrong['facts']
            if damage=='missing':
                f['issues'].pop()
            if damage=='unlinked':
                f['checks'][1].pop('adjacentTo')
            if damage=='foreign':
                f['issues'][1]['criterion']='C1'
            if damage=='other-client':
                cells=f['checks'][2]['cells']
                cells['mobile']=cells.pop('pc')
            if damage=='other-device':
                f['issues'][1]['systems']=[dict(PC,browser='Chrome')]
            if damage=='changed-browser':
                next(e for e in wrong['journal']['events'] if e.get('case')=='S'
                     and e['kind']=='action')['system']=dict(PC,browser='Chrome')
            if damage=='wrong-selection':
                f['selectedBugs']=['B3']
                reject(history.retest_plan,f)
            if damage=='no-journal-fact':
                wrong['journal']['events']=[e for e in wrong['journal']['events'] if e.get('case')!='S']
            if damage=='extra-retest':
                f['retests'].append(dict(f['retests'][0],bug='B2'))
            reject(prepare,wrong)
    print('OK: focused retest, nearby checks on original device, separate new failure and unchanged original status')
    return data


def requirement_control():
    """Separate the actual permission from a disputed message in another session."""
    sources=[dict(id='OWNER',label='Переключение владельцем'),
             dict(id='RIGHTS',label='Открытие ссылки'),
             dict(id='COPY',label='Поведение при копировании')]
    first=dict(id='OWNER',source='OWNER',platforms=['pc'],role='Владелец',expected='Сразу видно изменение.')
    guest=dict(id='GUEST',source='RIGHTS',platforms=['pc'],role='Гость',expected='Документ недоступен.')
    editor=dict(id='TEXT',source='COPY',platforms=['pc'],role='Редактор',precondition='Окно открыто заранее.')
    def scenario(spec,outcome,*,late=True):
        plan=[first,guest,spec]
        log=cli('start','full',data=dict(sources=sources,plan=plan[:2] if late else plan,task=901))
        j.record(log,'scope','Доступ к документу.')
        j.record(log,'setup','Три независимые сессии.')
        checks=[]
        for i,row in enumerate(plan):
            if late and i==2:
                j.record(log,'change','В другой сессии сохраняется прежний текст.')
                log=cli('append',data=dict(journal=log,plan=[spec]))
            result='pass' if i<2 else outcome
            detail=['Подсказка сменилась.','Вход отклонён.','При копировании видно прежнее сообщение.'][i]
            unit=dict(case=row['id'],platform='pc')
            j.record(log,'action',['Отключить доступ.','Открыть ссылку.','Скопировать ссылку.'][i],**unit)
            j.record(log,'observe',detail,effect='main',status=result,**unit)
            checks.append(dict(id=row['id'],name=row['role'],role=row['role'],actions=['Проверить доступ.'],
                               cells={'pc':dict(status=result,detail=detail)}))
            if row.get('precondition'):
                checks[-1]['precondition']=row['precondition']
        j.record(log,'cleanup','Условия восстановлены.')
        facts=dict(task='901',mode='full',plan=plan,checks=checks,frontend='demo',backend='api')
        if outcome=='fail':
            facts['issues']=[dict(id='B1',title='Старая подсказка',criterion=spec['id'],systems=[PC],
                                  actual='Прежнее сообщение.',expected=spec['expected'],steps=['Скопировать ссылку.'])]
        elif outcome=='unknown':
            facts['questions']=[dict(id='Q1',to='design',text='Когда должна обновиться подсказка в другом окне?',
                                     reason='Без момента обновления нельзя оценить подсказку.')]
        return dict(facts=facts,journal=log)

    gap='Не задан срок обновления чужого окна.'
    unresolved=scenario(dict(editor,basis=gap),'unknown')
    trace=prepare(unresolved)
    report=md.publication(unresolved)
    assert not trace['complete'] and not report['issues'] and len(report['questions'])==1
    assert report['recap']['decision'].startswith('Приёмка остаётся открытой.')
    assert [row['cells']['pc']['status'] for row in report['checks']]==['pass','pass','unknown']
    assert 'expected' not in report['checks'][2]
    assert gap not in qa.inline(report)
    assert any(e['kind']=='gap' and e.get('case')=='TEXT' and e['text']==gap for e in trace['events'])
    assert not any(e['kind']=='plan' and e['case']=='TEXT' for e in trace['events'])
    assert j.start('full',plan=[dict(id='X',platforms=['pc'])])['events'][0]['kind']=='gap'
    wrong=dict(editor,source='OWNER',expected='Немедленно сменить текст.')
    for late in (True,False):
        sample=scenario(wrong,'fail',late=late)
        with patch.object(hub.Client,'request') as send,patch.object(qa,'handoff_file') as write:
            reject(hub.send,hub.Client(),sample,{},None)
            send.assert_not_called()
            write.assert_not_called()
    explicit=dict(editor,expected='К моменту копирования видно ограничение.')
    reject(prepare,scenario(explicit,'fail'))
    case=scenario(dict(explicit,basis='Правило копирования действует и для ранее открытого окна.'),'fail')
    assert prepare(case)['complete']
    report=md.publication(case)
    assert report['recap']['decision'].startswith('Нужна доработка.') and md.failure_summary(report)=={'TEXT/pc':['B1']}
    assert 'ранее открытого окна' not in qa.inline(report) and not report['questions']
    for bad in (dict(attempt=2),dict(source='OWNER'),dict(phase='transition'),dict(effect='different')):
        damaged=deepcopy(case)
        damaged['journal']['events'][-2].update(bad)
        reject(prepare,damaged)
    for bad in (dict(source='RIGHTS'),dict(text='Подменённое требование.')):
        damaged=deepcopy(case)
        next(e for e in damaged['journal']['events'] if e['kind']=='plan' and e['case']=='TEXT').update(bad)
        reject(prepare,damaged)
    # The last valid failure cannot prove an unrelated effect, nor can an afterthought justify the plan.
    extra=deepcopy(case)
    events=extra['journal']['events']
    events.insert(-2,dict(events[-2],effect='unplanned'))
    reject(prepare,extra)
    posthoc=deepcopy(case)
    events=posthoc['journal']['events']
    reason=next(e for e in events if e['kind']=='scope' and e['text']==case['facts']['plan'][-1]['basis'])
    events.remove(reason)
    j.record(posthoc['journal'],'scope',reason['text'],source='COPY',case='TEXT',platform='pc',effect='main')
    reject(prepare,posthoc)
    allowed=scenario(dict(editor,expected='При копировании допустимо прежнее сообщение.'),'pass',late=False)
    assert prepare(allowed)['complete'] and not md.publication(allowed)['issues']
    # A genuine transition must not be proved by a final snapshot.
    moment=deepcopy(case)
    moment['facts']['plan'][-1]['phase']='transition'
    next(e for e in moment['journal']['events'] if e['kind']=='plan' and e['case']=='TEXT')['phase']='transition'
    reject(prepare,moment)
    moment['journal']['events'][-2]['phase']='transition'
    assert prepare(moment)['complete']
    original=deepcopy(case['journal'])
    reject(j.add_plan,case['journal'],[dict(editor,expected=123)])
    reject(j.add_plan,case['journal'],[dict(editor,effects=[dict(id='test',expected='Известное правило.')])])
    reject(j.add_plan,case['journal'],None)
    reject(j.add_plan,case['journal'],[first,dict(editor,expected='Текст.',source='invalid')])
    assert case['journal']==original
    print('OK: disputed expectation, cross-session scope, later additions, explicit violation, source and phase')


def task_search(s,client,current):
    doc=s.logs[current]
    s.meta=dict(id=RID,task='901',rid='800',tag='v3.34.0')
    s.checks=[dict(id='C1',name='Перенос встречи',detail='Скрытая подробность'),
              dict(id='PREV',name='Старая проверка')]
    original=dict(report=RID,rid='800',tag='v3.34.0',cases=[dict(id='C1',platforms=['pc'])],
                  **{k:doc[k] for k in api.SUMMARY})
    later=dict(original,run='8'*16,mode='supplement',complete=False,
               cases=[dict(id='C2',platforms=['pc']),dict(id='C1',platforms=['mobile'])])
    # Identical run IDs in two releases are distinct. Never prefer the newer bug retest.
    other=dict(original,report='e'*32,rid='801',tag='v3.35.0',mode='bug',base=RID)
    page2=SEARCH+'?cursor=next_2'
    first=dict(task='901',runs=[other,later],next='next_2')
    last=dict(task='901',runs=[original],next=None)
    s.pages={SEARCH:(200,first),page2:(200,last)}
    mark=len(s.calls)
    ambiguous=cli('investigate','--task','901','--case','C1','--platform','pc')
    assert ambiguous['total']==3 and ambiguous['selected'] is None and len(ambiguous['runs'])==2
    assert s.calls[mark:]==[('GET',SEARCH),('GET',page2)]
    result=cli('find','901','--case','C1','--platform','pc','--release','v3.34.0','--names')
    assert result['selected']==dict(report=RID,run=current)
    assert result['names']=={RID:{'C1':'Перенос встречи'}} and 'подробность' not in qa.inline(result)
    assert cli('find','901','--mode','supplement','--platform','mobile')['selected']['run']==later['run']
    assert not cli('find','901','--case','C2','--platform','mobile')['runs']
    assert not cli('find','901','--mode','full','--release','801')['runs']
    assert not cli('find','901','--case','C99')['runs']
    assert cli('investigate','--task','901','--case','C1','--mode','full')['journal']==doc
    scoped=cli('investigate',RID,current,'--task','901','--scope')
    assert scoped['scope'] and all(e['kind'] not in ('action','observe') for e in scoped['scope'])
    assert not cli('investigate',RID,current,'--task','901','--case','C1','--release','801')['selected']
    assert cli('investigate','--task','901','--release','800','--case','C1','--platform','pc')['reviews']==[REVIEW]
    s.checks.append(dict(id='C2',name='token=private'))
    result=cli('find','901','--names','--report',RID)
    assert result['names'][RID]['C2'] is None and 'private' not in qa.inline(result)
    assert s.calls[-3:]==[('GET',SEARCH),('GET',page2),('GET',REPORT+'/report.json')]
    assert all(method=='GET' and path!='/api/reports' for method,path in s.calls[mark:])
    for override in (dict(task='902'),dict(tag='v3.35.0'),dict(id='c'*32),dict(rid='803')):
        with patch.dict(s.meta,override):
            reject(cli,'find','901','--mode','full','--names')
            reject(cli,'investigate','--task','901','--mode','full','--case','C1')
    for override in (dict(task='902'),dict(mode='bug'),dict(events=[]),dict(base=RID)):
        s.override=override
        reject(cli,'investigate','--task','901','--mode','full','--case','C1')
    s.override={}
    s.pages[SEARCH]=(200,dict(last,runs=[]))
    empty=cli('find','901','--names')
    assert empty['total']==0 and not empty['selected'] and 'notice' in empty
    for status in (401,403,404,500):
        s.pages[SEARCH]=(status,{})
        reject(cli,'find','901')
    s.pages[SEARCH]=(200,first)
    for page in (dict(last,task='902'),dict(last,next='next_2'),dict(last,next='../other'),
                 dict(last,runs=[other]),dict(last,runs=[dict(original,rid='805')]),
                 dict(last,runs=[dict(original,cases=[dict(id='C1',platforms=['watch'])])]),
                 dict(last,runs=[dict(original,cases=original['cases']*2)]),
                 dict(last,runs=[dict(original,report='bad')]),dict(last,runs=[dict(original,complete=1)])):
        s.pages[page2]=(200,page)
        reject(cli,'find','901','--mode','bug')
    for status in (403,404,409,422,503):
        s.pages[page2]=(status,{})
        reject(cli,'investigate','--task','901','--mode','bug','--case','C1')
    n=len(s.calls)
    for task in ('0','901/../902','901?cursor=next','901&x=2'):
        reject(cli,'find',task)
    reject(client.request,'POST',SEARCH)
    reject(client.request,'GET',SEARCH+'?cursor=next&task=902')
    reject(client.request,'GET',SEARCH+'?search=test')
    reject(cli,'investigate',RID,'--task','901','--scope')
    assert len(s.calls)==n
    print('OK: task pagination, exact run and scope, ambiguity, release and task checks, read-only lookup')


def integration(server,folder):
    root=Path(folder)
    client=hub.Client(server.url)
    data=example()
    current=data['journal']['run']
    command=[sys.executable,'-B',str(ROOT/'qa.py'),'preflight']
    result=subprocess.run(command,input=hub.packed(data),capture_output=True,check=True,cwd=root)
    assert json.loads(result.stdout)['journalPreview']['complete']
    assert not list(root.iterdir())
    bad=deepcopy(data)
    bad['journal']['events'].pop(5)
    reject(hub.send,client,bad,{},None)
    reject(hub.send,client,data,{},None,approved=False)
    assert not server.calls
    assert cli('start','bug')['mode']=='bug'
    assert cli('append',data={'journal':data['journal'],'events':[dict(kind='scope',text='Только ПК.')]})['events']
    server.lose=True
    out=hub.send(client,data,{},None)
    assert out['saved'] and out['opened'] and out['journal']['saved'] and server.calls.count(('POST',BASE))==1
    assert server.calls[-1]==('GET',BASE+'/'+current)
    assert server.submitted==md.publication(data) and 'journal' not in server.submitted
    assert cli('list',RID)['runs'][0]['run']==current
    assert not list(root.iterdir())
    assert cli('investigate',RID,current,'--case','C1','--platform','pc')['checks'][0]['decision']=='pass'
    assert server.calls[-2][1].endswith('?case=C1&platform=pc')
    assert not cli('investigate',RID,current,'--case','not-in-plan')['checks']
    old=deepcopy(server.logs[current])
    reviewArgs=['review',RID,current]
    reject(cli,*reviewArgs,data=REVIEW)
    assert cli(*reviewArgs,'--approve',data=REVIEW)['id']==REVIEW['id']
    assert server.logs[current]==old
    task_search(server,client,current)
    assert not list(root.iterdir())
    server.lose=False
    assert api.store(client,RID,current,old)['run']==current
    assert api.store(client,RID,current,dict(old,ended=old['ended']+1))['run']==current
    other=deepcopy(old)
    other['events'][0]['text']='Другие границы.'
    reject(api.store,client,RID,current,other)
    reject(api.store,client,RID,current,dict(old,complete=False))
    assert not list(root.iterdir())
    for override in ({'report':'c'*32},{'run':'a'*16}):
        server.override=override
        reject(api.read,client,RID,current)
    server.override={}
    for status in (401,403,404,409,413,415,422):
        server.error=status
        result=hub.send(client,example(),{},None)
        assert result['saved'] and result['journal']['saved'] is False and result['journal']['status']==status
    server.error=None
    server.lose=server.hide=True
    uncertain=hub.send(client,example(),{},None)
    assert uncertain['saved'] and uncertain['journal']['saved'] is None
    server.hide=server.lose=False
    count=len(server.calls)
    assert 'journal' not in hub.send(client,dict(data,journal=False),{},None)
    assert len(server.calls)==count+2
    trace=prepare(data)
    for saved in (False,None):
        assert not api.deliver(client,trace,dict(saved=saved))['saved']
    assert len(server.calls)==count+2
    assert not list(root.iterdir())
    reject(client.request,'GET',BASE+'/../secret')
    reject(client.request,'POST',BASE+'/'+current)
    reject(client.request,'GET',BASE+'/'+current+'?other=secret')
    reject(client.request,'POST',BASE,b'{}',key='bad')
    reject(api.address,RID,current,case='C1&private=1')
    nearby=adjacent_control()
    result=subprocess.run(command,input=hub.packed(nearby),capture_output=True,check=True,cwd=root)
    assert json.loads(result.stdout)['journalPreview']['complete']
    result=hub.send(client,nearby,{},['pc'])
    assert result['saved'] and result['journal']['saved']
    assert server.submitted==md.publication(nearby)
    assert md.failure_summary(server.submitted)=={'K/pc':['B2']}
    saved=api.read(client,RID,nearby['journal']['run'])
    assert {e['case']:e['status'] for e in saved['events'] if e['kind']=='decision'}=={
        'C1':'Исправлен','K':'fail','S':'pass'}
    assert not list(root.iterdir())
    # Only this explicit command may render. Keep the export in a disposable workspace.
    with patch.object(qa,'ROOT',root):
        (root/'templates').mkdir()
        (root/'templates/journal.html').write_bytes((ROOT/'templates/journal.html').read_bytes())
        value=cli('html',RID,current,'--case','C1')
        file=Path(value['path'])
        text=file.read_text('utf8')
        assert file.parent==root and file.suffix=='.html'
        assert 'В карточке 11:00.' in text and REVIEW['finding'] in text and '{{' not in text
        assert 'Content-Security-Policy' in text and '<script' not in text and server.token not in text
        assert cli('html',RID,current,'--case','C1')==value
        assert len(list(root.glob('*.html')))==1
    print('OK: preflight, loopback QA Bot, separate receipt, loss, review, scoped investigation, export only on request')


if __name__=='__main__':
    control()
    failure_control()
    requirement_control()
    transition_control()
    with ThreadingHTTPServer(('127.0.0.1',0),Server) as s,tempfile.TemporaryDirectory() as temp:
        s.url='http://127.0.0.1:'+str(s.server_port)
        s.token='qa_'+secrets.token_urlsafe(24)
        s.logs,s.reviews,s.override,s.calls={},{},{},[]
        s.lose=s.hide=False
        s.error=None
        worker=Thread(target=s.serve_forever,daemon=True)
        worker.start()
        before=Path.cwd()
        try:
            os.chdir(temp)
            with patch.dict(os.environ,QA_KIT_ORIGIN=s.url),patch.object(hub,'credential',return_value=s.token), \
                 patch.object(hub,'open_browser'):
                integration(s,Path(temp).resolve())
        finally:
            os.chdir(before)
            s.shutdown()
            worker.join()
