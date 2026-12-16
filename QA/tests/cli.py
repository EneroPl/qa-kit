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
import mdreport as md
import history


def fixture():
    value=(ROOT/'examples/content.json').read_text('utf8')
    d=json.loads(value.replace('{{task}}','901').replace('{{branch}}','demo'))
    d.update(task='901',date='2026-12-16',title='Учебная проверка',release='v2.10.0',platforms=qa.PLATFORMS,
             branch='demo',planfix='',retests=[],evidence={},comparisons=[])
    return d


def browser():
    import compact
    pack=fixture()
    doc=compact.page_compact(pack,[],None)
    subprocess.run(['node',str(ROOT/'tests/template.cjs')],input=json.dumps({'fixture':doc}).encode(),check=True)


def state(folder):
    return {p.relative_to(folder):p.read_bytes() if p.is_file() else None for p in folder.rglob('*')}


with tempfile.TemporaryDirectory() as tmp:
    home=Path(tmp)
    for name in ('qa.py','hub.py','mdreport.py','diagnostics.py','history.py','qa-acceptance/VERSION'):
        (home/name).parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(ROOT/name,home/name)
    for path in ['tasks/901/results.json','Отчёты/901/901-Report.md','regression/index.html']:
        (home/path).parent.mkdir(parents=True,exist_ok=True)
        (home/path).write_bytes(b'preserve')
    start=state(home)
    def invoke(*args,raw=b'not even valid JSON'):
        return subprocess.run([sys.executable,'-X','utf8','qa.py',*args],cwd=home,timeout=15,
                              env={**os.environ,'QA_HUB_URL':'invalid'},input=raw,capture_output=True)
    for cmd in ('publish','update-bug','publish-plan','publish-results'):
        task=['--task','901'] if cmd in ('publish','update-bug') else []
        call=invoke('hub',cmd,'--release','v2.10.0',*task)
        assert call.returncode and 'Без разрешения' in call.stderr.decode(),cmd
    for old in ('init','save','build','cycle','checkpoint','bank','assign','run','plan','record','import-retest','add'):
        assert invoke(old,'--task','901').returncode
    assert json.loads(invoke('doctor','--no-planfix','--platforms','pc').stdout)['platforms']==['pc']
    assert invoke('doctor','--checkout',str(home),'--expected-branch','develop').returncode
    assert invoke('doctor','--checkout',str(home),'--expected-sha','19ac310').returncode
    plan=[dict(id='C1',platforms=['pc'],expected='Б')]
    run=dict(frontend='demo',backend='API',plan=plan,checks=[])
    result=json.loads(invoke('coverage',raw=json.dumps(run).encode()).stdout)
    assert result['verdict']=='other' and result['gaps'] and result['passed']==0
    run['checks']=[dict(id='C1',cells={'pc':dict(status='pass',detail='Б')})]
    assert json.loads(invoke('coverage',raw=json.dumps(run).encode()).stdout)['verdict']=='ok'
    log=b'0 errors\n0 failed\n10 errors\nfailed: private\n'
    markers=json.loads(invoke('summary','--stdin',raw=log).stdout)
    assert not markers['complete'] and markers['markers']['error']['firstLines']==[3,4]
    suite=dict(name='example',status='passed',assertionResults=[dict(status='passed')])
    good=dict(numTotalTests=1,numPassedTests=1,numFailedTests=0,success=True,testResults=[suite])
    def complete(data,expected=1,code=0):
        result=invoke('summary','--stdin','--exit-code',str(code),'--expected-tests',str(expected),
                      raw=json.dumps(data).encode())
        return json.loads(result.stdout)['complete']
    assert complete(good) and not complete(good,2) and not complete(good,code=1)
    assert not complete(dict(good,testResults=[dict(name='suite',status='failed')]))
    assert not complete(dict(good,numTotalTests=0,numPassedTests=0,testResults=[]),0)
    assert not complete(dict(good,numPendingTests=1))
    assert not complete(dict(good,numFailedTestSuites=1))
    assert state(home)==start
    assert invoke('--kit-version').stdout.strip()==(home/'qa-acceptance/VERSION').read_bytes().strip()

data=fixture()
doc=md.assemble(data,'901','v2.10.0',1)
item=dict(bug='QA-901-001',platform='pc',status='Исправлен',build='demo',note='Пройдено')
after=history.update(doc,'901','v2.10.0',[item])
assert after.count('Ретест ·')==1
assert md.merge(after,doc,'901','v2.10.0')==after
if '--browser' in sys.argv:
    browser()
print('OK: approval required before input, no local data or legacy writes, report history retained')
