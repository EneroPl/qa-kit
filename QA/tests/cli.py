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
    def invoke(*args):
        return subprocess.run([sys.executable,'-X','utf8','qa.py',*args],cwd=home,timeout=15,
                              env={**os.environ,'QA_HUB_URL':'invalid'},input=b'not even valid JSON',capture_output=True)
    for cmd in ('publish','update-bug','publish-plan','publish-results'):
        task=['--task','901'] if cmd in ('publish','update-bug') else []
        call=invoke('hub',cmd,'--release','v2.10.0',*task)
        assert call.returncode and 'Без разрешения' in call.stderr.decode(),cmd
    for old in ('init','save','build','cycle','checkpoint','bank','assign','run','plan','record','import-retest','add'):
        assert invoke(old,'--task','901').returncode
    assert json.loads(invoke('doctor','--no-planfix','--platforms','pc').stdout)['platforms']==['pc']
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
