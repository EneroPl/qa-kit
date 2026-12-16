"""Portable CLI scenarios. All data, configuration and artifacts are synthetic."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from lxml import html

root = Path(__file__).resolve().parents[1]


def run(*args, bad=False):
    p = subprocess.run([sys.executable, 'qa.py', *args], cwd=work, env=env, capture_output=True,
                       text=True, encoding='utf8', timeout=40)
    assert (p.returncode != 0) == bad and 'Traceback' not in p.stderr, (args, p.stdout, p.stderr)
    return p.stdout


def load(name):
    return json.loads((work/name).read_text('utf8'))


def pack(**values):
    (work/'input.json').write_text(json.dumps(values, ensure_ascii=False), 'utf8')
    return 'input.json'


def build(key, data=None, *options, bad=False):
    args = ['build', '--html', '--task', key, *options]
    if data is not None:
        args.extend(['--file', pack(**data)])
    run(*args, bad=bad)
    if not bad:
        return html.fromstring(next((work/'Отчёты').glob(f'{key} — */{key}-Report.html')).read_text('utf8'))


def targets(key):
    return [c['platforms'] for c in load('regression/index.json')['cases'] if c['task'] == key]


with tempfile.TemporaryDirectory() as directory:
    work = Path(directory)/'QA'
    work.mkdir()
    for item in ('qa.py', 'diagnostics.py', 'build.py', 'history.py', 'compact.py', 'mdreport.py'):
        shutil.copyfile(root/item, work/item)
    for item in ('examples', 'templates'):
        shutil.copytree(root/item, work/item)
    env = {k: v for k,v in os.environ.items() if k.upper() in ('SYSTEMROOT', 'WINDIR', 'USERPROFILE', 'TEMP', 'TMP', 'APPDATA', 'LOCALAPPDATA')}
    env.update(PYTHONUTF8='1', PATH=str(Path(sys.executable).parent))
    profile = json.loads(run('doctor', '--platforms', 'pc', '--no-planfix'))
    assert 'android' not in profile and profile['planfix']=='отключён'
    assert not json.loads(run('doctor', '--platforms', 'a14', '--sdk', 'absent'))['android']['adb']
    run('doctor', '--ports', '65536', bad=True)
    log = work/'log.txt'
    log.write_text('ok\nFAIL hidden-token\nwarning\nerror\n','utf8')
    result = run('summary', '--file', log.name)
    assert 'hidden-token' not in result and json.loads(result)['markers']['error']['firstLines']==[2,4]
    report = pack(numTotalTests=2,numPassedTests=0,numFailedTests=1,numPendingTests=1,
                  testResults=[dict(name='unit.test.ts',assertionResults=[dict(status='failed')])])
    summary = json.loads(run('summary','--file',report))
    assert summary['skipped']==summary['failedSuites']==1 and summary['firstFailures'][0]['firstIndexes']==[0]
    demo = load('examples/desktop.json')
    check = demo['checks'][0]
    run('init', '--task','WEB','--title','Только ПК','--no-planfix','--platforms','pc')
    page = build('WEB',demo)
    assert page.xpath('//thead//th/@data-platform')==['pc'] and targets('WEB')==[['pc']]
    assert not page.xpath('//a[contains(@href,"planfix")]') and page.xpath('//*[@class="lead"]/text()')==[demo['summary']]
    assert page.xpath('//*[@id="platform-filter"]/parent::*[@hidden]')
    assert 'Planfix' not in page.xpath('//main')[0].text_content()
    assert json.loads(run('status','--task','WEB'))['noPlanfix']
    assert json.loads(run('doctor','--task','WEB'))['planfix']=='отключён'
    run('plan','--task','WEB','--quick')
    assert load('regression/task-WEB-quick.json')['cases'][0]['platforms']==['pc']
    run('plan','--task','WEB','--platforms','mobile',bad=True)
    old=load('tasks/WEB/results.json')
    build('WEB',{'planfix':'https://example.planfix.ru/task/42'},bad=True)
    build('WEB',{'checks':[dict(check,cells={'a16':check['cells']['pc']})]},bad=True)
    run('import-run','--file',pack(schema='yg-regression-1',build='T',rows=[dict(id='WEB-C-01',platform='a16',status='pass')]),bad=True)
    assert old==load('tasks/WEB/results.json')

    # The same input without a platform option should not infer Android.
    run('init','--task','AUTO','--title','Вывод из фактов')
    build('AUTO',demo)
    assert targets('AUTO')==[['pc']]
    mobile=dict(check,id='M1',cells={'mobile':check['cells']['pc']})
    page=build('AUTO',{'checks':[mobile]})
    assert targets('AUTO')==[['pc'],['mobile']]
    assert page.xpath('//thead//th/@data-platform')==['pc','mobile']
    build('AUTO',None,'--platforms','pc',bad=True)
    run('plan','--task','AUTO','--platforms','pc')
    assert [v['platforms'] for v in load('regression/task-AUTO-full-pc.json')['cases']]==[['pc']]
    assert targets('AUTO')==[['pc'],['mobile']]
    run('init','--task','BAD','--title','Ошибка','--platforms','pc,pc',bad=True)
    run('init','--task','BAD','--title','Ошибка','--platforms','ios',bad=True)

    # Explicit scope retains required blocked/unknown columns and skips not applicable cases.
    run('init','--task','FULL','--title','Полная матрица','--platforms','all')
    cells={**check['cells'],'a14':dict(status='blocked',detail='Эмулятор недоступен'),
           'mobile':dict(status='na',detail='Только ПК и приложение')}
    page=build('FULL',dict(checks=[dict(check,cells=cells)]))
    assert targets('FULL')==[['pc','a14','a16']]
    assert page.xpath('//thead//th/@data-platform')==['pc','mobile','a14','a16']
    assert page.xpath('//tr[@class="scenario"]/td/@data-state')==['pass','na','blocked','unknown']
    assert json.loads(run('status','--task','FULL'))['pending']==1

    # Previously stored snapshots must not leak after disabling the tracker.
    ticket='https://example.planfix.ru/task/100'
    run('init','--task','100','--title','Смена доступа','--planfix',ticket)
    initial=dict(**demo,planfixInfo=dict(asOf='2026-01-01',summary='Старые сведения'),
                 references=[['Старая ссылка',ticket],['Трекер','https://abc.planfix.ru/task/20'],['Макет','https://example.org/design']])
    page=build('100',initial)
    assert 'Старые сведения' in page.text_content()
    build('100',None,'--no-planfix')
    page=build('100')
    assert 'Старые сведения' not in page.text_content() and page.xpath('//a[starts-with(@href,"https:")]/@href')==['https://example.org/design']
    assert all(not c['planfix'] for c in load('regression/index.json')['cases'] if c['task']=='100')
    page=build('100',None,'--planfix',ticket)
    assert 'Старые сведения' not in page.text_content()
    print('OK: local diagnostics, logs, no tracker, PC, inferred clients, all clients, blocked/unknown, regression, access changes')
