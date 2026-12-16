"""Synthetic contract tests. All HTTP stays on an ephemeral loopback server."""
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TAG = 'v2.10.0'
REPORT = '/api/reports/901'
REG = '/api/releases/87/regression/'
PLAN = f"""# Регресс {TAG}

- Релиз: 87
- План: {'a'*64}

## №901 · Учебное сохранение

- [ ] **901-pf-1** Открыть карточку
  - Описание: справка https://example.org/task/999
- [ ] **901-qa-3-1** Сохранить название
- [ ] **manual-01** Проверить доступность
- [ ] **manual-02** Повторить на мобильном
"""


class API(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send(self,payload,status=200,**headers):
        document = isinstance(payload,str)
        body = payload.encode() if document else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header('Content-Type','text/markdown; charset=utf-8' if document else 'application/json')
        for key,value in headers.items():
            self.send_header(key,value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        s = self.server
        body = self.rfile.read(int(self.headers.get('Content-Length',0)))
        if self.headers.get('Origin')!=s.url or self.headers.get('X-QA')!='1':
            return self.send({},403)
        if self.path=='/api/login' and self.command=='POST':
            assert set(json.loads(body))=={'login','password'}
            return self.send({},**{'Set-Cookie':s.session+'; HttpOnly; Path=/'})
        if self.headers.get('Cookie')!=s.session:
            return self.send({},401)
        if s.error:
            return self.send({'error':'private response'},s.error)
        if self.command=='POST':
            if self.headers['Content-Type']!='text/markdown; charset=utf-8':
                return self.send({},415)
            s.posts.append(self.path)
            text = body.decode()
            if self.path==REPORT+'.md':
                if s.remote==text:
                    return self.send(dict(id=s.ident,action='duplicate'))
                action = 'revision' if s.remote else 'new'
                if self.headers.get('X-QA-Retest')=='1':
                    action = 'retest'
                    s.version+=1
                    s.rev=0
                assert f'- Версия: {s.version}\n' in text
                s.rev+=1
                s.ident+=1
                s.remote=text
                return self.send(dict(id=s.ident,action=action,rev=s.rev,version=s.version))
            if self.headers.get('If-Match')!=s.etag or s.race:
                return self.send({},409)
            if self.path==REG+'plan.md':
                s.plan=text
                s.stale=False
            elif self.path==REG+'results.md':
                s.results=text
            else:
                return self.send({},404)
            s.etag='"next-'+secrets.token_hex(4)+'"'
            return self.send(dict(rev=1,summary={}))
        s.reads.append(self.path)
        if self.path=='/api/me':
            return self.send(dict(releases=[dict(id=87,tag=TAG),dict(id=88,tag=TAG+'1')]))
        if self.path=='/api/board/87':
            ref = dict(id=s.ident,task='901',release=TAG,version=s.version,rev=s.rev,format='md') if s.remote else None
            return self.send(dict(id=87,tag=s.tag,tasks=[dict(id='901',report=ref,treeLoaded=True)]))
        if self.path==REPORT+'.md':
            return self.send(s.other or s.remote) if s.remote else self.send({},404)
        if self.path==REPORT+f'/v{s.version}/r{s.rev}.md' and s.remote:
            return self.send(s.remote)
        if self.path in (REG+'plan.md',REG+'generated.md',REG+'results.md'):
            text = {REG+'plan.md':s.plan,REG+'generated.md':s.generated,REG+'results.md':s.results}[self.path]
            if not text:
                return self.send({},404)
            return self.send(text,ETag=s.etag,**{'X-Plan-Stale':str(int(s.stale))})
        return self.send({},404)

    do_POST = do_GET


def fail(fn,*args):
    try:
        fn(*args)
    except ValueError as err:
        assert 'private response' not in str(err)
        return
    raise AssertionError('Expected rejection')


def test(folder,s):
    for name in ('qa.py','mdreport.py','history.py','hub.py'):
        shutil.copyfile(ROOT/name,folder/name)
    sys.path.insert(0,str(folder))
    import hub
    import mdreport as md
    import qa

    def cli(cmd,*args,bad=False):
        proc = subprocess.run([sys.executable,'-X','utf8','qa.py',cmd,'--task','901',*args],
                              cwd=folder,capture_output=True,encoding='utf8',timeout=30)
        assert (proc.returncode!=0)==bad and 'Traceback' not in proc.stderr,proc.stderr
        return proc.stdout

    def run(*args):
        out = io.StringIO()
        with redirect_stdout(out):
            hub.main(list(args))
        value=out.getvalue()
        assert s.session not in value
        return value.strip()

    cli('init','--title','Учебный тест','--no-planfix','--release',TAG,'--platforms','all')
    draft = qa.read(ROOT/'examples/content.json')
    draft['verdict']='fix'
    draft['checks'][0]['actions']+='\n## Баг FAKE · строка внутри шага'
    first=draft['issues'][0]
    for i,kind in [(2,'incidental'),(3,'technical')]:
        draft['issues'].append(dict(first,id='QA-901-00'+str(i),anchor='b'+str(i),**{kind:True}))
    src=folder/'data.json'
    qa.save(src,draft)
    cli('save','--file',src)
    assert json.loads(cli('status'))['report'] is None
    cli('build','--existing',bad=True)
    assert not (folder/'Отчёты').exists()
    cli('build')
    report=Path(json.loads(cli('status'))['report'])
    assert report.name=='901-Report.md'
    original=qa.text(report)
    meta,sections=md.parse(original,'901',TAG,1)
    assert len(sections)==4 and meta['Вердикт']=='fix' and 'pc=fail' in sections['C-01'][1]['Платформы']
    assert sections['QA-901-001'][1]['Проверка']=='C-01' and 'QA-901-003' in sections
    assert {r['id'] for r in qa.regression_cases(qa.load('901'))}=={'901-C-01','QA-901-001'}
    fail(md.parse,original.replace('Проверка: C-01','Проверка: X'),'901',TAG)
    fail(md.parse,original.replace('Задача: 901','Задача: 902'),'901',TAG)
    fail(md.parse,original.replace(TAG,TAG+'1'),'901',TAG)
    fail(hub.origin,'http://example.org')
    fail(hub.origin,'https://example.org/redirect')
    args=['--release',TAG]
    task=[*args,'--task','901']
    assert '87' in run('me') and '901' in run('board',*args)
    fail(run,'get',*args,'--task','999')
    fail(run,'get',*task)
    fail(run,'get','--release','v2.10','--task','901')
    s.tag=TAG+'1'
    fail(run,'publish',*task)
    s.tag=TAG
    for bad in (original.replace('Задача: 901','Задача: 902'),original.replace(TAG,TAG+'1')):
        qa.write(report,bad)
        fail(run,'publish',*task)
    qa.write(report,original)
    assert not s.posts
    assert 'new' in run('publish',*task)
    assert 'duplicate' in run('publish',*task)
    s.other=original.replace(TAG,TAG+'1')
    s.reads.clear()
    snapshot=Path(run('get',*task))
    assert qa.read(snapshot)['markdown']==original and REPORT+'.md' not in s.reads
    assert REPORT+'/v1/r1.md' in s.reads
    assert qa.read(Path(run('get','--task','901','--latest')))['tag']==TAG+'1'
    fail(run,'publish',*task)
    s.other=None
    for bad in (original.replace('Задача: 901','Задача: 902'),original.replace(TAG,TAG+'1'),
                original.replace('Версия: 1','Версия: 2')):
        s.remote=bad
        fail(run,'get',*task)
    s.remote=original
    single=['--bug','QA-901-001','--platform','pc','--build','B','--status','Исправлен','--note','Проверено']
    cli('update-bug',*single)
    updated=qa.text(report)
    assert original.split('## Баг')[0]==updated.split('## Баг')[0]
    assert original.split('## Попутно')[1]==updated.split('## Попутно')[1] and 'Исправлен' in updated
    assert 'revision' in run('publish',*task)
    cli('build','--existing')
    assert qa.text(report)==updated and len(qa.load('901')['retests'])==1
    cli('record',*single)
    assert qa.text(report)==updated
    cli('build','--existing')
    s.rev+=1
    fail(run,'publish',*task)
    run('get',*task)
    assert 'retest' in run('publish',*task,'--new-retest')
    assert 'Версия: 2' in qa.text(report)
    cli('build','--existing')
    assert 'duplicate' in run('publish',*task)
    assert list(report.parent.iterdir())==[report]
    preserved=report.read_bytes()
    for code in (401,403,404,409,413,415,422):
        s.error=code
        fail(run,'publish',*task)
        assert report.read_bytes()==preserved
    s.error=None
    fail(run,'results',*args)
    s.plan=PLAN.replace('901-pf-1','999-pf-1')
    fail(run,'start',*args)
    s.plan=PLAN
    f=Path(run('start',*args))
    before=len(s.posts)
    assert qa.text(f)==PLAN
    def mark(key,status):
        run('mark','--file',str(f),'--item',key,'--status',status,'--note','Учебная проверка')
    def publish():
        run('publish-results',*args,'--file',str(f))
    fail(mark,'999','pass')
    mark('901-pf-1','pass')
    fail(publish)
    assert qa.text(f).count('- [ ]')==3
    for key,status in [('901-qa-3-1','fail'),('manual-01','blocked'),('manual-02','skip')]:
        mark(key,status)
    result=qa.text(f)
    for bad in (result.replace('Открыть','Запустить'), result.replace('Релиз: 87','Релиз: 88'),
                result.replace('a'*64,'b'*64), result.replace('[x]','[-]').replace('[!]','[-]').replace('[?]','[-]')):
        qa.write(f,bad)
        fail(publish)
    qa.write(f,result)
    assert len(s.posts)==before
    s.race=True
    fail(publish)
    s.race=False
    assert qa.text(f)==result
    publish()
    assert s.results==result and qa.text(Path(run('results',*args)))==result
    fail(publish)
    assert qa.text(f)==result and qa.text(Path(run('start',*args)))==PLAN
    s.etag='"stale"'
    s.stale=True
    fail(run,'start',*args)
    plan=Path(run('plan',*args))
    assert (plan.parent/'generated.md').is_file()
    qa.write(plan,qa.text(plan)+'\n- [ ] **manual-03** Ещё одна проверка\n')
    run('publish-plan',*args,'--file',str(plan))
    assert 'manual-03' in qa.text(Path(run('start',*args)))
    assert qa.text(f)==result
    # Existing HTML is kept byte for byte during local migration from registered facts.
    report.unlink()
    old=report.with_name('901-Report-v10.html')
    old.write_bytes(b'legacy fixture')
    cli('build','--existing')
    assert 'Версия: 10' in qa.text(report) and old.read_bytes()==b'legacy fixture'
    qa.write(report,qa.text(report).replace('Учебный тест','Ручная правка'))
    cli('build','--existing',bad=True)
    assert 'Ручная правка' in qa.text(report)
    cli('build','--existing','--reviewed')
    assert any('Ручная правка' in qa.text(p) for p in (qa.source('901').parent/'versions').glob('*.json'))
    # A colleague can adopt the exact report and edit one bug without a local registry.
    fail(run,'get',*task,'--adopt')
    report.unlink()
    qa.source('901').rename(folder/'kept.json')
    run('get',*task,'--adopt')
    assert qa.text(report)==s.remote
    cli('update-bug',*single)
    assert qa.text(report).count('Ретест ·')==s.remote.count('Ретест ·')+1
    assert not qa.source('901').exists() and old.read_bytes()==b'legacy fixture'


with tempfile.TemporaryDirectory() as tmp, HTTPServer(('127.0.0.1',0),API) as server:
    server.url='http://127.0.0.1:'+str(server.server_port)
    server.session='ygqa='+secrets.token_urlsafe(32)
    server.remote=server.other=server.results=None
    server.tag=TAG
    server.plan=server.generated=PLAN
    server.version=1
    server.ident=server.rev=server.error=0
    server.etag='"initial"'
    server.stale=server.race=False
    server.posts,server.reads=[],[]
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        with patch.dict(os.environ,{'QA_HUB_URL':server.url,'QA_HUB_SESSION':'','NO_PROXY':'*','no_proxy':'*'}), \
             patch('sys.stdin.isatty',return_value=True),patch('builtins.input',return_value='synthetic'), \
             patch('getpass.getpass',side_effect=lambda *args:secrets.token_urlsafe(16)), \
             patch('sys.stderr',new_callable=io.StringIO):
            test(Path(tmp).resolve(),server)
    finally:
        server.shutdown()
        thread.join()
print('OK: Markdown, session, exact task and release, revisions, retest, migration, regression scope and ETag conflicts')
