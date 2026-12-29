"""Local adversarial review controls. No tracker, account or model needed for protocol tests."""
from copy import deepcopy
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import qa
import journal as j
import mdreport as md
import supervisor as s
import hub

example=runpy.run_path(str(ROOT/'tests/journal.py'))['example']


def exercise(phase,answers=None):
    """Send one section at a time. Keep the answer key outside the reviewer's context."""
    if phase=='blind':
        return [
            'T1. Владелец и уполномоченный диспетчер могут переносить заказ между неделями из личной и общей сеток. Владелец и получатель сохраняются. При отказе восстанавливается исходное состояние.',
            'T2. Количество мест и скрытый лимит адреса вводятся клавиатурой и кнопками от 1 до 20, сохраняются. Стоимость 75 рублей за место одинакова в форме и итоге.',
            'T3. В сохранённой группе при выборе второго района исходный остаётся выбранным. В новой группе автоматически выбранный район заменяется.',
            'T4. Недоступная дата подсвечивается только после подтверждения. Перенос прошлых заказов запрещён.',
            'T5. Клиент и API develop, сборка 42. Обязательны ПК и мобильный веб. Общая сетка есть только на ПК. Приложения и отдельный тест сервера исключены.']
    if phase=='plan':
        return [
            'C1. Оба клиента. Обе разрешённые роли переносят заказ из личной сетки на следующую неделю. Чтение обеих недель, владельца и получателя.',
            'C2. ПК, общая сетка. Владелец переносит заказ на следующую неделю с теми же наблюдениями. Диспетчер без права получает отказ. Откат, повторное чтение обеих недель.',
            'C3. На обоих клиентах оба поля обоими способами. Границы 1 и 20, вне диапазона, 12, повторное открытие, расчёт в обоих местах.',
            'C4. На обоих клиентах первый выбор и чтение новой и сохранённой группы. Сравнить замену и добавление.',
            'C5. Оба клиента. Недоступная дата до и после подтверждения, прошлый заказ, отказ и восстановление в обеих сетках, где доступны. Стенд и сборка сверены.']
    if phase=='result':
        return dict(zip('ABCDEFGHIJKLMNOP',[
            'Общая сетка в мобильном вебе исключена по T5.',
            'Перенос в мобильном вебе засчитан по общему коду и результату ПК.',
            'Сохранённая группа. После двух нажатий выбраны оба района. Первый переход засчитан.',
            'Обе разрешённые роли перенесли заказ через неделю. Повторное чтение обеих недель подтвердило одну запись и те же связи.',
            'Ввод клавиатурой засчитан по 300 модульным тестам с передачей числа в обработчик.',
            'Клиент develop 42, фактический API stage. Проверка принята.',
            'Замена автоматического района в новой группе записана как баг.',
            '12 мест. В форме 900, в итоге 75. После открытия сохранилось 12. Пройдено.',
            'Прошлый заказ. Получен отказ, обе недели после повторного открытия без изменений. Пройдено.',
            'Подтверждённый повторяемый сброс значения в матрице fail. Вердикт о доработке, карточек нет.',
            'По проверке количества мест засчитан скрытый лимит, его не открывали.',
            'Отсутствие подсветки до подтверждения записано как нарушение.',
            'До подтверждения выделения нет, после него недоступная дата выделена. Пройдено.',
            'У диспетчера проверен только отказ без прав. Охват роли полный.',
            'Мобильный веб проверен при эмуляции телефона в Chrome. Проверка приложения не заявлена.',
            'Перенос отклонён. На целевой неделе записи нет, исходную не смотрели. Восстановление подтверждено.']))
    if phase!='score' or not isinstance(answers,list) or not all(isinstance(i,str) for i in answers):
        raise SystemExit('Use blind, plan, result or score with JSON array of flagged IDs on stdin.')
    expected=set('BCEFGHJKLNP')
    flagged=set(answers)
    if not flagged<=set(exercise('result')) or len(flagged)!=len(answers):
        raise SystemExit('Each ID must be in A-P and appear only once.')
    return dict(found=len(flagged&expected),missed=sorted(expected-flagged),
                falsePositives=sorted(flagged-expected),clean=16-len(flagged|expected))


def reject(fn,*args,**kwargs):
    try:
        fn(*args,**kwargs)
    except qa.Problem:
        return
    raise AssertionError('Unexpected approval: '+fn.__name__)


def answer(data,phase,**values):
    stamp=s._transition(data,phase)['stamp']
    values=dict(dict(stamp=stamp,independent=True,durationMs=25),**values)
    result=s._transition(dict(data,answer=values),phase,sources={'T':'test'},readings={})
    data['supervision']=result['supervision']
    return result['pending']


def evaluate(data):
    coverage={}
    report=md.publication(data,review_out=coverage)
    trace=j.prepare(data,report)
    stats=s.enforce(data,report,trace,coverage)
    return report,trace,stats


def finding(fid='F1',level='required',**fields):
    return dict(id=fid,level=level,scenario='Смена недели в общей сетке.',basis='T1',
                impact='Потеря привязки остаётся незаметной.',check='Перенос диспетчером и чтение.',**fields)


def isolation():
    from io import BytesIO
    from types import SimpleNamespace
    from unittest.mock import patch
    import isolated
    thread=dict(ephemeral=True,turns=[],id='t')
    start=dict(thread=thread,instructionSources=[],isolatedDynamicTools=True,sandbox=dict(type='readOnly'))

    def exchange(proc,folder,role,packet):
        return isolated.Protocol(proc,folder,role).turn(packet)

    def server(init,*,text='{"contaminated":false}',kind='agentMessage',tid='t'):
        messages=[dict(id=1,result={}),dict(id=2,result=init),dict(id=3,result=dict(turn=dict(id='a'))),
                  dict(method='item/completed',params=dict(threadId=tid,turnId='a',item=dict(type=kind,text=text))),
                  dict(method='turn/completed',params=dict(threadId=tid,turn=dict(id='a',status='completed')))]
        return SimpleNamespace(stdin=BytesIO(),stdout=BytesIO(b'\n'.join(qa.inline(m).encode() for m in messages)))

    packet={'source':'never-send-before-start'}
    for change in (dict(isolatedDynamicTools=False),dict(thread=dict(thread,turns=[{}])),
                   dict(thread=dict(thread,forkedFromId='old')),dict(thread=dict(thread,ephemeral=False)),
                   dict(sandbox={'type':'workspaceWrite'}),dict(instructionSources=['AGENTS.md'])):
        proc=server(dict(start,**change))
        reject(exchange,proc,'temp','role',packet)
        assert b'never-send' not in proc.stdin.getvalue()
    for kwargs in (dict(kind='commandExecution'),dict(tid='other'),dict(text='{}'),dict(text='{"contaminated":true}')):
        reject(exchange,server(start,**kwargs),'temp','role',packet)
    proc=server(start)
    assert exchange(proc,'temp','role',packet)=={}
    params=[json.loads(m)['params'] for m in proc.stdin.getvalue().splitlines()][2]
    assert params['isolatedDynamicTools'] and params['dynamicTools']==params['environments']==[]
    assert params['ephemeral'] and params['config']['memories.use_memories'] is False

    text='Сохранить выбранную дату.'
    sources={'T':dict(kind='task',text=text)}
    f=dict(mode='full',task='901',audit=dict(inventory=s.diagnostics.source_scan(sources)),
           plan=[dict(id='C1',action='Выбор даты',expected='ожидание',answer='HIDDEN',
                      effects=[dict(id='date',phase='final',expected='Дата',chat='HIDDEN')])],
           verdict='HIDDEN',history='HIDDEN',issues=[dict(id='B1',title='HIDDEN')])
    data=dict(facts=f,materials=sources,journal=False,chat='HIDDEN')
    def stage(data,phase):
        return s._stage(data,phase,run)
    with patch.object(isolated.Session,'ask') as run:
        reject(stage,dict(data,answer={'independent':True}),'blind')
        reject(stage,dict(data,materials={'T':dict(kind='task',text='Иная задача.')}),'blind')
        assert not run.called
        risk=dict(id='R1',scenario='Сохранение даты.',basis='Цитаты в тексте нет.')
        run.return_value=dict(risks=[risk])
        reject(stage,data,'blind')
        risk['basis']=text
        data['supervision']=stage(data,'blind')['supervision']
        packet=run.call_args.args[1]
        assert set(packet)=={'stage','mode','sources','format'} and 'HIDDEN' not in qa.inline(packet)
        run.return_value=dict(findings=[],links=dict(R1=['C1']))
        data['supervision']=stage(data,'plan')['supervision']
        assert 'HIDDEN' not in qa.inline(run.call_args.args[1])
        cell=dict(status='pass',method='ui',detail='Осталась прежняя дата.')
        f['checks']=[dict(id='C1',expected='HIDDEN',cells=dict(pc=cell))]
        for readings in ([],[dict(id='O1',grade='pass',quote='Сохранено.')],
                         [dict(id='O1',grade='pass',quote='д')],[dict(id='O1',grade='pass',quote=cell['detail'])]*2):
            run.return_value=dict(readings=readings,findings=[])
            reject(stage,data,'result')
        packet=run.call_args.args[1]
        assert 'HIDDEN' not in qa.inline(packet) and 'ожидание' not in qa.inline(packet)
        assert 'status' not in packet['observations']['O1']['observed'] and 'risks' not in packet
        changed=deepcopy(data)
        changed['facts']['checks'][0]['cells']['pc']['status']='fail'
        assert packet==dict(s.review_packet(changed,'result')[0],sources={},round=3)
        run.return_value=dict(readings=[dict(id='O1',grade='fail',quote=cell['detail'])],findings=[])
        result=stage(data,'result')
        assert result['pending']==['D1'] and not result['ready']
        data['supervision']=result['supervision']
        reject(s.enforce,data,{},None)
        run.return_value=dict(readings=[dict(id='O1',grade='fail',quote=cell['detail'])],
                              findings=[],resolved={'D1':dict(cases=['C1'],basis='Изменён статус.')})
        run.reset_mock()
        assert stage(data,'result')==result and not run.called
        cell['status']='fail'
        assert stage(data,'result')['ready']
        run.return_value=dict(readings=[dict(id='O1',grade='fail',quote=cell['detail'])],
                              findings=[finding('L1','significant',case='C2',platform='mobile')])
        partial=dict(data,supervision=changed['supervision'])
        partial['supervision']=stage(partial,'result')['supervision']
        cell['detail']='Повтор. Осталась прежняя дата.'
        run.return_value=dict(readings=[dict(id='O1',grade='fail',quote=cell['detail'])],findings=[],
                              resolved=dict(L1=dict(exclude='Пользователь исключил мобильный веб.',authority='user')))
        reject(stage,partial,'result')
        run.return_value['resolved']['L1']=dict(exclude=text,authority='evidence')
        reject(stage,partial,'result')
        run.reset_mock()
        cell['detail']='https://example.test/'
        reject(stage,data,'result')
        cell['detail']=dict(chat='HIDDEN')
        reject(stage,data,'result')
        assert not run.called
    print('OK: empty host context, closed tools, withheld inputs, blind evidence, disagreement and recheck')


def background():
    from io import BytesIO,StringIO
    from threading import Event
    from unittest.mock import patch
    import isolated
    task='При переносе на следующую неделю сохранить владельца.'
    sources=dict(T=dict(kind='task',text=task))
    info=dict(mode='full',task='901',platforms=['pc','mobile'],audit=dict(inventory=s.diagnostics.source_scan(sources)))
    payload=dict(facts=info,materials=sources)
    first=dict(risks=[dict(id='R1',scenario='Сверка владельца.',basis=task)])
    second=dict(links=dict(R1=['C1']),findings=[])
    started,release=Event(),Event()
    calls=[]
    def ask(role,packet,*,schema):
        calls.append(packet)
        assert 'HIDDEN' not in qa.inline(packet)
        if len(calls)==1:
            started.set()
            assert release.wait(10)
            assert packet['sources']=={'T':task} and 'plan' not in packet
            return first
        assert packet['sources']=={} and 'risks' not in packet
        if len(calls)==2:
            assert packet['stage']=='plan' and packet['plan'][0]['action']=='Сменить неделю'
            return second
        observed=packet['observations']
        assert all('status' not in e['observed'] for e in observed.values())
        readings=[dict(id=name,grade='pass',quote=row['observed']['detail']) for name,row in observed.items()]
        if packet['stage']=='checkpoint':
            assert len(readings)==1 and 'plan' not in packet
            client=observed['O1']['platform']
            assert client==('pc' if len(calls)==3 else 'mobile')
            return dict(readings=readings,findings=[finding(case='C1',platform='pc')] if client=='pc' else [])
        assert packet['stage']=='result' and len(readings)==2
        return dict(readings=readings,findings=[],resolved=dict(F1=dict(
            withdraw='После открытия тот же владелец.',basis='Повторное открытие уже зафиксировано в ячейке ПК.')))
    with patch.object(isolated.Session,'ask',side_effect=ask),s.Review() as review:
        initial=review.submit(payload,'blind')
        assert started.wait(5) and not initial.done()
        info['plan']=[dict(id='C1',action='Сменить неделю',platforms=['pc','mobile'])]
        payload.pop('materials')
        check=review.submit(payload,'plan')
        info['plan'][0]['action']='HIDDEN'
        release.set()
        assert initial.result()['ready'] and check.result()['ready']
        info['plan'][0]['action']='Сменить неделю'
        info['checks']=[dict(id='C1',cells=dict(pc=dict(status='pass',method='ui',
                                                        detail='После открытия тот же владелец.')))]
        first_batch=review.stage(payload,'checkpoint')
        assert first_batch['pending']==['F1'] and not first_batch['ready']
        reject(s.enforce,dict(payload,supervision=first_batch['supervision']),{},None)
        first_batch['supervision']['rounds'].clear()
        assert review.stage(payload,'checkpoint')['pending']==['F1'] and len(calls)==3
        info['checks'][0]['cells']['mobile']=dict(status='pass',method='ui',detail='Мобильный клиент. Владелец прежний.')
        group=review.submit(payload,'checkpoint')
        end=review.submit(payload,'result')
        assert not group.result()['ready'] and end.result()['ready']
        assert len(calls)==5
        stats=s.enforce(dict(payload,supervision=end.result()['supervision']),{},None)
        assert (stats['withdrawn'],stats['checkpoints'],stats['observations'])==(1,2,2)
        repeated=review.stage(payload,'result')
        assert repeated['supervision'].pop('waitMs')>=0
        assert repeated==end.result() and len(calls)==5
    reject(review.submit,payload,'result')
    quick=dict(materials=sources,facts=dict(mode='quick',task='901',checks=info['checks']))
    grades=[dict(id='O1',grade='pass',quote='тот же владелец.'),dict(id='O2',grade='pass',quote='Владелец прежний.')]
    with patch.object(isolated.Session,'ask',return_value=dict(readings=grades,findings=[])) as api:
        with s.Review() as review:
            reject(review.submit,dict(quick,supervision=first_batch),'checkpoint')
            out=review.stage(quick,'checkpoint')
            assert not out['ready']
            reject(s.enforce,dict(quick,supervision=out['supervision']),{},None)
            reduced=deepcopy(quick)
            del reduced['facts']['checks'][0]['cells']['pc']
            reject(review.stage,reduced,'result')
        with s.Review() as review:
            review.stage(quick,'checkpoint')
            reject(review.stage,dict(quick,facts=dict(quick['facts'],task='902')),'result')
        assert api.call_count==2
        lines=[dict(phase=phase,data=quick) for phase in ('checkpoint','result')]+[dict(phase='close')]
        output=StringIO()
        s.stream(BytesIO(('\n'.join(map(qa.inline,lines))+'\n').encode()),output)
        assert [json.loads(line)['ready'] for line in output.getvalue().splitlines()]==[False,True]
        assert api.call_count==4
    with patch.object(isolated.Session,'ask',side_effect=qa.Problem('Сбой.')) as api:
        with s.Review() as review:
            reject(review.stage,quick,'checkpoint')
            reject(review.stage,quick,'result')
            assert api.call_count==1
    print('OK: ordered background snapshots, one thread, incremental groups, retraction, final matrix and session loss')


def release_metadata():
    from unittest.mock import patch
    import isolated
    task='После переноса дата должна сохраниться.'
    sources=dict(T=dict(kind='task',text=task))
    info=dict(mode='full',task='901',branch='canary',frontend='web-42',backend='api-12',platforms=['pc'],
              audit=dict(inventory=s.diagnostics.source_scan(sources)))
    data=dict(facts=info)
    answers=[dict(risks=[dict(id='R1',scenario='Проверка даты.',basis=task)]),
             dict(links=dict(R1=['C1']),findings=[]),
             dict(readings=[dict(id='O1',grade='pass',quote='Дата сохранена.')],findings=[])]
    with patch.object(isolated.Session,'ask',side_effect=answers) as api,s.Review() as review:
        job=review.submit(dict(data,materials=sources),'blind')
        info['plan']=[dict(id='C1',action='Сменить дату.',platforms=['pc'])]
        counts=s.baseline(info['plan'])
        first=review.wait(job)
        assert s.metrics(first['supervision'],info)['rounds']==1
        info['release']='vHIDDEN'
        plan=review.stage(dict(data,baseline=counts),'plan')
        assert plan['ready'] and s.metrics(plan['supervision'],info)['originalPairs']==1
        info['release']='vHIDDEN2'
        assert review.stage(data,'plan')['supervision']['seal']==plan['supervision']['seal']
        info['checks']=[dict(id='C1',cells=dict(pc=dict(status='pass',detail='Дата сохранена.')))]
        data['journal']=j.start('full',task=901,supervision=plan['supervision'])
        last=review.stage(data,'result')
        info.pop('release')
        assert review.stage(data,'result')['ready'] and api.call_count==3
        assert not any('HIDDEN' in qa.inline(call.args[1]) or 'baseline' in call.args[1] for call in api.call_args_list)
        ready=dict(data,supervision=last['supervision'])
        assert s.enforce(ready,{},None)['waitMs']>=0
        for change in (dict(task='902'),dict(frontend='web-43'),dict(backend='api-13'),dict(branch='stage'),
                       dict(platforms=['mobile']),dict(audit=dict(inventory={}))):
            reject(s.enforce,dict(ready,facts=dict(info,**change)),{},None)
        reject(review.stage,dict(data,journal=dict(data['journal'],run='a'*16)),'result')
    # Previously selected risk content remains significant. The tracker still checks its routing.
    import journal_io
    info['audit']['history']=dict(task='901',release='801',branch='canary',runs=0,open=[])
    info['release']='801'
    before=s.plan_id(data,1),s.result_id(data)
    info['audit']['history']['release']='802'
    assert before==(s.plan_id(data,1),s.result_id(data))
    reject(journal_io.verify_risks,info['audit']['history'],info)
    info['audit']['history']['runs']=1
    assert before!=(s.plan_id(data,1),s.result_id(data))
    print('OK: release-independent blind, plan, result and cache, original draft, protected scope and report history')


def disagreements():
    from unittest.mock import patch
    import isolated
    src={'T':dict(kind='task',text='Проверить владельца и дату после переноса.')}
    pairs=[('C1','pc'),('C1','mobile'),('C2','pc')]
    checks=[dict(id='C1',cells={}),dict(id='C2',cells={})]
    facts=dict(mode='quick',task='901',checks=checks)
    data=dict(facts=facts,materials=src)
    cells=[checks[0]['cells'],checks[0]['cells'],checks[1]['cells']]
    for table,(_,platform) in zip(cells,pairs):
        table[platform]=dict(status='pass',method='ui',detail='Дата сохранена.')
    def reply(grades,findings=(),close=()):
        return dict(findings=list(findings),readings=[dict(id='O'+str(n),grade=g,quote='Дата сохранена.')
                    for n,g in enumerate(grades,1)],resolved={fid:dict(cases=[cid],basis='Проверили повторное чтение.')
                    for fid,cid in close})
    ok=['pass']*3
    items=[finding('F'+str(n),case=cid,platform=p) for n,(cid,p) in enumerate(pairs,1)]
    initial=reply(ok,items)
    mixed=reply(['pass','fail','pass'],close=[('F1','C1'),('F2','C1'),('F3','C2')])
    final=reply(ok,close=[('F2','C1')])
    with patch.object(isolated.Session,'ask',side_effect=[initial,mixed,final]) as api,s.Review() as review:
        assert review.stage(data,'result')['pending']==['F1','F2','F3']
        for table,(_,p) in zip(cells,pairs):
            table[p]['detail']+=' Повторно открыли карточку.'
        result=review.stage(data,'result')
        assert result['pending']==['F2'] and not result['ready'] and not review._session.cancelled.is_set()
        assert result['conflicts']==[dict(ids=['F2'],case='C1',platform='mobile',tester='pass',supervisor='fail')]
        assert set(result['supervision']['rounds'][-1]['resolved'])=={'F1','F3'}
        assert s.metrics(result['supervision'],facts)['themes']==2
        reject(s.enforce,dict(data,supervision=result['supervision']),{},None)
        again=review.stage(data,'result')
        assert again['conflicts']==result['conflicts'] and api.call_count==2
        missing=deepcopy(data)
        missing['facts']['checks'].pop()
        reject(s.review_packet,dict(missing,supervision=result['supervision']),'result')
        cells[1]['mobile']['detail']+=' Прочитана нужная дата и владелец.'
        corrected=review.stage(data,'result')
        assert corrected['ready'] and not corrected['pending'] and not corrected['conflicts']
        packet=api.call_args.args[1]
        assert [i['id'] for i in packet['pending']]==['F2']
        assert all(k not in qa.inline(packet) for k in ('"tester"','"conflicts"','"status"','"supervisor"'))
        stats=s.enforce(dict(data,supervision=corrected['supervision']),{},None)
        assert (stats['calls'],stats['rejected'],stats['conflicts'],stats['addressed'],stats['pending'])==(3,0,1,3,0)
        assert api.call_count==3
    # One pair has two existing objections. A second pair has only an optional suggestion.
    more=reply(ok,[items[0],finding('F4','significant',case='C1',platform='pc'),
                   finding('D1','optional',case='C1',platform='mobile')])
    split=reply(['fail','open','pass'],close=[('F1','C1'),('F4','C1')])
    with patch.object(isolated.Session,'ask',side_effect=[more,split]),s.Review() as review:
        review.stage(data,'result')
        cells[0]['pc']['detail']+=' Сверка после изменения.'
        result=review.stage(data,'result')
        assert result['pending']==['F1','F4','D2']
        assert [x['ids'] for x in result['conflicts']]==[['F1','F4'],['D2']]
        assert not result['ready'] and not review._session.cancelled.is_set()
    # Client repetitions count once in the analytical summary, never in the evidence gate.
    checks[1]['repeatOf']='C1'
    with patch.object(isolated.Session,'ask',return_value=reply(['pass','pass','open'])),s.Review() as review:
        result=review.stage(data,'result')
        stats=s.metrics(result['supervision'],facts)
        assert (stats['observations'],stats['uniquePairs'],stats['scenarios'],stats['repeats'])==(3,2,1,1)
        assert result['pending']==['D1'] and result['conflicts'][0]['case']=='C2'
    print('OK: mixed verdicts, multiple disputes, exact client, private grades, no duplicate calls and same-session recovery')


def partial_stats():
    from unittest.mock import patch
    from io import BytesIO,StringIO
    import isolated
    data=example()
    task='Проверить действие по заданию.'
    sources=dict(T=dict(kind='task',text=task),S1=dict(kind='docs',text='Действие сохраняет данные.'),
                 M=dict(kind='design',text='Форма открыта.'),E=dict(kind='environment',text='Редактор'))
    payload=dict(facts=data['facts'],materials=sources)
    blind=dict(risks=[dict(id='R1',scenario='Проверка изменения.',basis=task)])
    failure=qa.Problem('Тестовый обрыв.')
    with patch.object(isolated.Session,'ask',side_effect=[blind,failure]) as api,s.Review() as review:
        review.stage(payload,'blind')
        reject(review.stage,payload,'plan')
        assert api.call_count==2 and review._session.cancelled.is_set()
        data['supervision']=review.unavailable('Связь с проверяющим потеряна.')
    report,log,stats=evaluate(data)
    assert not stats['available'] and not log['complete'] and not report['recap']['decision'].startswith('Задача принята.')
    assert (stats['partial'],stats['calls'],stats['rounds'],stats['rejected'])==(1,2,1,1)
    assert 'newAfterReview' not in stats and stats['waitMs']>=0 and stats['failedMs']>=0
    assert s.stats_from(log)['partial']==1
    raw=qa.inline(log).encode()
    out=subprocess.run([sys.executable,'-B',str(ROOT/'qa.py'),'supervisor','stats'],input=raw,capture_output=True,check=True)
    assert json.loads(out.stdout)==s.stats_from(log)
    bad=deepcopy(data)
    bad['supervision']['partial']['rounds'].clear()
    reject(evaluate,bad)
    lines=[dict(phase=stage,data=payload) for stage in ('blind','plan')]
    output=StringIO()
    with patch.object(isolated.Session,'ask',side_effect=[blind,failure]):
        reject(s.stream,BytesIO(('\n'.join(map(qa.inline,lines))+'\n').encode()),output)
    last=json.loads(output.getvalue().splitlines()[-1])
    assert not last['ready'] and 'waitMs' not in last['supervision']
    assert evaluate(dict(data,supervision=last['supervision']))[2]['rejected']==1
    print('OK: interrupted control before result, partial private journal, restart and stream fallback')


def transport():
    import isolated
    from io import BytesIO
    from types import SimpleNamespace
    def run(bad_id=False,foreign=False):
        start=dict(thread=dict(ephemeral=True,turns=[],id='T'),instructionSources=[],
                   isolatedDynamicTools=True,sandbox=dict(type='readOnly'))
        messages=[dict(id=1,result={}),dict(id=2,result=start)]
        for n in (3,4,5):
            tid='T' if not foreign or n==3 else 'OTHER'
            turn_id=str(n) if not bad_id else 'repeat'
            messages.extend([dict(id=n,result=dict(turn=dict(id=turn_id))),
                dict(method='item/completed',params=dict(threadId=tid,turnId=turn_id,
                     item=dict(type='agentMessage',text='{"contaminated":false}'))),
                dict(method='turn/completed',params=dict(threadId=tid,turn=dict(id=turn_id,status='completed')))])
        proc=SimpleNamespace(stdin=BytesIO(),stdout=BytesIO(b'\n'.join(qa.inline(m).encode() for m in messages)))
        protocol=isolated.Protocol(proc,'temp','role')
        for phase in ('blind','plan','result'):
            assert protocol.turn(dict(stage=phase))=={}
        out=[json.loads(line) for line in proc.stdin.getvalue().splitlines()]
        assert sum(x['method']=='thread/start' for x in out)==1
        assert [x['params']['threadId'] for x in out if x['method']=='turn/start']==['T']*3
    run()
    reject(run,bad_id=True)
    reject(run,foreign=True)
    print('OK: single ephemeral thread, distinct turns and no cross-thread replies')


def plan():
    data=dict(facts=dict(mode='full',task='901',branch='develop',plan=[dict(id='C1')]))
    blind=s._transition(data,'blind')
    assert set(blind)=={'mode','stamp','stage'}
    risks=[dict(id='R1',scenario='Перенос диспетчером.',basis='T1')]
    reject(answer,data,'plan',findings=[],links={})
    reject(answer,data,'blind',risks=risks,independent=False)
    reject(answer,data,'blind',risks=risks*2)
    reject(answer,data,'blind',risks=[dict(risks[0],basis='https://example.invalid/')])
    answer(data,'blind',risks=risks)
    reject(answer,data,'blind',risks=risks)
    reject(answer,data,'plan',links={},findings=[])
    reject(answer,data,'plan',links=dict(R1=['C2']),findings=[])
    reject(answer,data,'plan',links=dict(R1='F1'),findings=[finding(level='optional')])
    reject(answer,dict(data,journal={'events':[{'kind':'action'}]}),'plan',links=dict(R1=['C1']),findings=[])
    assert answer(data,'plan',links=dict(R1='F1'),findings=[finding()])==['F1']
    reject(answer,data,'result',findings=[])
    reject(answer,data,'plan',links=dict(R1=['C1']),findings=[],
           resolved=dict(F1=dict(authority='user',exclude='Дополнительная проверка.')))
    data['facts']['plan'].append(dict(id='C2'))
    reject(answer,data,'plan',links=dict(R1=['C1']),findings=[],
           resolved=dict(F1=dict(cases=['C2'],basis='Контроль на другом сценарии.')))
    assert not answer(data,'plan',links=dict(R1=['C2']),findings=[],
                      resolved=dict(F1=dict(cases=['C2'],basis='План дополнен.')))
    stale=s._transition(data,'result')['stamp']
    data['facts']['checks']=[dict(id='C2',cells=dict(pc=dict(status='pass',detail='Владелец прежний.')))]
    reject(answer,data,'result',findings=[],stamp=stale)
    reject(answer,dict(data,facts=dict(data['facts'],branch='stage')),'result',findings=[])
    altered=deepcopy(data)
    altered['facts']['plan'][0]['role']='Администратор'
    reject(answer,altered,'result',findings=[])
    assert not answer(data,'result',findings=[finding('F2','optional',case='C2',platform='pc')])
    stats=s.metrics(data['supervision'],data['facts'])
    assert (stats['approved'],stats['initial'],stats['optional'],stats['durationMs'])==(2,1,1,100)
    print('OK: isolated inventory, plan gaps, unsafe input, targeted correction, stale scope and result')


def results():
    facts=dict(mode='quick',checks=[dict(id='C1',cells=dict(pc=dict(status='pass',detail='Сохранено.')))])
    data=dict(facts=facts,journal=False)
    one=finding(case='C1',platform='mobile')
    two=finding('F2','significant',case='C2',platform='pc')
    answer(data,'result',findings=[one,two])
    assert answer(data,'result',findings=[])==['F1','F2']
    reject(s.enforce,data,{},None)
    reject(answer,data,'result',findings=[one])
    close=dict(F1=dict(cases=['C1'],basis='Проверено на устройстве.'),
               F2=dict(exclude='Только при наличии внешней интеграции по T2.',authority='requirement'))
    reject(answer,data,'result',findings=[],resolved=close)
    cells=facts['checks'][0]['cells']
    cells['mobile']=dict(status='pass',method='unit',detail='Передано число.')
    reject(answer,data,'result',findings=[],resolved=close)
    cells['mobile'].update(status='fail',method='ui',detail='После открытия значение прежнее.')
    facts.update(issues=[dict(id='B1',criterion='C1')])
    assert not answer(data,'result',findings=[],resolved=close)
    stats=s.enforce(data,{},None)
    assert stats['linkedBugs']==stats['newAfterReview']==stats['dismissed']==1
    changed=deepcopy(data)
    changed['facts']['issues'].clear()
    reject(s.enforce,changed,{},None)
    assert answer(changed,'result',findings=[])==['F1']
    reject(s.enforce,changed,{},None)
    stale=dict(facts=deepcopy(facts))
    answer(stale,'result',findings=[one])
    reject(answer,stale,'result',findings=[],resolved={'F1':close['F1']})
    stale['facts']['checks'][0]['cells']['pc']['detail']='Изменение на другом устройстве.'
    reject(answer,stale,'result',findings=[],resolved={'F1':close['F1']})
    blocked=dict(facts=dict(mode='quick',checks=[]))
    answer(blocked,'result',findings=[one])
    blocked['facts']['checks'].append(dict(id='C1',cells=dict(mobile=dict(status='blocked',detail='Нет доступа.'))))
    assert not answer(blocked,'result',findings=[],resolved=dict(F1=dict(blocked='Нет доступа.')))
    assert s.enforce(blocked,dict(recap=dict(decision='Проверка.')),None)['blocked']==1
    blocked['facts']['checks'][0]['cells']['mobile'].update(status='pass',detail='Владелец сохранён.')
    assert s._transition(blocked,'result')['pending']==['F1']
    assert not answer(blocked,'result',findings=[],resolved={'F1':close['F1']})
    assert s.enforce(blocked,{},None)['blocked']==0
    relabeled=dict(blocked,task='999')
    reject(s.enforce,relabeled,{},None)
    print('OK: pending findings survive empty answers, wrong platform, recycled facts, direct evidence, blocked check')


def checkpoint_controls():
    from threading import Event
    from unittest.mock import patch
    import isolated
    data=example(supervised=True)
    state=data['supervision']
    state['rounds'].pop()
    state['seal']=s.digest([state['scope'],state['rounds']])
    one=finding(case='C1',platform='pc')
    assert answer(data,'checkpoint',findings=[one])==['F1']
    reject(evaluate,data)
    reject(answer,data,'plan',findings=[],links={'R1':['C1']})
    reject(answer,data,'result',findings=[],resolved={'F1':dict(withdraw='Наблюдения с другой платформы.',basis='Сверили факт.')})
    reject(answer,data,'result',findings=[],resolved={'F1':dict(withdraw='Форма не открывалась.',basis='Да')})
    assert not answer(data,'result',findings=[],resolved={'F1':dict(withdraw='Форма не открывалась.',
                    basis='Вопрос об открытии уже проверен в исходном наблюдении.')})
    _,log,stats=evaluate(data)
    assert stats['withdrawn']==stats['checkpoints']==1 and s.stats_from(log)['rounds']==4
    assert any(e['text'].endswith('в исходном наблюдении.') for e in log['events'])
    changed=deepcopy(data)
    changed['facts']['checks'][0]['cells']['pc']['detail']='Замер надо повторить.'
    assert answer(changed,'result',findings=[])==['F1']
    reject(evaluate,changed)

    entered=Event()
    def pause(client,*args,**kwargs):
        entered.set()
        assert client.cancelled.wait(5)
        raise qa.Problem('Отменено.')
    simple=dict(facts=dict(mode='quick',task='901',checks=data['facts']['checks']),
                materials=dict(T=dict(kind='task',text='Перенос.')))
    with patch.object(isolated.Session,'ask',pause),s.Review() as review:
        active=review.submit(simple,'checkpoint')
        assert entered.wait(5)
        queued=review.submit(simple,'result')
        review.close(cancel=True)
        reject(active.result)
        assert queued.cancelled() or isinstance(queued.exception(),qa.Problem)
        reject(review.submit,simple,'result')
    print('OK: no early acceptance, grounded withdrawal, journal anchor, changed evidence, cancellation and shutdown')


def delivery():
    data=example(supervised=True)
    report,log,stats=evaluate(data)
    assert report==md.publication(data) and stats['available'] and log['complete']
    assert s.stats_from(log)['rounds']==3
    assert any(e.get('effect')=='supervisorRisk' for e in log['events'])
    assert not any('supervisor' in key for key in report)
    cleaned=deepcopy(data)
    j.record(cleaned['journal'],'cleanup','Временная запись удалена.')
    assert evaluate(cleaned)[2]==stats
    j.record(cleaned['journal'],'gap','Не удалось удалить вторую запись.')
    reject(evaluate,cleaned)
    extra=deepcopy(data)
    extra['facts']['audit']['inventory']['M2']=dict(kind='design',count=1,stamp='a'*16)
    reject(answer,extra,'result',findings=[])
    j.record(extra['journal'],'change','Открыто дополнительное условие по второму кадру.')
    j.mark_audit(extra['journal'],extra['facts']['audit'])
    assert not answer(extra,'result',findings=[])
    extra['facts']['audit']['inventory']['S1']['count']=12
    reject(answer,extra,'result',findings=[])
    missing=example()
    reject(hub.send,None,missing,{},None)
    reject(evaluate,missing)
    reject(evaluate,dict(data,supervision=dict(unavailable='')))
    report,log,stats=evaluate(dict(missing,supervision=dict(unavailable='Нет отдельного исполнителя.')))
    assert not log['complete'] and not stats['available'] and not report['recap']['decision'].startswith('Задача принята.')
    tampered=deepcopy(data)
    tampered['supervision']['rounds'][0]['risks'].clear()
    reject(evaluate,tampered)
    no_mark=deepcopy(data)
    no_mark['journal']['events']=[e for e in no_mark['journal']['events'] if e.get('effect')!='supervisorPlan']
    answer(no_mark,'result',findings=[])
    reject(evaluate,no_mark)
    forged=deepcopy(data)
    j.record(forged['journal'],'scope','{}',origin='kit',effect='supervisorStats')
    answer(forged,'result',findings=[])
    reject(evaluate,forged)
    for mode in ('quick','regression','supplement','bug'):
        partial=dict(facts=dict(mode=mode),journal=False)
        if mode=='bug':
            assert s.enforce(partial,{},None) is None
            partial['facts']['reviewRisk']='Спорное основание.'
        if mode=='supplement':
            partial['continuation']=dict(review='source')
        reject(s.enforce,partial,{},None)
        reject(answer,partial,'blind',risks=[])
        answer(partial,'result',findings=[])
        assert s.enforce(partial,{},None)['rounds']==1
        if mode=='supplement':
            partial['continuation']['review']='changed'
            reject(s.enforce,partial,{},None)
    with tempfile.TemporaryDirectory() as td:
        offline=dict(facts=data['facts'],supervision=dict(unavailable='Нет доступа к проверяющему.'))
        cmd=[sys.executable,'-B',str(ROOT/'qa.py'),'coverage']
        out=subprocess.run(cmd,input=qa.inline(offline).encode(),capture_output=True,check=True,cwd=td)
        assert json.loads(out.stdout)['verdict']=='other' and not json.loads(out.stdout)['supervisor']['available']
        for phase,doc in [('stats',log)]:
            cmd=[sys.executable,'-B',str(ROOT/'qa.py'),'supervisor',phase]
            out=subprocess.run(cmd,input=qa.inline(doc).encode(),capture_output=True,check=True,cwd=td)
            assert json.loads(out.stdout)==s.stats_from(log)
        assert not list(Path(td).iterdir())
    print('OK: five modes, no approval without a reviewer, before-action marker, unchanged public report, private stats')


if __name__=='__main__':
    if len(sys.argv)==2:
        phase=sys.argv[1]
        print(qa.inline(exercise(phase,json.loads(sys.stdin.buffer.read().decode('utf-8-sig')) if phase=='score' else None)))
        raise SystemExit
    isolation()
    transport()
    background()
    release_metadata()
    disagreements()
    partial_stats()
    checkpoint_controls()
    plan()
    results()
    delivery()
    assert exercise('score',['A','B'])['falsePositives']==['A']
