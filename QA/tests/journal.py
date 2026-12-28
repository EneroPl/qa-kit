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
import diagnostics

RID='a'*32
SOURCE=dict(id='S1',label='Календарь, пункт 4',revision='r2')
INPUTS=[dict(id='T',label='Задание'),dict(id='E',label='Роли стенда'),dict(id='M',label='Макет')]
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


def demo_audit(case='C1',role='Редактор',branch='',roles=None):
    def outside(reason):
        return dict(source='Условия упражнения',authority='user',exclude=reason)
    roles=roles or {role:case}
    inventory=diagnostics.source_scan(dict(T=dict(kind='task',text='Проверить действие по заданию.'),
        S1=dict(kind='docs',text='Действие сохраняет данные.'),M=dict(kind='design',text='Форма открыта.'),
        E=dict(kind='environment',text=', '.join(roles))))
    ids=list(roles.values())
    audit=dict(inventory=inventory,links={key+'.1':ids for key in inventory},
                access={name:dict(source='E',state='allowed',evidence='Разрешение подтверждено на учебном стенде.') for name in roles},
                roleSources={'S1':list(roles)},roles={name:dict(case=key,source='S1') for name,key in roles.items()},
                flows={'Связанные функции':outside('Изолированная форма без зависимостей.')},
                context={'Смена контекста':outside('Один объект в одном представлении.')},
                recovery={'Повтор':outside('В упражнении нет записей на сервер.')},
                history=dict(task='901',release='800',branch=branch,runs=0,open=[]),
                noTests=outside('Только ручные проверки по условию упражнения.'))
    return audit


def example(mode='full',*,unit=UNIT,audit=None,expected='Время сохранено, форма закрыта.',supervised=False):
    if mode=='full' and audit is None:
        audit=demo_audit(branch='develop')
    if audit:
        audit['review']=md.intake_stamp(audit,[dict(id='C1',source='S1',role='Редактор',platforms=['pc'],
                                                  expected=expected)])
    if supervised:
        import supervisor
        f=dict(mode=mode,task='901',title='Календарь',release='800',frontend='web-42',backend='api-12',
               branch='develop',audit=audit,plan=[dict(id='C1',source='S1',role='Редактор',platforms=['pc'],expected=expected)])
        data=dict(facts=f)
        def approve(payload,phase,**fields):
            stamp=supervisor._transition(payload,phase)['stamp']
            ans=dict(stamp=stamp,independent=True,**fields)
            payload['supervision']=supervisor._transition(dict(payload,answer=ans),phase,sources={'T':'test'},readings={})['supervision']
        approve(data,'blind',risks=[dict(id='R1',scenario='Проверить сохранение времени.',basis='S1')])
        approve(data,'plan',links=dict(R1=['C1']),findings=[])
    log=j.start(mode,task=901,sources=[SOURCE,*INPUTS] if audit else [SOURCE],audit=audit,
                supervision=data['supervision'] if supervised else None)
    if not audit:
        j.record(log,'scope','Только ПК.',origin='user')
    j.record(log,'plan','Время сохранено.',source='S1',effect='time',**unit)
    j.record(log,'plan','Форма закрыта.',source='S1',effect='dialog',phase='transition',**unit)
    j.record(log,'setup','Редактор. Проверены web-42 и api-12.',system=PC,**unit)
    j.record(log,'action','Отпустили мышь.',**unit)
    assert j.measure(log,lambda:True,effect='dialog',phase='transition',**unit)
    j.record(log,'observe','В карточке 11:00.',effect='time',status='pass',evidence='E1',**unit)
    j.record(log,'cleanup','Исходное время восстановлено.')
    c=dict(id='C1',name='Перенос',expected=expected,
           actions=['Перенесите встречу.'],cells=dict(pc=dict(status='pass',detail='Форма не открывалась.')))
    facts=dict(mode=mode,task='901',title='Календарь',release='800',frontend='web-42',backend='api-12',
               branch='develop',checks=[c],handoff=False)
    if mode in ('full','regression'):
        facts['plan']=[dict(id='C1',platforms=['pc'],expected=c['expected'])]
    if audit:
        facts['audit']=audit
        c['role']='Редактор'
        facts['plan'][0].update(source='S1',role=c['role'])
    if 'bug' in unit:
        facts.update(issues=[dict(id='B1',title='Лишняя форма',criterion='C1',steps=['Перенести'],
                          expected='Формы нет.',actual='Открылась форма.',systems=[PC])],
                     selectedBugs=['B1'],retests=[dict(bug='B1',status='Исправлен',platform='pc',
                        system=PC,build='42',note='Форма не открылась.',conditionMet=True,expectedMet=True)])
    if supervised:
        data.update(facts=facts,journal=log,requestKey=secrets.token_hex(16))
        approve(data,'result',findings=[])
        return data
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
    flow=planned['journal']=j.start('full',sources=[SOURCE,*INPUTS],plan=[spec],audit=planned['facts']['audit'])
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
    permitted=example(expected='Форма открыта по запросу пользователя.')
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
    facts['audit']=demo_audit('CAL',branch='develop')
    facts['audit']['review']=md.intake_stamp(facts['audit'],[dict(id='CAL',source='S1',role='Редактор',
        expected='Видно утро.',platforms=['pc','android','a17'])])
    log=inputs['journal']=j.start('full',task='901',sources=[SOURCE,*INPUTS],audit=facts['audit'])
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
        facts['plan'].append(dict(id=case,source='S1',role='Редактор',expected=expected,platforms=clients))
        facts['checks'].append(dict(id=case,name='Вход '+case,role='Редактор',expected=expected,
                                    actions=['Открыть '+case],cells=cells))
        for p in clients:
            unit=dict(case=case,platform=p)
            cells[p]=dict(status=status,detail=detail,method='ui')
            j.record(log,'plan',expected,source='S1',effect='main',**unit)
            j.record(log,'action','Открыли расписание.',**unit)
            j.record(log,'observe',detail,status=status,effect='main',**unit)
    j.record(log,'cleanup','Учебная сессия закрыта.')
    facts['context']='Исправление пока не включено в проверенную сборку.'
    facts['analogs']={'B1':dict(component='Grid',source='S1',handler='open',save='Начальное время',
        only='Проверены все виды сетки в CAL и связанных проверках. Других входов в расписание нет.')}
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
    fresh=dict(mode='supplement',checks=[dict(id='DAY',role='Редактор',cells={'pc':dict(status='pass',detail='Видно утро.')})])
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
        spec['role']='Редактор'
        audit=demo_audit()
        audit['review']=md.intake_stamp(audit,[spec])
        log=j.start('full',task=901,sources=[SOURCE,*INPUTS],plan=[spec],audit=audit)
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
        if not missing:
            check['cells']['pc']['first']='Сразу видно '+','.join(sorted(selected))
        check['role']=spec['role']
        facts=dict(mode='full',task='901',release='800',audit=audit,frontend='demo',backend='api',plan=[spec],checks=[check])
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
        facts['analogs']={'B2':dict(component='Limit',source='S1',handler='change',save='Сохранение лимита',
            only='В форме единственный лимит. Клавиатура и стрелки проверены отдельно.')}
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
        good['facts'].pop('analogs')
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
        audit=demo_audit(roles={row['role']:row['id'] for row in plan})
        del audit['inventory']['S1'],audit['links']['S1.1']
        for source in sources:
            audit['inventory'].update(diagnostics.source_scan({source['id']:dict(kind='docs',text=source['label'])}))
            audit['links'][source['id']+'.1']=[row['id'] for row in plan if row['source']==source['id']] or ['TEXT']
        audit['roleSources']={key:[row['role'] for row in plan if row['source']==key]
                              for key in {row['source'] for row in plan}}
        for row in plan:
            audit['roles'][row['role']]['source']=row['source']
        audit['review']=md.intake_stamp(audit,plan)
        log=cli('start','full',data=dict(sources=[*sources,*INPUTS],plan=plan[:2] if late else plan,task=901,audit=audit))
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
        facts=dict(task='901',release='800',audit=audit,mode='full',plan=plan,checks=checks,frontend='demo',backend='api')
        if outcome=='fail':
            facts['analogs']={'B1':dict(component='Share',source='S1',handler='copy',save='Обновление текста',
                only='Проверены окна владельца и редактора. Других точек копирования в форме нет.')}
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


def overlay(defect=False):
    """Isolated state machine. A delegated edit may lose its owner only after crossing a week."""
    roles={'Организатор':'OWN','Ассистент':'MOVE'}
    audit=demo_audit(branch='develop',roles=roles)
    audit['access']['Организатор']['state']='own'
    audit['access']['Ассистент'].update(state='delegated',evidence='Разрешён перенос в календаре организатора.')
    audit['inventory']=diagnostics.source_scan(dict(
        T=dict(kind='task',text='Перенос встречи на следующую неделю.'),
        S1=dict(kind='docs',text='При наложении календарей адресат сохраняется. После отказа перенос можно повторить.'),
        M=dict(kind='design',text='Две сетки совмещены.'),
        E=dict(kind='environment',text='Организатор может перенести встречу. Ассистент может сделать это от имени организатора.')))
    audit['links']={'T.1':['OWN','SINGLE','MOVE'],'M.1':'MOVE','S1.1':'MOVE','S1.2':'RETRY','E.1':'OWN','E.2':'MOVE'}
    audit['aliases']={'Делегирование':dict(role='Ассистент',basis='Подтверждено право действовать от имени организатора.')}
    delegate=dict(source='S1',case='MOVE',role='Ассистент')
    audit.update(flows={'Наложение календарей':delegate},context={'Смена недели':delegate},
                 recovery={'Отказ переноса':dict(delegate,case='RETRY')})
    plan=[]
    for case in ('OWN','SINGLE','MOVE','RETRY'):
        spec=dict(id=case,source='S1',platforms=['pc'],role='Организатор' if case=='OWN' else 'Ассистент',
                  precondition='Разрешён перенос. '+('Один календарь.' if case=='SINGLE' else 'Два календаря.'),
                  expected='После чтения одна встреча во второй неделе у владельца.')
        if case in ('MOVE','RETRY'):
            retry=case=='RETRY'
            spec['effects']=[dict(id='rollback' if retry else 'binding',phase='transition',
                expected='Восстановлено прежнее время.' if retry else 'Встреча осталась у владельца.')]
        plan.append(spec)
    facts=dict(task='901',release='800',branch='develop',frontend='demo',backend='demo API',mode='full',
               audit=audit,plan=plan,checks=[],issues=[],handoff=False)
    assert md.plan_audit(facts)['ready']
    audit['review']=md.intake_stamp(audit,plan)
    log=j.start('full',task=901,sources=[SOURCE,*INPUTS],audit=audit,plan=plan)
    for spec in plan:
        case=spec['id']
        unit=dict(case=case,platform='pc')
        j.record(log,'setup',spec['precondition'],system=PC,**unit)
        actor='owner' if case=='OWN' else 'delegate'
        overlay=case!='SINGLE'
        item={'owner':'owner','week':1}
        # Only the owner of the original meeting is an acceptable target.
        target=actor if defect and overlay else item['owner']
        retry=case=='RETRY'
        refused=retry or target!=item['owner']
        j.record(log,'action','Перетащить на следующую неделю.',**unit)
        if not refused:
            item['week']=2
        cell=dict(method='ui')
        if spec.get('effects'):
            effect=spec['effects'][0]['id']
            if retry:
                first_ok=item['week']==1
                text='Откат на исходную неделю.' if first_ok else 'Остался перенос.'
            else:
                first_ok=target==item['owner']
                text='Цель — календарь владельца.' if first_ok else 'Запрос ушёл для исполнителя.'
            cell[effect]=text
            j.record(log,'observe',text,effect=effect,phase='transition',status='pass' if first_ok else 'fail',**unit)
            j.record(log,'action','Повторить в том же окне без перезагрузки.' if retry else 'Повторно прочитать.',**unit)
            if retry and target==item['owner']:
                item['week']=2
        ok=item['week']==2
        text='После чтения одна встреча во второй неделе.' if ok else 'Отказ. Встреча осталась в первой неделе.'
        cell.update(status='pass' if ok else 'fail',detail=text)
        j.record(log,'observe',text,effect='main',status=cell['status'],**unit)
        facts['checks'].append(dict(id=case,name='Перенос '+case,precondition=spec['precondition'],
                                    role=spec['role'],cells={'pc':cell}))
    if defect:
        facts['analogs']={'B1':dict(component='Calendar',source='S1',handler='move',save='Целевой календарь',
            only='Все точки переноса формы и повторная попытка представлены в матрице.')}
        facts['issues']=[dict(id='B1',title='Отказ при смене недели',criterion='MOVE',
                              relatedChecks={'RETRY':['pc']},systems=[PC],actual='Нет переноса.')]
    j.record(log,'cleanup','Упражнение завершено.')
    return dict(facts=facts,journal=log)


def intake_control():
    """Try to slip omitted clauses, roles and disjoint controls through an otherwise green plan."""
    good=overlay()['facts']
    count=0
    def gap(case,reason):
        nonlocal count
        result=md.plan_audit(case)
        assert not result['ready'] and any(reason in g for g in result['gaps']),result
        assert md.coverage(case)['verdict']=='other'
        reject(md.publication,dict(case,verdict='ok'))
        count+=1
    for source,name in [('T','постановка'),('S1','документация'),('M','макеты'),('E','окружение')]:
        case=deepcopy(good)
        del case['audit']['inventory'][source]
        gap(case,name)
    for ref in good['audit']['links']:
        case=deepcopy(good)
        del case['audit']['links'][ref]
        gap(case,ref)
    case=deepcopy(good)
    case['audit']['links']['S1.2']={'open':'Момент восстановления не определён.'}
    gap(case,'восстановления')
    case['audit']['links']['S1.2']={'exclude':'Обсуждение.'}
    reject(md.plan_audit,case)
    for state in ('unavailable','unknown'):
        case=deepcopy(good)
        case['audit']['access']['Ассистент']['state']=state
        gap(case,'нет доступа')
    unmentioned=deepcopy(good)
    unmentioned['audit']['inventory'].update(diagnostics.source_scan({'E':dict(kind='environment',
        text='Организатор и наблюдатель. Ассистент действует от имени организатора.')}))
    gap(unmentioned,'Наблюдатель')
    hidden=deepcopy(good)
    hidden['audit']['inventory'].update(diagnostics.source_scan({'S1':dict(kind='docs',
        text='Две доски. После отказа можно повторить. Поле цвета не очищается.')}))
    gap(hidden,'S1.3')
    changed=deepcopy(good)
    changed['audit']['links']['E.1']='SINGLE'
    gap(changed,'упомянутая роль')
    # All original conditions are still listed, but overlay and pagination are exercised only as owner.
    split=deepcopy(good)
    split['plan'][0]['effects']=split['plan'][2]['effects']
    split['checks'][0]['cells']['pc']['binding']='Выбран свой календарь.'
    split['plan'].pop(2)
    split['checks'].pop(2)
    audit=split['audit']
    audit['roles']['Ассистент']['case']='SINGLE'
    for group in ('flows','context'):
        for row in audit[group].values():
            row.update(case='OWN',role='Организатор')
    audit['links'].update({'T.1':['OWN','SINGLE'],'E.2':'SINGLE','S1.1':'OWN','M.1':'OWN'})
    gap(split,'нет совместной проверки')
    assert len(md.plan_audit(split)['gaps'])==1
    audit['separate']={'Ассистент':dict(source='S1',exclude='Вряд ли нужно.')}
    reject(md.plan_audit,split)
    # An actual source may legitimately limit the action. A mention alone does not grant rights.
    restricted=deepcopy(split)
    restricted['audit'].pop('separate')
    restricted['audit']['access']['Ассистент'].update(state='unknown')
    gap(restricted,'неизвестны права')
    # Independent product: a reader of a text editor is not automatically an editor.
    doc=example()['facts']
    doc['audit'].update(roleSources={'S1':['Читатель']},roles={'Читатель':dict(case='C1',source='S1')},
        access={'Читатель':dict(source='E',state='denied',evidence='Матрица доступа разрешает только чтение.')},
        flows={'Изменение текста':dict(source='S1',role='Читатель',case='C1')})
    doc['audit']['inventory']=diagnostics.source_scan({
        'T':dict(kind='task',text='Проверить текстовый редактор.'),
        'S1':dict(kind='docs',text='Читателю разрешено только чтение.'),
        'M':dict(kind='design',text='Кнопка изменения скрыта.'),
        'E':dict(kind='environment',text='Читатель имеет доступ к тексту.')})
    for row in (doc['plan'][0],doc['checks'][0]):
        row.update(role='Читатель',precondition='Открыта статья.',expected='Изменение недоступно.')
    doc['checks'][0].update(name='Права чтения',actions=['Открыть статью.'],
                            cells={'pc':dict(status='pass',detail='Кнопки изменения нет, доступно чтение.')})
    gap(doc,'Редактор')
    doc['audit']['aliases']={'Редактор':dict(source='T',authority='evidence',exclude='Название поля ввода текста.')}
    assert md.plan_audit(doc)['ready'] and md.coverage(doc)['verdict']=='other'
    doc['audit']['review']=md.intake_stamp(doc['audit'],doc['plan'])
    assert md.coverage(doc)['verdict']=='ok'
    reject(md.publication,dict(facts=good,materials={'T':'not for delivery'}))
    print(f'OK: {count} incomplete inputs rejected, separate controls, access and neutral role mentions')


def audit_control():
    good=overlay()
    facts=good['facts']
    for field,value in [('expected','Изменённое ожидание.'),('precondition','Открыт только собственный календарь.')]:
        altered=deepcopy(good)
        rows=altered['facts']
        for group in ('plan','checks'):
            next(c for c in rows[group] if c['id']=='MOVE')[field]=value
        assert md.coverage(rows)['verdict']=='other'
        reject(md.report,dict(rows,verdict='ok'))
        rows['audit']['review']=md.intake_stamp(rows['audit'],rows['plan'])
        reject(prepare,altered)
    assert md.coverage(facts)['verdict']=='ok' and prepare(good)['complete']
    probe=j.start('quick')
    for result in (True,False):
        j.measure(probe,lambda:result,effect='binding',phase='transition',confirmed='Тот же владелец.',**UNIT)
        assert (probe['events'][-1]['text']=='Тот же владелец.')==result
    report=md.publication(good)
    assert 'audit' not in report and 'binding' not in report['checks'][2]['cells']['pc']
    broken=overlay(True)
    assert md.coverage(broken['facts'])['verdict']=='fix' and prepare(broken)['complete']
    assert md.failure_summary(md.publication(broken))=={'MOVE/pc':['B1'],'RETRY/pc':['B1']}
    missing=dict(facts,plan=facts['plan'][:1],checks=facts['checks'][:1])
    assert not md.plan_audit(missing)['ready'] and md.coverage(missing)['verdict']=='other'
    reject(md.publication,dict(missing,verdict='ok'))
    forgotten=example()['facts']
    forgotten['audit']['roleSources']['S1'].append('Наблюдатель')
    assert not md.plan_audit(forgotten)['ready'] and md.coverage(forgotten)['verdict']=='other'
    forgotten['audit']['roles']['Наблюдатель']=dict(source='S1',case='C1')
    assert not md.plan_audit(forgotten)['ready']
    forgotten['audit']['roles']['Наблюдатель']=dict(source='S1',authority='user',exclude='Только проверка редактора.')
    assert md.plan_audit(forgotten)['ready']
    for field in (*md.RISK_GROUPS,'roleSources','history','noTests','links','inventory','access'):
        partial=deepcopy(facts)
        del partial['audit'][field]
        assert md.coverage(partial)['verdict']=='other'
    changed=deepcopy(good)
    changed['facts']['audit']['roles']['Ассистент']['case']='SINGLE'
    reject(prepare,changed)
    unaudited=deepcopy(good)
    del unaudited['facts']['audit']
    assert not prepare(unaudited)['complete']
    skipped=deepcopy(facts)
    skipped['audit']['recovery']={'Отказ':dict(source='S1',exclude='Не понадобится.')}
    reject(md.plan_audit,skipped)
    skipped['audit']['recovery']={'Отказ':dict(source='S1',open='Нет безопасного способа вызвать отказ.')}
    assert not md.plan_audit(skipped)['ready'] and md.coverage(skipped)['verdict']=='other'
    for field,index in (('binding',2),('rollback',3)):
        absent=deepcopy(good)
        del absent['facts']['checks'][index]['cells']['pc'][field]
        assert md.coverage(absent['facts'])['verdict']=='other' and not prepare(absent)['complete']
        absent=deepcopy(good)
        absent['facts']['plan'][index]['effects']=[]
        assert not md.plan_audit(absent['facts'])['ready']
        changed=deepcopy(good)
        changed['facts']['checks'][index]['cells']['pc']['detail']='Другой результат.'
        reject(prepare,changed)
    no_retry=deepcopy(good)
    no_retry['journal']['events']=[e for e in no_retry['journal']['events']
        if not (e['kind']=='action' and e['text'].startswith('Повторить'))]
    reject(prepare,no_retry)
    signal=dict(name='Смена недели при наложении',source='unit · 3',open='Сигнал требует проверки.')
    suite=dict(id='unit',summary=dict(failed=1,failedSuites=1,complete=False),findings=[])
    check=deepcopy(good)
    audit=check['facts']['audit']
    del audit['noTests']
    audit['suites']=[suite]
    reject(prepare,check)
    suite['findings']=[signal]
    assert not prepare(check)['complete'] and not md.publication(check)['issues']
    assert md.coverage(check['facts'])['verdict']=='other'
    suite['summary'].update(suiteErrors=1)
    reject(prepare,check)
    suite['summary'].update(suiteErrors=0,skipped=1)
    reject(prepare,check)
    suite['summary'].update(suiteErrors=1,skipped=0)
    suite['findings'].append(signal)
    reject(prepare,check)
    suite['findings']=[dict(name=signal['name'],source='unit · 3',case='MOVE',basis='Проверен перенос ассистентом.'),
                       dict(name='Запуск набора',source='Повтор в чистой среде',authority='evidence',
                            exclude='Причина в недостающем модуле стенда, повтор собрал все тесты.')]
    audit['suites'].append(dict(id='repeat',summary=dict(complete=True,exitCode=0,total=2,passed=2,executed=2)))
    assert prepare(check)['complete'] and md.coverage(check['facts'])['verdict']=='ok'
    for mode in ('quick','bug','regression'):
        unit=UNIT if mode=='regression' else dict(UNIT,bug='B1',systemIndex=0)
        focused=example(mode,unit=unit)
        focused['facts']['audit']=dict(suites=[dict(id='unit',summary={'failed':1},findings=[signal])])
        trace=prepare(focused)
        assert not trace['complete'] and any(e.get('effect')=='riskOpen' for e in trace['events'])
        assert {e['case'] for e in trace['events'] if 'case' in e}=={'C1'}
        assert len(md.publication(focused)['issues'])==(0 if mode=='regression' else 1)
        focused['facts']['audit']['roles']=audit['roles']
        reject(prepare,focused)
    print('OK: roles, overlap, target identity, rollback and retry, exclusion evidence and failed suites')


def inherited_risks(server,client):
    """Signals from old quick reports and current tests survive into a later full acceptance."""
    args=('risks','901','--release','800','--branch','develop')
    page=dict(task='901',runs=[],next=None)
    server.pages={SEARCH:(200,page)}
    start=len(server.calls)
    def add(doc):
        server.logs[doc['run']]=doc
        page['runs'].insert(0,dict(report=RID,rid='800',tag='v3.34.0',
             cases=[dict(id='C1',platforms=['pc'])],**{k:doc[k] for k in api.SUMMARY}))
    server.meta=dict(id=RID,task='901',rid='800',tag='v3.34.0',branch='develop',
                     context='Дважды не прошёл тест переноса на другой неделе. Удалили фикстуры.')
    server.checks=[dict(id='C1',name='Перенос встречи')]
    before=cli(*args)
    assert before['runs']==0 and not before['open']
    old=j.finish(prepare(example('quick')),RID)
    old['skill']='3.0.4'
    add(old)
    assert not cli(*args[:-1],'canary')['runs']
    assert not cli('risks','901','--release','801')['runs']
    with patch.dict(server.meta,task='902'):
        reject(cli,*args)
    with patch.dict(server.meta,context='Не прошёл тест token=private'):
        assert 'private' not in qa.inline(cli(*args))
    snapshot=cli(*args)
    assert len(snapshot['open'])==1 and 'другой неделе' in snapshot['open'][0]['name']
    quick=example('quick')
    quick['facts']['audit']=dict(suites=[dict(id='unit',summary={'failed':1},findings=[
        dict(name='Делегирование',source='Тест 3',open='Вне быстрых шагов.')])])
    add(j.finish(prepare(quick),RID))
    reject(hub.send,client,example(),{},None)
    snapshot=cli(*args)
    assert snapshot['runs']==2 and len(snapshot['open'])==2
    follow=example()
    audit=follow['facts']['audit']
    audit['history']=snapshot
    assert not md.plan_audit(follow['facts'])['ready']
    audit['prior']={r['id']:dict(source='S1',case='C1',basis='Проверен соответствующий путь.') for r in snapshot['open']}
    assert md.plan_audit(follow['facts'])['ready']
    for value in (dict(task='902'),dict(release='801'),dict(branch='canary')):
        reject(api.verify_risks,snapshot,dict(follow['facts'],**value))
    follow=example(audit=audit)
    api.check_risks(client,follow['facts'])
    closed=j.finish(prepare(follow),RID)
    add(closed)
    assert not cli(*args)['open']
    reject(hub.send,client,follow,{},None)
    assert all(verb=='GET' for verb,path in server.calls[start:])
    print('OK: old and new quick runs, open risks, task, branch, release, privacy, stale history blocks POST')


def challenge_inputs(good):
    """Try to obtain a positive task decision for deliberately incomplete or contradictory evidence."""
    denied=0
    for attack in ('clean','field','erase-field','control','lose-close','overwrite','tamper','unmark',
                   'drop-all','fake-na','just-mask','missing-label','no-probe','mask-input','changed-expectation',
                   'spare-control','double-use','erase-identity','extra-effect','early-pass','hidden-contradiction',
                   'rewrite-added','rewrite-both'):
        data=deepcopy(good)
        f=data['facts']
        rev=f['analogs']['B1']
        c=f['checks'][1]
        p=f['plan'][1]
        cell=c['cells']['pc']
        probe=cell['probe']
        log=data['journal']['events']
        if attack=='field': probe['target']='rules.small'
        if attack=='erase-field':
            del rev['scan']['sites']['Form.2']
        if attack=='control':
            del rev['controlVia'],rev['targets']['Form.2']['controlCase']
        if attack=='lose-close': del probe['stages']['close']
        if attack=='overwrite': probe['stages']['input']='6'
        if attack=='tamper': p['input']['want']='6'
        if attack=='unmark': log[:]=[e for e in log if e.get('effect')!='analogScan']
        if attack=='drop-all':
            del rev['scan'],rev['targets']
            rev.update(component='Stepper',only='Видно одно поле.')
            del f['plan'][1:3],f['checks'][1:3]
            log[:]=[e for e in log if e.get('case') not in ('C2','C3')]
        if attack=='fake-na':
            p['na']={'pc':'вне теста'}
            cell.update(status='na')
        if attack=='just-mask':cell['detail']='Осталось 4.'
        if attack=='missing-label': c['actions']=[]
        if attack=='no-probe': del cell['probe']
        if attack=='mask-input':
            probe['stages']['input']='4'
            p['input']['expect']={'input':'4'}
        if attack=='changed-expectation': p['expected']='Совершенно другое ожидание.'
        if attack=='rewrite-added':
            c['expected']=p['expected']='Совершенно другое ожидание.'
        if attack=='rewrite-both':
            for collection in ('checks','plan'):
                for row in f[collection][1:3]:
                    row['precondition']='Лимит 9.'
        if attack=='spare-control':
            p['precondition']=c['precondition']='Лимит 9.'
        if attack=='double-use':
            rev['targets']['Form.2']['controlCase']='C4'
        if attack=='erase-identity':
            del cell['probe'],p['input']
        if attack=='extra-effect':
            p['effects']=[dict(id='hidden',expected='Сохранено',phase='transition')]
        if attack=='early-pass': probe['stages'].pop('reload')
        if attack=='hidden-contradiction':
            probe['stages'].update(request='3',response='409')
        try:
            report=md.publication(data)
            j.prepare(data,report)
            accepted=report['recap']['decision'].startswith('Задача принята.')
        except qa.Problem:
            accepted=False
        assert accepted==(attack=='clean'),attack
        denied+=not accepted
    assert denied==22
    print(f'OK: {denied} invalid submissions stopped or left open, complete control accepted')


def analog_control():
    """Start with a single known field. Discover the conditional sibling, then drive both input paths."""
    probe=dict(file='Form',model='rules.small',files={
        'Form':'<Stepper v-model="rules.small"/><section v-if="advanced"><stepper v-model="rules.large"/></section>'})
    scan=diagnostics.analog_scan(probe)
    other,=[key for key in scan['sites'] if key!=scan['seed']]
    assert scan['sites'][other]=='rules.large'
    expected='После открытия осталось 5.'
    def spec(key):
        target='rules.small' if key in ('C1','C4') else 'rules.large'
        via='typing' if key in ('C1','C2') else 'arrows'
        return dict(id=key,role='Редактор',source='S1',precondition='Лимит 3.',platforms=['pc'],
                    input=dict(target=target,via=via,kind='stepper',flow='remote',want='5'),
                    expected=expected,basis='Оба лимита редактора сохраняются после закрытия.')
    def scenario(fixed=False):
        audit=demo_audit()
        audit['review']=md.intake_stamp(audit,[spec('C1')])
        log=j.start('full',task=901,sources=[SOURCE,*INPUTS],plan=[spec('C1')],audit=audit)
        facts=dict(task='901',mode='full',release='800',frontend='web',backend='api',audit=audit,
                   plan=[spec('C1')],checks=[],issues=[dict(id='B1',title='Число сбрасывается',criterion='C1',
                   systems=[PC],steps=['Ввести 5, закрыть и открыть.'],expected=expected,actual='Осталось 3.')])
        review=dict(source='S1',handler='изменение значения',save='Проверка числа до записи',scan=scan,
                    via='typing',controlVia='arrows')
        facts['analogs']={'B1':review}
        def run(key,buggy,attempt=1):
            ref=dict(case=key,platform='pc',attempt=attempt)
            target='rules.small' if key in ('C1','C4') else 'rules.large'
            typing=key in ('C1','C2')
            action='Ввести 5' if typing else 'Стрелками до 5'
            probe=dict(target=target,via='typing' if typing else 'arrows')
            j.record(log,'setup','Лимит 3.',system=PC,**ref)
            j.record(log,'action',action,probe=probe,**ref)
            value='5' if typing else 5
            saved=3 if buggy and type(value)!=int else int(value)
            j.record(log,'action','Открыть снова',**ref)
            detail=f'После открытия осталось {saved}.'
            status='pass' if saved==5 else 'fail'
            probe['stages']=dict(before='3',input='5',blur='5',close=str(saved),read=str(saved),reload=str(saved))
            if saved==5:
                probe['stages'].update(request='5',response='ok')
            j.record(log,'observe',detail,effect='main',status=status,probe=probe,**ref)
            check=dict(id=key,name='Лимит '+key,role='Редактор',precondition='Лимит 3.',expected=expected,
                       actions=[action,'Открыть снова'],cells=dict(pc=dict(status=status,detail=detail,method='ui',probe=probe)))
            if attempt>1:
                facts['checks'][0]=check
            else:
                facts['checks'].append(check)
        run('C1',True)
        log=cli('append',data=dict(journal=log,analogs={'B1':review}))
        if fixed:
            j.record(log,'change','Исправлена обработка числа.',**UNIT)
            run('C1',False,2)
            facts['retests']=[dict(bug='B1',platform='pc',system=PC,status='Исправлен',build='42',
                note=expected,conditionMet=True,expectedMet=True)]
        else:
            facts['issues'][0]['relatedChecks']={'C2':['pc']}
        review['targets']={other:dict(case='C2',controlCase='C3')}
        facts['plan'].extend([spec('C2'),spec('C3'),spec('C4')])
        j.add_plan(log,facts['plan'][1:])
        run('C2',not fixed)
        run('C3',not fixed)
        run('C4',not fixed)
        j.record(log,'cleanup','Лимиты восстановлены.')
        return dict(facts=facts,journal=log)
    broken=scenario()
    report=md.publication(broken)
    assert md.failure_summary(report)=={'C1/pc':['B1'],'C2/pc':['B1']}
    assert 'rules.large' not in qa.inline(report) and 'analogs' not in qa.inline(report)
    assert prepare(broken)['complete'] and md.coverage(broken['facts'])['verdict']=='fix'
    del broken['facts']['issues'][0]['relatedChecks']
    reject(md.publication,broken)
    good=scenario(True)
    challenge_inputs(good)
    trace=prepare(good)
    assert trace['complete'] and md.coverage(good['facts'])['verdict']=='ok'
    assert len([e for e in trace['events'] if e.get('effect')=='riskBasis' and other in e['text']])==2
    supplement=deepcopy(good)
    current=supplement['facts']
    current.update(mode='supplement',issues=[],retests=[],checks=current['checks'][1:2],plan=current['plan'][1:2])
    current.pop('audit')
    log=supplement['journal']
    log.update(mode='supplement',events=[e for e in log['events'] if e.get('case') not in ('C1','C3','C4')
                                        and e.get('effect')!='planAudit'])
    followup=j.prepare(supplement,md.publication(good),base=RID)
    assert followup['complete'] and not any(e.get('case') in ('C1','C3') for e in followup['events'])
    log['events']=[e for e in log['events'] if e.get('effect')!='analogScan']
    reject(j.prepare,supplement,md.publication(good),base=RID)
    for kind in ('missing','unmapped','control','mock','client','action','finish','role','blocked','manual','open',
                 'value','limit','orphan'):
        data=deepcopy(good)
        facts=data['facts']
        review=facts['analogs']['B1']
        check=facts['checks'][1]
        if kind=='missing': del facts['analogs']
        if kind=='unmapped': del review['targets']
        if kind=='control': del review['targets'][other]['controlCase']
        if kind=='mock': check['cells']['pc']['method']='component'
        if kind=='client': check['cells']={'mobile':check['cells']['pc']}
        if kind=='action': check['cells']['pc']['probe']['via']='arrows'
        if kind=='finish': check['cells']['pc']['probe']['stages'].pop('read')
        if kind=='role': check['role']='Гость'
        if kind=='blocked': check['cells']['pc']['status']='blocked'
        if kind=='manual': review['extra']={'Max':'Третье поле из схемы'}
        if kind=='open': review['targets'][other]={'open':'Нет доступа.'}
        if kind=='value': check['cells']['pc']['probe']['stages']['input']='50'
        if kind=='limit': review['limit']='Часть настроек недоступна.'
        if kind=='orphan': facts['analogs']['B3']=deepcopy(review)
        coverage=md.coverage(facts)
        assert coverage['verdict']=='other' and (coverage['analogGaps'] or coverage['inputGaps']),kind
        reject(md.report,dict(facts,verdict='ok'))
        if kind in ('missing','unmapped','control','open'):
            assert 'rules.large' not in qa.inline(md.publication(data))
            partial=prepare(data)
            assert not partial['complete'] and any(e.get('effect')=='riskOpen' for e in partial['events'])
    for kind in ('tamper','reuse','only','exclude','mark','late','source','detail','action','device'):
        data=deepcopy(good)
        rev=data['facts']['analogs']['B1']
        events=data['journal']['events']
        if kind=='tamper': del rev['scan']['sites'][other]
        if kind=='reuse': rev['targets'][other]['case']='C1'
        if kind=='only': rev['only']='Полей нет.'
        if kind=='exclude': rev['targets'][other]={'exclude':'Вне задачи.'}
        if kind in ('mark','late'):
            mark=next(e for e in events if e.get('effect')=='analogScan')
            events.remove(mark)
            if kind=='late':
                events.append(dict(mark,at=j.now()))
        if kind=='source': rev['save']='Другая логика.'
        if kind=='device':
            next(e for e in events if e.get('case')=='C2' and 'system' in e)['system']['browser']='Chrome'
        if kind=='detail': data['facts']['checks'][1]['cells']['pc']['detail']='Сохранено 6.'
        if kind=='action': next(e for e in events if e.get('case')=='C2' and e['kind']=='action').pop('evidence')
        reject(prepare,data)
    facts=deepcopy(good['facts'])
    facts['analogs']['B1']['targets'][other]=dict(exclude='Пользователь исключил расширенные настройки.',authority='user')
    assert not md.coverage(facts)['analogGaps']
    print('OK: discovered sibling, separate controls, persisted value, fail links, journal order and unresolved risks')


def display_fixture(samples=None,*,broken=False,with_input=False):
    """Four values, one unit, two independent readings and the saved state."""
    values=['1','2','3','5']
    ids=['Y'+n for n in values]
    audit=demo_audit(case=ids[0])
    material=dict(kind='docs',text='Повтор раз в N лет. Под датой подсказка. Строка в форме показывает частоту.',
                  views={'1':"""<div>{{ t('annualHint', {date: dateText}) }}</div>
                              "withInterval":"Раз в {count} лет", "annualHint":"Каждый год {date}" """})
    audit['inventory'].update(diagnostics.source_scan({'S1':material}))
    audit['links'].update({'S1.1':ids,'S1.2':ids,'S1.3':ids})
    audit['displays']=[dict(refs=['S1.1'],target='repeat.period',variant='year',values=values,
                           outputs=['hint','summary'],basis='Сравнить два формата одного периода.')]
    plan=[]
    cells=[]
    for n,word in zip(values,['каждый год','раз в 2 года','раз в 3 года','раз в 5 лет']):
        display=dict(target='repeat.period',variant='year',value=n)
        hint='Повторяется '+word+' 15 апреля'
        summary=word.capitalize()+', 15 апреля'
        plan.append(dict(id='Y'+n,role='Редактор',precondition='Дата 15 апреля.',source='S1',platforms=['pc'],
                         expected='Сохранено правило '+word+'.',display=display,
                         effects=[dict(id='hint',phase='transition',expected=hint),
                                  dict(id='summary',phase='final',expected=summary)]))
        actual=dict(display=deepcopy(display),hint=hint,summary=summary)
        if broken:
            actual['hint']='Повторяется каждый год 15 апреля'
        if samples is not None:
            actual=samples[len(cells)]
        cells.append(dict(actual,status='fail' if broken and n!='1' else 'pass',method='ui',
                          detail='После открытия выбран период '+word+'.'))
    if with_input:
        plan[1]['input']=dict(target='repeat.period',via='arrows',flow='local',want='2')
        cells[1]['probe']=dict(target='repeat.period',via='arrows',
                              stages=dict(before='1',input='2',blur='2',close='2',read='2',reload='2'))
    audit['review']=md.intake_stamp(audit,plan)
    log=j.start('full',task=901,sources=[SOURCE,*INPUTS],plan=plan,audit=audit)
    facts=dict(task='901',mode='full',release='800',frontend='demo',backend='demo API',audit=audit,
               plan=plan,checks=[],handoff=False)
    if broken:
        facts['issues']=[dict(id='B1',title='Подпись не учитывает интервал',criterion='Y2',
            relatedChecks={'Y3':['pc'],'Y5':['pc']},systems=[PC],steps=['Изменить число лет.'],
            expected='Подпись учитывает число лет.',actual='Показан ежегодный повтор.')]
        facts['analogs']={'B1':dict(source='S1',component='Период',handler='Отрисовка',
            save='Сохранено правильное значение.',only='В упражнении одна условная подпись.')}
    for spec,cell in zip(plan,cells):
        ref=dict(case=spec['id'],platform='pc')
        steps=['Изменить период.','Открыть повторно.']
        j.record(log,'setup','Форма открыта.',system=PC,**ref)
        for effect,action in zip(spec['effects'],steps):
            anchor=None
            if 'probe' in cell and action==steps[0]:
                anchor={k:cell['probe'][k] for k in ('target','via')}
            j.record(log,'action',action,probe=anchor,**ref)
            name=effect['id']
            j.record(log,'observe',cell[name],effect=name,phase=effect['phase'],display=cell['display'],
                     status='pass' if cell[name]==effect['expected'] else 'fail',**ref)
        j.record(log,'observe',cell['detail'],effect='main',status='pass',probe=cell.get('probe'),**ref)
        facts['checks'].append(dict(id=spec['id'],name='Период '+spec['id'],role=spec['role'],actions=steps,
                                  precondition=spec['precondition'],expected=spec['expected'],cells=dict(pc=cell)))
    j.record(log,'cleanup','Данные упражнения удалены.')
    return dict(facts=facts,journal=log)


def display_control():
    good=display_fixture()
    f=good['facts']
    signals=f['audit']['inventory']['S1']['displays']['1']
    assert signals==dict(outputs=['hint','summary'],units=['year'],flags=['constantOrDateOnly','differentFormats'])
    assert md.plan_audit(f)['ready'] and md.coverage(f)['verdict']=='ok' and prepare(good)['complete']
    assert 'repeat.period' not in qa.inline(md.publication(good))
    for attack in ('no-review','no-control','default-only','split','missing','other-client','same-text',
                   'wrong-unit','other-value','wrong-input','other-role','other-state','orphan','no-summary'):
        case=deepcopy(f)
        audit=case['audit']
        plan=case['plan']
        if attack=='no-review': del audit['displays']
        if attack=='no-control': del plan[0]
        if attack=='default-only': del plan[1:]
        if attack=='split': del plan[1]['effects'][0]
        if attack=='missing': del plan[2]['display']
        if attack=='other-client': plan[1]['platforms']=['mobile']
        if attack=='same-text': plan[1]['effects'][0]['expected']=plan[0]['effects'][0]['expected']
        if attack=='wrong-unit':
            for spec in plan: spec['display']['variant']='week'
            audit['displays'][0]['variant']='week'
        if attack=='other-value': plan[1]['display']['value']='3'
        if attack=='wrong-input': plan[1]['input']=dict(target='other',via='typing',flow='local',want='2')
        if attack=='other-role': plan[1]['role']='Владелец'
        if attack=='other-state': plan[1]['precondition']='Дата 20 июня.'
        if attack=='orphan': audit['links']['S1.1']=['Y1']
        if attack=='no-summary': audit['displays'][0]['outputs']=['hint']
        assert md.plan_audit(case)['displayGaps'],attack
    for attack in ('hidden','date-only','wrong-count','missing','different-mode','component','late','edited','borrowed'):
        case=deepcopy(good)
        facts=case['facts']
        cell=facts['checks'][1]['cells']['pc']
        events=case['journal']['events']
        event=next(e for e in events if e.get('case')=='Y2' and e.get('effect')=='hint' and e['kind']=='observe')
        if attack=='hidden': cell['hint']='Повторяется каждый год 15 апреля'
        if attack=='date-only': cell['hint']='15 апреля'
        if attack=='wrong-count': cell['summary']='Раз в 5 лет, 15 апреля'
        if attack=='missing': del cell['hint']
        if attack=='different-mode': cell['display']['variant']='week'
        if attack=='component': cell['method']='component'
        if attack=='late':
            events.remove(event)
            events.append(dict(event,at=j.now()))
        if attack=='edited': event['text']='Другая подпись.'
        if attack=='borrowed': event['evidence']=next(e['evidence'] for e in events if e.get('case')=='Y3'
                                                      and e.get('effect')=='hint' and e['kind']=='observe')
        if attack in ('late','edited','borrowed'):
            reject(prepare,case)
        else:
            review=md.coverage(facts)
            assert review['verdict']=='other' and review['displayGaps'],attack
            if attack in ('hidden','date-only','wrong-count'):
                reject(md.publication,case)
    broken=display_fixture(broken=True)
    assert md.coverage(broken['facts'])['verdict']=='fix'
    assert md.failure_summary(md.publication(broken))=={k+'/pc':['B1'] for k in ('Y2','Y3','Y5')}
    assert prepare(broken)['complete']
    del broken['facts']['issues'][0]['relatedChecks']
    reject(md.publication,broken)
    # A locally correct input and a wrong dependent caption have separate verdicts.
    assert prepare(display_fixture(broken=True,with_input=True))['complete']
    # Source values and a constant label need explicit dispositions, including outside Vue.
    separate=deepcopy(f)
    scan=diagnostics.source_scan(dict(T=dict(kind='task',text='Интервалы 2, 3 и 5. Подсказка меняется.')))
    assert scan['T']['displays']['1']['values']==['2','3','5']
    a=separate['audit']
    a['inventory'].update(scan)
    a['links']['T.2']='Y1'
    assert not md.plan_audit(separate)['ready']
    a['displays'].append(dict(refs=['T.1'],open='Связь не установлена.'))
    assert not md.plan_audit(separate)['ready']
    a['displays'].pop()
    a['links']['T.1']=a['links']['S1.1']
    a['displays'][0]['refs'].append('T.1')
    assert md.plan_audit(separate)['ready']
    a['displays'][0]['values']=['1','2']
    separate['plan']=separate['plan'][:2]
    assert any('пропущено 5' in gap for gap in md.plan_audit(separate)['displayGaps'])
    fixed=example()['facts']
    a=fixed['audit']
    a['inventory'].update(diagnostics.source_scan(dict(S1=dict(kind='docs',text='Подсказка про срок фиксирована.'))))
    a['displays']=[dict(refs=['S1.1'],exclude='Справка о сроке не зависит от выбора.',authority='requirement')]
    assert md.plan_audit(fixed)['ready']
    del a['displays'][0]['authority']
    reject(md.plan_audit,fixed)
    assert not md.plan_audit(dict(mode='bug'))['gaps']
    print('OK: dependent captions, unit and value combinations, timing, independent readings and a single linked issue')


def integration(server,folder):
    root=Path(folder)
    client=hub.Client(server.url)
    data=example(supervised=True)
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
    server.pages={SEARCH:(200,dict(task='901',runs=[],next=None))}
    assert cli('start','bug')['mode']=='bug'
    assert cli('append',data={'journal':data['journal'],'events':[dict(kind='scope',text='Только ПК.')]})['events']
    server.lose=True
    out=hub.send(client,data,{},None)
    assert out['saved'] and out['opened'] and out['journal']['saved'] and server.calls.count(('POST',BASE))==1
    assert server.calls[-1]==('GET',BASE+'/'+current)
    assert server.submitted==md.publication(data) and 'journal' not in server.submitted
    assert 'supervision' not in server.submitted and server.logs[current]['complete']
    assert cli('investigate',RID,current,'--scope')['supervisor']['rounds']==3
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
    inherited_risks(server,client)
    server.pages={SEARCH:(200,dict(task='901',runs=[],next=None))}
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
        result=hub.send(client,example(supervised=True),{},None)
        assert result['saved'] and result['journal']['saved'] is False and result['journal']['status']==status
    server.error=None
    server.lose=server.hide=True
    uncertain=hub.send(client,example(supervised=True),{},None)
    assert uncertain['saved'] and uncertain['journal']['saved'] is None
    server.hide=server.lose=False
    count=len(server.calls)
    assert 'journal' not in hub.send(client,dict(data,journal=False,supervision=dict(unavailable='Нет исполнителя.')),{},None)
    assert len(server.calls)==count+3
    trace=prepare(data)
    for saved in (False,None):
        assert not api.deliver(client,trace,dict(saved=saved))['saved']
    assert len(server.calls)==count+3
    assert not list(root.iterdir())
    reject(client.request,'GET',BASE+'/../secret')
    reject(client.request,'POST',BASE+'/'+current)
    reject(client.request,'GET',BASE+'/'+current+'?other=secret')
    reject(client.request,'POST',BASE,b'{}',key='bad')
    reject(api.address,RID,current,case='C1&private=1')
    nearby=adjacent_control()
    import supervisor
    review=dict(stamp=supervisor._transition(nearby,'result')['stamp'],independent=True,findings=[])
    nearby['supervision']=supervisor._transition(dict(nearby,answer=review),'result',sources={'T':'test'},readings={})['supervision']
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
    display_control()
    analog_control()
    intake_control()
    audit_control()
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
