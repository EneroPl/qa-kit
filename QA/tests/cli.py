"""No-approval and CLI regression tests. No production data or credentials."""
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import qa


def fixture():
    value=(ROOT/'examples/content.json').read_text('utf8')
    d=json.loads(value.replace('{{task}}','901').replace('{{branch}}','demo'))
    d.update(task='901',date='2026-12-16',title='Учебная проверка',release='v2.10.0',platforms=qa.CLIENTS,
             branch='demo',planfix='',retests=[],evidence={},comparisons=[])
    return d


def browser():
    import compact
    pack=fixture()
    doc=compact.page_compact(pack,[],None)
    subprocess.run(['node',str(ROOT/'tests/template.cjs')],input=json.dumps({'fixture':doc}).encode(),check=True)
    # The evaluator receives only measurements, never the fault label or expected outcome.
    import mdreport as md
    observed=json.loads(subprocess.check_output(['node',str(ROOT/'tests/template.cjs'),'--inputs'],input=b'{"form":1}'))
    controls=[None,'target','blur','request','request','response','read','reload','request',None]
    assert len(observed)==len(controls)
    for index,probe in enumerate(observed):
        spec=dict(id='C',platforms=['pc'],input=dict(target='rules.large',flow='remote',
                  via='arrows' if index>=8 else 'typing',want='5'))
        cell=dict(method='ui',status='pass',detail='Число проверено.',probe=probe)
        data=dict(plan=[spec],checks=[dict(id='C',actions=['Изменить лимит','Открыть снова'],cells=dict(pc=cell))])
        result=md.input_audit(data)
        expected=controls[index]
        if expected is None:
            assert not result['gaps'],result
        else:
            assert result['gaps'] and ('элемент' if expected=='target' else expected) in result['gaps'][0],result
    print('OK: isolated Chrome form, 8 seeded faults detected, 2 clean controls accepted')
    import runpy
    display_fixture=runpy.run_path(str(ROOT/'tests/journal.py'))['display_fixture']
    batches=json.loads(subprocess.check_output(['node',str(ROOT/'tests/template.cjs'),'--displays'],input=b'{"form":1}'))
    expected=[None,'hint','hint','summary','total','deadline','counter']
    assert len(batches)==len(expected)
    for samples,fault in zip(batches,expected):
        facts=display_fixture(samples)['facts']
        audit=facts['audit']
        audit['displays'][0]['outputs'].extend(['total','deadline','counter'])
        for spec,total,date in zip(facts['plan'],['75 ₽','150 ₽','225 ₽','375 ₽'],['11 мая','12 мая','13 мая','15 мая']):
            spec['effects'].extend(dict(id=name,phase='transition',expected=want)
                for name,want in [('total',total),('deadline',date),('counter',spec['display']['value'])])
        assert md.plan_audit(facts)['ready']
        audit['review']=md.intake_stamp(audit,facts['plan'])
        result=md.coverage(facts)
        assert {s.split('/')[-1] for s in result['displayConflicts']}==({fault} if fault else set()),result
        assert result['verdict']==('other' if fault else 'ok'),result
    print('OK: Chrome detected 6 seeded display errors including totals, deadlines and counts, clean control accepted')


def state(folder):
    return {p.relative_to(folder):p.read_bytes() if p.is_file() else None for p in folder.rglob('*')}


with tempfile.TemporaryDirectory() as tmp:
    home=Path(tmp)
    for name in ('qa.py','hub.py','mdreport.py','journal.py','journal_io.py','supervisor.py','isolated.py',
                 'diagnostics.py','history.py','qa-acceptance/VERSION'):
        (home/name).parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(ROOT/name,home/name)
    for path in ['tasks/901/results.json','Отчёты/901/901-Report.md','regression/index.html']:
        (home/path).parent.mkdir(parents=True,exist_ok=True)
        (home/path).write_bytes(b'preserve')
    start=state(home)
    def invoke(*args,raw=b'not even valid JSON'):
        return subprocess.run([sys.executable,'-X','utf8','qa.py',*args],cwd=home,timeout=15,
                              env={**os.environ,'QA_KIT_ORIGIN':'invalid'},input=raw,capture_output=True)
    for flags in ([],['--media-stdin']):
        call=invoke('bot','send',*flags)
        assert call.returncode and 'Traceback' not in call.stderr.decode() and not call.stdout
    for old in ('publish','get','pair','update-bug','publish-plan','publish-results','materials','resume'):
        assert invoke('hub',old,'--approve').returncode
    assert state(home)==start
    for old in ('init','save','build','cycle','checkpoint','bank','assign','run','plan','record','import-retest','add'):
        assert invoke(old,'--task','901').returncode
    assert json.loads(invoke('doctor','--no-planfix','--platforms','pc').stdout)['platforms']==['pc']
    assert json.loads(invoke('doctor','--devices','--platforms','pc,backend').stdout)['deviceCandidates']=={}
    assert invoke('doctor','--checkout',str(home),'--expected-branch','develop').returncode
    assert invoke('doctor','--checkout',str(home),'--expected-sha','19ac310').returncode
    with tempfile.TemporaryDirectory() as backend:
        (Path(backend)/'qa-revision.txt').write_text('85bc232bd2468bceafa96c4380923a9ce1cc0590')
        args=['doctor','--backend-checkout',backend,'--platforms','backend']
        result=invoke(*args,'--expected-backend-sha','85bc232')
        assert result.returncode==0
        server=json.loads(result.stdout)
        assert 'backend' in server and 'frontend' not in server and 'android' not in server
        for key,value in [('branch','develop'),('sha','19ac310')]:
            mismatch=invoke(*args,'--expected-backend-'+key,value)
            assert mismatch.returncode and 'бэкенда' in mismatch.stderr.decode()
    plan=[dict(id='C1',platforms=['pc'],expected='Б')]
    run=dict(frontend='demo',backend='API',plan=plan,checks=[])
    result=json.loads(invoke('coverage',raw=json.dumps(run).encode()).stdout)
    assert result['verdict']=='other' and result['gaps'] and result['passed']==0
    run['checks']=[dict(id='C1',cells={'pc':dict(status='pass',detail='Б')})]
    assert json.loads(invoke('coverage',raw=json.dumps(run).encode()).stdout)['auditGaps']
    assert not json.loads(invoke('plan-audit',raw=json.dumps(run).encode()).stdout)['ready']
    material=(ROOT/'qa-acceptance/references/example.md').read_text('utf8')
    demo=json.loads(material.split('```json')[3].split('```')[0])
    run.update(task='901',release='800',audit=demo['audit'])
    run['plan'][0].update(source='S1',role='Редактор',precondition='Проект синий',expected='Цвет остаётся синим.')
    run['checks'][0].update(role='Редактор',precondition='Проект синий')
    original=dict(T=dict(kind='task',text='Переименовать проект.'),S1=dict(kind='docs',text='Цвет сохраняется.'),
                  M=dict(kind='design',text='Синяя метка.'),E=dict(kind='environment',text='Редактор может менять название.'))
    assert json.loads(invoke('source-scan',raw=json.dumps(original).encode()).stdout)==run['audit']['inventory']
    markup='<Counter v-model="data.first" @input="save" /><counter v-model.number="data.second" />'
    probe=dict(file='Form',model='data.first',files=dict(Form=markup,Panel=(
        '<!-- <Counter v-model="hidden" /> --><Field :model-value="n" @change="save" />'
        '<Other v-model="unrelated" /><Counter :model-value="choose(privateValue)" />')))
    found=invoke('analog-scan',raw=json.dumps(probe).encode())
    assert json.loads(found.stdout)['sites']=={'Form.1':'data.first','Form.2':'data.second',
                                               'Panel.1':'n','Panel.2':'dynamic'}
    assert b'privateValue' not in found.stdout and not found.stderr
    for handler in ('Number.isInteger','normalize','save'):
        form='<Stepper v-model="data.a"/><Other v-model="data.b"/><Button v-model="data.c"/>'
        code=f'<script>function validate(data) {{return {handler}(data.a) && {handler}(data.b)}} // {handler}(data.c)\n</script>'
        shared=dict(file='Edit',model='data.a',files={'Edit':form,'Logic':code})
        scan=json.loads(invoke('analog-scan',raw=json.dumps(shared).encode()).stdout)
        assert scan['sites']=={'Edit.1':'data.a','Edit.2':'data.b'} and scan['reasons']['Edit.2']=='logic'
        assert scan['paths']=={'Edit.1':['typing','arrows']}
    cues={'T':dict(kind='task',text='Поле меняется с клавиатуры, стрелками или вставкой из буфера.')}
    assert json.loads(invoke('source-scan',raw=json.dumps(cues).encode()).stdout)['T']['methods']['1']==[
        'typing','arrows','paste']
    for bad in [dict(probe,model='missing'),dict(probe,files=dict(Form=markup*2)),
                dict(probe,files={'../Form':markup}),dict(probe,path='local')]:
        assert invoke('analog-scan',raw=json.dumps(bad).encode()).returncode
    def audited(materials):
        return json.loads(invoke('plan-audit',raw=json.dumps(dict(facts=run,materials=materials)).encode()).stdout)
    assert not json.loads(invoke('plan-audit',raw=json.dumps(run).encode()).stdout)['ready']
    accepted=audited(original)
    assert accepted['ready'] and accepted['review']==run['audit'].pop('review')
    # A complete matrix for the default value used to be sufficient.
    source=dict(kind='docs',text='Повтор раз в N лет в день и месяц начала. Под датой подпись. Строка в форме меняется.',
                views={'1':"""{{ t('captionHint',{date: maskedDate}) }} withInterval {count}"""})
    risk=dict(original,S1=source)
    scan=invoke('source-scan',raw=json.dumps(risk).encode())
    assert scan.returncode==0 and b'maskedDate' not in scan.stdout+scan.stderr
    run['audit']['inventory']=json.loads(scan.stdout)
    signal=run['audit']['inventory']['S1']['displays']['1']
    assert signal==dict(outputs=['hint','summary'],units=['year'],flags=['constantOrDateOnly','differentFormats'])
    run['audit']['links'].update({'S1.2':'C1','S1.3':'C1'})
    blocked=audited(risk)
    assert not blocked['ready'] and 'review' not in blocked and blocked['displayGaps']
    assert any('source-scan' in gap for gap in audited(dict(risk,S1=dict(source,views={'1':'updated'})))['gaps'])
    for key in ['S1.2','S1.3']:
        del run['audit']['links'][key]
    methods=dict(original,T=dict(kind='task',text='Поле меняется с клавиатуры и стрелками.'))
    run['audit']['inventory']=json.loads(invoke('source-scan',raw=json.dumps(methods).encode()).stdout)
    blocked=audited(methods)
    assert not blocked['ready'] and any('arrows' in gap for gap in blocked['gaps'])
    run['audit']['inventory']=json.loads(invoke('source-scan',raw=json.dumps(original).encode()).stdout)
    assert json.loads(invoke('coverage',raw=json.dumps(run).encode()).stdout)['verdict']=='other'
    run['audit']['review']=accepted['review']
    assert not audited(dict(original,S1=dict(kind='docs',text='Цвет изменяется.')))['ready']
    assert not audited(dict(original,extra=dict(kind='docs',text='Нужно подтверждение.')))['ready']
    signals={'E':dict(kind='environment',text='1. Права ассистента ограничены. Вторую запись видит наблюдатель.\nКод 823644.')}
    indexed=invoke('source-scan',raw=json.dumps(signals).encode())
    assert indexed.returncode==0 and b'823644' not in indexed.stdout+indexed.stderr
    content=json.loads(indexed.stdout)['E']
    assert content['count']==3 and content['hints']=={'1':['Ассистент'],'2':['Наблюдатель']}
    assert state(home)==start
    assert json.loads(invoke('coverage',raw=json.dumps(run).encode()).stdout)['verdict']=='ok'
    card=dict(kind='bug',id='B1',criterion='C1',systems=[dict(platform='pc')],title='Имя',actual='Пусто')
    scoped=json.loads(invoke('retest-plan',raw=json.dumps(card).encode()).stdout)
    assert [t['platform'] for t in scoped['targets']]==['pc'] and not scoped['clarify']
    sample=dict(mode='bug',task='901',issues=[card],checks=[dict(run['checks'][0],name='Имя')],
                retests=[dict(bug='B1',status='Исправлен',platform='pc',build='42',note='Б',
                              system=dict(platform='pc'),conditionMet=True,expectedMet=True)])
    assert json.loads(invoke('preflight',raw=json.dumps(sample).encode()).stdout)['observations']==1
    assert invoke('preflight',raw=json.dumps(dict(sample,retests=[])).encode()).returncode
    assert state(home)==start
    result=invoke('coverage','--platforms','pc,backend',raw=json.dumps(run).encode())
    assert json.loads(result.stdout)['verdict']=='other'
    run=dict(backend='API',plan=[dict(id='S1',expected='Б')],
             checks=[dict(id='S1',cells={'backend':dict(status='pass',method='api',detail='GET вернул Б')})])
    result=invoke('coverage','--platforms','backend',raw=json.dumps(run).encode())
    partial=json.loads(result.stdout)
    assert partial['passed']==1 and partial['verdict']=='other' and partial['auditGaps']
    log=b'0 errors\n0 failed\n10 errors\nfailed: private\n'
    markers=json.loads(invoke('summary','--stdin',raw=log).stdout)
    assert not markers['complete'] and markers['markers']['error']['firstLines']==[3,4]
    suite=dict(name='example',status='passed',assertionResults=[dict(status='passed')])
    good=dict(numTotalTests=1,numPassedTests=1,numFailedTests=0,success=True,testResults=[suite])
    mismatch=dict(good,testResults=[dict(suite,assertionResults=[dict(status='failed')])])
    observed=json.loads(invoke('summary','--stdin','--exit-code','0','--expected-tests','1',
                               raw=json.dumps(mismatch).encode()).stdout)
    assert observed['failed']==1 and not observed['complete']
    def complete(data,expected=1,code=0):
        result=invoke('summary','--stdin','--exit-code',str(code),'--expected-tests',str(expected),
                      raw=json.dumps(data).encode())
        return json.loads(result.stdout)['complete']
    assert complete(good) and not complete(good,2) and not complete(good,code=1)
    assert not complete(dict(good,testResults=[dict(name='suite',status='failed')]))
    assert not complete(dict(good,numTotalTests=0,numPassedTests=0,testResults=[]),0)
    assert not complete(dict(good,numPendingTests=1))
    assert not complete(dict(good,numFailedTestSuites=1))
    cases=[dict(status='passed',fullName=name) for name in ('rename','reopen')]
    named=dict(good,numTotalTests=2,numPassedTests=2,expectedNames=['rename','reopen'],
               testResults=[dict(suite,assertionResults=cases)])
    assert complete(named,2)
    cases[1]=cases[0]
    compared=json.loads(invoke('summary','--stdin','--exit-code','0',raw=json.dumps(named).encode()).stdout)
    assert compared['missingNames']==compared['unexpectedNames']==1 and not compared['complete']
    assert 'rename' not in str(compared)
    assert state(home)==start
    assert invoke('--kit-version').stdout.strip()==(home/'qa-acceptance/VERSION').read_bytes().strip()

    # The only new local output is the final, portable iOS assignment.
    cmd=['ios-handoff','--platforms']
    for args in [('pc',),('mobile',),('backend',),('pc,backend',),('a16','--host','macos'),('a14','--ios','complete')]:
        assert json.loads(invoke(*cmd,*args).stdout)=={'needed':False}
    bug=dict(id='B-01',platform='a14',status='fail',title='Имя сбрасывается',precondition='Редактор',
             steps=['Изменить название','Сохранить и открыть повторно'],expected='Новое имя',
             actual='Прежнее имя',reproduced='2 из 2',build='demo 32')
    def handoff(bugs,*flags,**extra):
        data=dict(title='Изменение проекта',task=901,environment='develop',bugs=bugs)
        data.update(extra)
        return invoke(*cmd,'a14,a16','--host','unknown',*flags,raw=json.dumps(data).encode())
    for invalid in (dict(steps=[]),dict(title='QA Kit'),dict(title='QA Hub'),dict(title='Codex'),
                    dict(expected='https://private.invalid'),dict(actual='token=private'),
                    dict(platform='a61'),dict(status='invalid'),dict(iosChecked=True)):
        failed=handoff([dict(bug,**invalid)])
        assert failed.returncode and not failed.stdout and b'private' not in failed.stderr
    assert handoff([bug],task='../outside').returncode
    assert handoff([bug,dict(bug,actual='Другой результат')]).returncode
    assert state(home)==start
    filtered=[dict(bug,id='B-filter',title='Исключить',**r) for r in
              (dict(platform='pc'),dict(platform='mobile'),dict(status='Исправлен'),dict(status='pass'),
               dict(status='blocked'),dict(status='Не проверен'),dict(status='unknown'),dict(technical=True))]
    rows=[bug,dict(bug,platform='a16',status='Повторяется'),*filtered]
    result=json.loads(handoff(rows).stdout)
    assert result['needed'] and 'без проверки' in result['warning'] and result['count']==1
    path=Path(result['path'])
    assert path.parent.resolve()==home.resolve() and path.name=='iOS-Check-901.md'
    content=path.read_text('utf8')
    assert content.count('## B-01')==1 and 'Android 14, Android 16' in content
    assert all(s in content for s in [*bug['steps'],bug['actual'],bug['expected'],'360 CSS px','2 из 2','Статус на iOS'])
    assert not any(s in content for s in ['QA Kit','QA Hub','qa.py','Codex','Planfix','Исключить','a14'])
    assert json.loads(handoff(rows).stdout)==result
    assert set(state(home))-set(start)=={Path(path.name)}
    second=dict(bug,id='B-02',status='Частично исправлен')
    partial=json.loads(handoff([dict(bug,iosChecked=True),second],'--ios','partial').stdout)
    assert partial['count']==1 and 'часть' in partial['warning']
    remaining=Path(partial['path']).read_text('utf8')
    assert 'B-01' not in remaining and 'B-02' in remaining and path.read_text('utf8')==content
    no_bugs=json.loads(handoff([],limitations='Устройство недоступно',task=None).stdout)
    empty=Path(no_bugs['path']).read_text('utf8')
    assert no_bugs['needed'] and not no_bugs['count'] and 'Устройство недоступно' in empty
    assert 'Полнота списка не проверена' in empty and 'Статус на iOS' not in empty
    assert 'ожидающих проверки на iOS, нет' not in empty
    fixed=dict(bug,status='Исправлен')
    assert not json.loads(handoff([bug,fixed]).stdout)['count']
    assert json.loads(handoff([bug,fixed,dict(bug,status='Повторно открыт')]).stdout)['count']==1
    two=json.loads(handoff([bug,dict(bug,platform='a16'),fixed]).stdout)
    text=Path(two['path']).read_text('utf8')
    assert two['count']==1 and 'Android 16' in text and 'Android 14' not in text
    current=json.dumps(dict(title='Учебный прогон',task=903,bugs=[dict(bug,platform='a17'),bug])).encode()
    result17=json.loads(invoke(*cmd,'a17','--host','unknown',raw=current).stdout)
    content17=Path(result17['path']).read_text('utf8')
    assert result17['count']==1 and 'Android 17' in content17 and 'Android 14' not in content17
    across=json.loads(handoff([dict(bug,task=t) for t in (901,902)],task=None).stdout)
    assert across['count']==2 and all(f'№{t} · B-01' in Path(across['path']).read_text('utf8') for t in (901,902))
    assert handoff([dict(bug,task=902)]).returncode
    assert json.loads(handoff([dict(bug,systemIndex=1),dict(bug,systemIndex=2),
                               dict(fixed,systemIndex=1)]).stdout)['count']==1
    assert all(state(home)[file]==value for file,value in start.items())
    print('OK: iOS handoff, host and platform gates, standalone content, partial and empty coverage')

    before_cases=state(home)
    def task_file(data):
        response=invoke('task-handoff',raw=json.dumps(dict(facts=data)).encode())
        assert response.returncode==0,response.stderr
        return json.loads(response.stdout)
    example=json.loads((ROOT/'examples/desktop.json').read_text('utf8'))
    for skip in (sample,dict(sample,mode='quick',selectedBugs=['B1']),dict(sample,mode='quick'),
                 dict(example,mode='regression'),dict(example,handoff=False),dict(example,checks=[])):
        assert task_file(skip)=={'needed':False}
    example['iosHandoff']={'host':'unknown'}
    assert invoke('preflight',raw=json.dumps(example).encode()).returncode
    preview=json.loads(invoke('preflight',raw=json.dumps(dict(example,supervision=dict(unavailable='Изолированный тест интерфейса.'))).encode()).stdout)
    assert preview['failureLinks']=={'C-01/pc':['B-01'],'C-01/a17':['B-01']}
    assert preview['iosHandoffPreview']['count']==1
    assert preview['handoffPreview']==dict(cases=1,bugs=1,gaps=1)
    assert state(home)==before_cases
    for opts in (dict(bugs=[]),dict(issues=[])):
        assert invoke(*cmd,'a17',raw=json.dumps(dict(example,**opts)).encode()).returncode
    complete=dict(example,iosHandoff=dict(host='unknown',ios='complete'))
    assert not json.loads(invoke(*cmd,'a17',raw=json.dumps(complete).encode()).stdout)['needed']
    assert state(home)==before_cases
    ios=json.loads(invoke(*cmd,'a17',raw=json.dumps(dict(facts=example)).encode()).stdout)
    ios_path=Path(ios['path'])
    # Windows TEMP may use an 8.3 alias while the CLI returns the resolved directory.
    assert ios_path.parent.samefile(home)
    portable=ios_path.read_text('utf8')
    assert ios['count']==1 and 'жестом назад' in portable and 'Цвет стал серым' in portable
    result=task_file(example)['handoff']
    path=Path(result['path'])
    assert path.parent.samefile(home) and path.name=='Task-Cases-901.md'
    assert task_file(example)['handoff']==result and 'missing' not in result
    assert set(state(home))-set(before_cases)=={Path(path.name),Path(ios_path.name)}
    text=path.read_text('utf8')
    assert 'Вариант для клиента · Android' in text and 'Коснуться названия' in text
    assert 'Создайте отдельный' in text and 'Удалите только' in text and 'повторите' in text.lower()
    path.write_text('Ручная заметка','utf8')
    other=Path(task_file(example)['handoff']['path'])
    assert other!=path and other.read_text('utf8')==text and path.read_text('utf8')=='Ручная заметка'
    quick=dict(mode='quick',task='902',title='Цвет',branch='private-name',checks=[
        dict(id=f'C{i}',name=f'Цвет {i}',actions=[f'Выберите {i}'],expected=f'Виден {i}',
             cells=dict(pc=dict(status='pass',detail='Видно'))) for i in range(1,4)])
    options=dict(ids=['C3','C1','C2'],change='Смена оттенка',risk='private-name',
                 planfixUrl='https://yourgoods.planfix.ru/task/902?x=private',
                 exceptions={'C3':'Допускается анимация.'},cleanup='token=hidden')
    result=task_file(dict(quick,handoff=options))['handoff']
    text=Path(result['path']).read_text('utf8')
    assert result['missing']==['cleanup','risk'] and result['cases']==3 and not result['bugs']
    assert 'подтверждённых багов нет' in text and text.index('Цвет 3')<text.index('Цвет 1')
    assert 'Допускается анимация' in text and '/task/902)' in text and 'private' not in text and 'hidden' not in text
    assert 'planfixUrl' in task_file(dict(quick,handoff={'planfixUrl':'https://other.invalid/task/902'}))['handoff']['missing']
    assert invoke('task-handoff',raw=json.dumps(dict(quick,task='../escape')).encode()).returncode
    print('OK: automatic task handoff, priority, platform variants, exclusions, privacy, repeat and manual edits')

    # Time a child without copying any of its input, output, arguments or task data.
    before_time=state(home)
    assert json.loads(invoke('time','recent').stdout)==[] and state(home)==before_time
    key=json.loads(invoke('time','start','bug').stdout)['run']
    assert not invoke('time',key,'pc').returncode
    child=invoke('time',key,'tests','--',sys.executable,'-c',
                 "import sys;print(sys.stdin.read());sys.exit(7)",'do-not-store',raw=b'private-text')
    assert child.returncode==7 and child.stdout.strip()==b'private-text'
    assert invoke('time',key,'+not-a-stage').returncode
    assert not invoke('time',key,'cleanup').returncode
    result=json.loads(invoke('time',key,'finish:done','--platforms','pc').stdout)
    assert result['outcomes']['failed']==1 and result['platforms']==['pc']
    assert json.loads(invoke('time',key,'show').stdout)['spans'][2]['result']=='failed'
    contents=(home/'.qa-kit'/'timing.sqlite3').read_bytes()
    assert not any(s in contents for s in (b'do-not-store',b'private-text',b'not-a-stage'))
    print('OK: CLI timing across processes, isolated storage and child exit code')

if '--browser' in sys.argv:
    browser()
print('OK: malformed input rejected, no local data or legacy writes, old transport disabled')
