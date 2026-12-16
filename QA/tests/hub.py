"""Disposable in-memory document service. No real credentials or workspace data."""
from contextlib import redirect_stdout,redirect_stderr
import hashlib
import os
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
import http.client
import io
import json
from pathlib import Path
import secrets
import sys
import tempfile
import threading
from unittest.mock import patch

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import qa
import hub

URL='https://unit.invalid'
TAG='v2.10.0'
REPORT='/api/reports/901'
TASK='/api/releases/87/tasks/901/'
REG='/api/releases/87/regression/'
PLAN=f"""# Регресс {TAG}

- Релиз: 87
- План: {'a'*64}

## №901 · Учебная задача

- [ ] **901-pf-1** Открыть карточку
  - Описание: справка https://example.org/task/999
- [ ] **901-qa-3-1** Сохранить название
- [ ] **manual-01** Проверить доступность
- [ ] **manual-02** Проверить приложение
"""


class API(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send(self,value,status=200,**headers):
        raw=isinstance(value,str)
        body=value.encode() if raw else json.dumps(value).encode()
        self.send_response(status)
        self.send_header('Content-Type','text/plain; charset=utf-8' if raw else 'application/json')
        for k,v in headers.items():
            self.send_header(k,v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        s=self.server
        body=self.rfile.read(int(self.headers.get('Content-Length',0)))
        s.calls.append((self.command,self.path))
        if self.path==hub.PAIR:
            assert self.command=='POST' and self.headers.get('Content-Type')=='application/json'
            assert self.headers.get('X-QA-Pair')=='1'
            assert not any(k in self.headers for k in ('Cookie','Origin','Authorization','X-QA-Codex'))
            data=json.loads(body)
            assert set(data)=={'digest'} and re.fullmatch('[a-f0-9]{64}',data['digest'])
            s.pending=data['digest']
            return self.send(s.offer)
        if s.pending and self.path=='/api/releases':
            token=self.headers['X-QA-Codex']
            assert token.startswith('codex_') and hashlib.sha256(token.encode()).hexdigest()==s.pending
            s.polls+=1
            return self.send({'releases':[]},401 if s.polls<s.after else 200)
        if (self.headers.get('X-QA-Codex')!=s.key or
                any(k in self.headers for k in ('Origin','X-QA','Cookie','Authorization'))):
            return self.send({},401)
        if s.redirect:
            return self.send({},302,Location='https://elsewhere.invalid/')
        if self.command=='POST':
            is_json=self.path in (TASK+'observations',REG+'results.json',hub.INBOX)
            if self.headers.get('Content-Type')!=('application/json' if is_json else 'text/plain; charset=utf-8'):
                return self.send({},415)
            s.posts+=1
            if s.error:
                return self.send({'error':'must not echo'},s.error)
            text=body.decode()
            if self.path==hub.INBOX:
                key=self.headers.get('Idempotency-Key')
                assert re.fullmatch('[0-9a-f]{32}',key) and 'If-Match' not in self.headers
                s.submission=json.loads(body)
                s.receipts[key]=s.receipt
                if s.drop:
                    self.close_connection=True
                    return
                return self.send(s.receipt)
            if is_json:
                data=json.loads(body)
                assert set(data)=={'tag','entries'} and data['tag']==TAG
                if self.path==TASK+'observations':
                    assert 'X-QA-Retest' not in self.headers
                    if self.headers.get('If-Match')!=s.match or s.race:
                        return self.send({},409)
                    text=hub.history.update(s.report,'901',TAG,data['entries'])
                else:
                    text=s.plan
                    for item in data['entries']:
                        key=re.escape(item['id'])
                        text=re.sub(r'^- \[ \] (\*\*'+key+r'\*\* .+)$',
                                    lambda m:f"- [{hub.MARKS[item['status']]}] {m[1]}\n  > {item['note']}",
                                    text,flags=re.M)
            if self.path in (REPORT+'.md',TASK+'observations'):
                if s.report is None:
                    assert self.headers.get('If-None-Match')=='*' and 'If-Match' not in self.headers
                elif self.headers.get('If-Match')!=s.match:
                    return self.send({},409)
                action='new' if not s.report else 'revision'
                if s.report==text:
                    action='duplicate'
                else:
                    if self.headers.get('X-QA-Retest')=='1':
                        action='retest'
                        s.version+=1
                        s.rev=0
                    assert f'- Версия: {s.version}\n' in text
                    if s.report:
                        s.history[REPORT+f'/v{s.version}/r{s.rev}.md']=(s.report,s.match)
                    s.ident+=1
                    s.match=f'"report-{s.ident}"'
                    s.rev+=1
                    s.report=text
                if s.drop:
                    self.close_connection=True
                    return
                return self.send(dict(action=action,id=s.ident,version=s.version,rev=s.rev,
                                      url=f'/reports/901/v{s.version}/r{s.rev}'))
            if self.headers.get('If-Match')!=s.etag or s.race:
                return self.send({},409)
            if self.path==REG+'plan.md':
                s.plan=text
                s.stale=False
            elif self.path==REG+'results.json':
                s.results=text
                s.run+=1
            else:
                return self.send({},404)
            s.etag='"'+secrets.token_hex(5)+'"'
            if s.drop:
                self.close_connection=True
                return
            return self.send(dict(rev=s.run or 1))
        if self.path=='/api/releases':
            return self.send(dict(releases=[dict(id=87,tag=TAG),dict(id=88,tag=TAG+'1')]))
        if self.path=='/api/releases/87/scope':
            ref=dict(id=s.ident,task='901',release=TAG,version=s.version,rev=s.rev,format=s.fmt) if s.report else None
            return self.send(dict(id=87,tag=s.tag,tasks=[dict(id='901',report=ref,otherReport=False)],
                                  regression=dict(outdated=s.stale,result=dict(rev=s.run,stale=s.stale))))
        if self.path.startswith(hub.INBOX+'/'):
            key=self.path.split('/')[-1]
            return self.send(s.receipts[key]) if key in s.receipts else self.send({},404)
        if self.path.startswith(TASK+'brief'):
            data=dict(task='901',release=TAG,version=s.version,rev=s.rev,format=s.fmt,title='Title',
                      verdict='fix',checks=1,text='not for model',bugs=[
                          dict(id='QA-901-00'+i,title='Demo',criterion='C',summary='large') for i in '12'])
            if '?' in self.path:
                bug=self.path.partition('?bug=')[2]
                if bug not in [b['id'] for b in data['bugs']]:
                    return self.send({},404)
                data.update(bug=dict(id=bug,criterion='C',summary='detail'),check=dict(id='C',actions='Step'))
            return self.send({**data,**s.swap},ETag=s.match)
        if self.path.startswith(REG+'plan.json'):
            selected=self.path.partition('?item=')[2]
            items=[]
            for line in s.plan.splitlines():
                m=hub.ROW.fullmatch(line)
                if m and (not selected or m[2]==selected):
                    items.append(dict(id=m[2],task='901',name=m[3],detail='instructions'))
            if selected and not items:
                return self.send({},404)
            return self.send(dict(rid=87,tag=TAG,stale=s.stale,items=items),ETag=s.etag,
                             **{'X-Plan-Stale':str(int(s.stale or s.stale_header))})
        if self.headers.get('Accept')!='text/plain':
            return self.send({},415)
        if self.path==REPORT+'.md':
            if s.other:
                return self.send(s.other,ETag='"foreign"')
            return self.send(s.report,ETag=s.match) if s.report else self.send({},404)
        if self.path in s.history:
            text,stamp=s.history[self.path]
            return self.send(text,ETag=stamp)
        if self.path==REPORT+f'/v{s.version}/r{s.rev}.md' and s.report:
            return self.send(s.report,ETag=s.match)
        if self.path in (REG+'plan.md',REG+'generated.md',REG+'results.md'):
            text={REG+'plan.md':s.plan,REG+'generated.md':PLAN,REG+'results.md':s.results}[self.path]
            if not text:
                return self.send({},404)
            return self.send(text,ETag=s.etag,**{'X-Plan-Stale':str(int(s.stale))})
        return self.send({},404)
    do_POST=do_GET


def pairing(s):
    target='QA Hub Codex:'+URL
    link=URL+'/#codex='+'Z'*32
    def attempt(*,url=link,after=2,old=None,ok=False,cancel=False,browser=True,auto=False):
        store={target:old}
        s.pending=None
        s.polls=0
        s.after=after
        s.offer=dict(url=url,code='1234ABCD',expiresIn=180,interval=3)
        def keys(name,value=None):
            assert name==target
            if value is not None:
                assert s.polls==after and hashlib.sha256(value.encode()).hexdigest()==s.pending
                store[name]=value
                s.pending=None
                s.key=value
            return store[name]
        now=0
        def delay(seconds):
            nonlocal now
            assert seconds==3 and store[target]==old
            if cancel:
                raise KeyboardInterrupt()
            now+=seconds
        capture=io.StringIO()
        stream=io.StringIO('JSON remains available')
        with patch.object(hub,'keychain',keys),patch.object(hub.time,'monotonic',lambda:now), \
             patch.object(hub.time,'sleep',delay),patch('sys.stdin',stream), \
             patch.dict(os.environ,{'DISPLAY':':fake'}),patch.object(hub.webbrowser,'open',return_value=browser) as opened, \
             redirect_stdout(capture),redirect_stderr(capture):
            try:
                qa.main(['hub','releases' if auto else 'pair'])
            except qa.Problem as error:
                assert not ok and (not old or old not in str(error))
            else:
                assert ok
        out=capture.getvalue()
        assert stream.tell()==0
        if (s.pending or store[target]!=old) and url==link:
            assert opened.call_count==1 and opened.call_args.args==(link,)
            assert '1234 ABCD' in out and (link in out)==(not browser)
        else:
            assert not opened.called and '#codex=' not in out
        assert (not s.pending or s.pending not in out) and 'codex_' not in out
        if ok and store[target]!=old:
            assert store[target] not in out and hashlib.sha256(store[target].encode()).hexdigest() not in out
        else:
            assert store[target]==old
        s.pending=None
    attempt(ok=True,auto=True)
    attempt(ok=True,old=secrets.token_urlsafe(35),browser=False)
    count=len(s.calls)
    attempt(ok=True,old=s.key)
    assert s.calls[count:]==[('GET','/api/releases')]
    s.redirect=True
    attempt(old=s.key)
    s.redirect=False
    attempt(after=90)
    assert s.polls==59
    attempt(cancel=True)
    for bad in (link+'!',link[:-1],link.replace('unit.invalid','unit.invalid.attacker.invalid'),
                link.replace('#codex','?next'),link.replace('https','http')):
        attempt(url=bad)
    s.calls.clear()


def inbox(root,s,first):
    def send(data,*,ok=True,approve=True):
        stream=io.TextIOWrapper(io.BytesIO(json.dumps(data).encode()))
        capture=io.StringIO()
        with patch('sys.stdin',stream),redirect_stdout(capture):
            try:
                qa.main(['hub','publish']+(['--approve'] if approve else []))
            except qa.Problem as error:
                assert not ok and s.key not in str(error)
                return str(error)
        assert ok and s.key not in capture.getvalue()
        return capture.getvalue().strip()
    count=len(s.calls)
    send(first,approve=False,ok=False)
    link='https://tracker.invalid/task/901'
    for wrong in [dict(task='999',planfixUrl=link),dict(planfixUrl='https://user@tracker.invalid/task/901'),
                  dict(planfixUrl=link+'/other'),dict(keywords=['x']*21),dict(keywords=['x'*101])]:
        send(dict(first,**wrong),ok=False)
    assert len(s.calls)==count and not list(root.iterdir())
    s.receipt=dict(status='pending',id=3,url='/#inbox/3')
    assert 'ожидает привязки' in send(first)
    assert s.calls[count:]==[('POST',hub.INBOX)]
    assert set(s.submission)=={'text','title'} and '- Задача:' not in s.submission['text']
    assert '- Релиз:' not in s.submission['text']
    s.receipt=dict(status='published',id=4,task='901',release=TAG,version=1,rev=1,url='/reports/901/v1/r1')
    assert send(dict(first,planfixUrl=link+'/?tracking=123#note')).endswith(URL+s.receipt['url'])
    assert s.submission['planfixUrl']==link and 'task' not in s.submission
    s.drop=True
    count=len(s.calls)
    assert send(dict(first,task=901,keywords=['demo'])).endswith(URL+s.receipt['url'])
    assert s.submission['task']=='901' and s.submission['keywords']==['demo']
    assert len(s.calls)==count+2 and s.calls[count]==('POST',hub.INBOX)
    assert s.calls[-1][0]=='GET' and s.calls[-1][1].startswith(hub.INBOX+'/')
    s.drop=False
    assert not list(root.iterdir())
    with tempfile.TemporaryDirectory() as tmp,patch.object(qa,'ROOT',Path(tmp)):
        s.receipt=dict(s.receipt,url='https://elsewhere.invalid/')
        reason=send(first,ok=False)
        assert 'elsewhere' not in reason and len(list(Path(tmp).rglob('*.md')))==1
        for status in (401,403,404,409,422,503):
            s.error=status
            count=s.posts
            reason=send(first,ok=False)
            assert s.posts==count+1 and len(list(Path(tmp).rglob('*.md')))==1
            assert ('hub pair' in reason)==(status==401)
        s.error=0


def test(root,s):
    def invoke(cmd,body=None,*,bad=False,approve=True,task='901',flags=()):
        args=['hub',cmd]
        if cmd=='publish':
            args+=['--exact']
        if cmd!='releases':
            args+=['--release',TAG]
        if cmd in ('publish','update-bug','get'):
            args+=['--task',task]
        if approve and body is not None:
            args+=['--approve']
        out=io.StringIO()
        data=io.TextIOWrapper(io.BytesIO(json.dumps(body).encode()))
        with patch('sys.stdin',data),redirect_stdout(out):
            try:
                qa.main([*args,*flags])
            except qa.Problem as err:
                assert bad and s.key not in str(err) and 'must not echo' not in str(err),str(err)
                return str(err)
        assert not bad,cmd
        value=out.getvalue().strip()
        assert s.key not in value
        if cmd in ('publish','update-bug'):
            assert value==f'Отчёт в QA Hub, редакция {s.rev}. {URL}/reports/901/v{s.version}/r{s.rev}'
            return value
        return json.loads(value)

    def clean():
        assert not list(root.iterdir()),'Unexpected local report data'

    facts=json.loads((ROOT/'examples/content.json').read_text('utf8').replace('{{task}}','901').replace('{{branch}}','demo'))
    facts.update(title='Учебный тест',date='2026-12-16',verdict='fix')
    for i,extra in [(2,{}),(3,dict(incidental=True)),(4,dict(technical=True))]:
        facts['issues'].append(dict(facts['issues'][0],id=f'QA-901-00{i}',anchor=f'b{i}',**extra))
    first=dict(facts=facts)
    item=dict(platform='pc',status='Исправлен',bug='QA-901-001',build='demo',note='Открывается')
    # All five modes default to text. No consent means no read, generation or write.
    with patch.object(hub.md,'assemble',side_effect=AssertionError):
        for cmd,body in [('publish',first),('update-bug',dict(entries=[item,item])),
                         ('publish',{}),('update-bug',dict(entries=[item])),('update-bug',{})]:
            invoke(cmd,body,bad=True,approve=False)
    assert not s.calls
    clean()
    s.redirect=True
    invoke('releases',bad=True)
    assert len(s.calls)==1
    s.redirect=False
    assert invoke('releases')['releases'][0]['tag']==TAG
    invoke('get',bad=True,task='999')
    invoke('get',bad=True)
    s.tag=TAG+'1'
    invoke('publish',first,bad=True)
    s.tag=TAG
    invoke('publish',dict(facts=dict(facts,task='902')),bad=True)
    invoke('publish',dict(facts=dict(facts,release=TAG+'1')),bad=True)
    assert not s.posts
    clean()
    invoke('publish',first)
    assert s.rev==1
    current=invoke('get')
    assert 'text' not in current and current['etag']==s.match and len(current['bugs'])==2
    assert all(set(row)=={'id','title','criterion'} for row in current['bugs'])
    selected=invoke('get',flags=('--bug',item['bug']))
    assert selected['check']['actions']=='Step' and 'bugs' not in selected
    invoke('get',bad=True,flags=('--bug','missing'))
    for swap in [dict(task='999'),dict(release='v2.10.1'),dict(rev=999)]:
        s.swap=swap
        invoke('get',bad=True)
    s.swap={}
    assert invoke('get',flags=('--full',))['text']==s.report
    invoke('publish',dict(first,etag=s.match))
    assert s.rev==1
    original=s.report
    s.other=original.replace(TAG,TAG+'1')
    assert invoke('get',flags=('--full',))['text']==original
    invoke('publish',dict(first,etag=s.match),bad=True)
    s.other=None
    for wrong in [original.replace('Задача: 901','Задача: 999'),original.replace(TAG,TAG+'1')]:
        s.report=wrong
        invoke('get',bad=True,flags=('--full',))
    s.report=original.replace('- Релиз: '+TAG+'\n','')
    s.fmt='html'
    assert invoke('get')['format']=='html'
    invoke('publish',dict(first,etag=s.match),bad=True)
    invoke('update-bug',dict(entries=[item],etag=s.match),bad=True)
    s.fmt='md'
    s.report=original
    clean()
    # Each invocation creates a new client and reads the report again.
    invoke('update-bug',dict(entries=[dict(item,bug='QA-901-003')],etag=s.match),bad=True)
    invoke('update-bug',dict(entries=[item],etag='"old"'),bad=True)
    invoke('update-bug',dict(entries=[item,item],etag=s.match),bad=True)
    invoke('update-bug',dict(entries=[item],etag=s.match),bad=True,flags=('--platforms','mobile'))
    s.drop=True
    count=s.posts
    invoke('update-bug',dict(entries=[item],etag=s.match))
    assert s.posts==count+1 and s.rev==2 and 'Исправлен' in s.report
    assert original.split('## Баг')[0]==s.report.split('## Баг')[0]
    assert original.split('## Баг QA-901-002')[1]==s.report.split('## Баг QA-901-002')[1]
    s.drop=False
    start=len(s.calls)
    invoke('update-bug',dict(entries=[item,dict(item,bug='QA-901-002')],etag=s.match))
    assert s.calls[start:]==[('GET','/api/releases'),('GET','/api/releases/87/scope'),
                             ('GET',TASK+'brief'),('POST',TASK+'observations')]
    assert s.rev==3 and s.report.count('Ретест ·')==3
    clean()
    invoke('results',bad=True)
    s.plan=PLAN.replace('901-pf-1','999-pf-1')
    invoke('start',bad=True)
    s.plan=PLAN
    start=len(s.calls)
    base=invoke('start')
    assert 'text' not in base and len(base['items'])==4 and 'detail' not in base['items'][0] and base['etag']==s.etag
    assert invoke('plan',flags=('--item','901-pf-1'))['items'][0]['detail']=='instructions'
    invoke('plan',bad=True,flags=('--item','missing'))
    s.stale_header=True
    invoke('start',bad=True)
    s.stale_header=False
    items=[dict(id=k,status=v,note='Учебный проход') for k,v in zip(
        ('901-pf-1','901-qa-3-1','manual-01','manual-02'),('pass','fail','blocked','skip'))]
    payload=dict(entries=items,etag=s.etag)
    count=s.posts
    for entries in [[],items[:-1],[dict(x,status='skip') for x in items],items+[dict(items[0],id='999')]]:
        invoke('publish-results',dict(entries=entries,etag=s.etag),bad=True)
    assert s.posts==count
    s.race=True
    invoke('publish-results',payload,bad=True)
    s.race=False
    invoke('publish-results',payload)
    assert s.calls[-1]==('POST',REG+'results.json')
    assert not any('.md' in path for method,path in s.calls[start:])
    assert all(f'[{mark}]' in s.results for mark in 'x!?-')
    invoke('publish-results',payload,bad=True)
    assert invoke('results',flags=('--full',))['text']==s.results
    s.drop=True
    invoke('publish-results',dict(payload,etag=invoke('start')['etag']))
    s.drop=False
    assert s.run==2
    s.stale=True
    invoke('start',bad=True)
    assert invoke('plan')['stale']
    assert invoke('generated',flags=('--full',))['text']==PLAN
    invoke('publish-results',dict(payload,etag=s.etag),bad=True)
    edited=PLAN+'- [ ] **manual-03** Дополнительный пункт\n'
    invoke('publish-plan',dict(text=edited,etag=s.etag),bad=True)
    for wrong in (edited.replace('Релиз: 87','Релиз: 88'),edited.replace('Сохранить','Сменить'),edited.replace('a'*64,'b'*64)):
        invoke('publish-plan',dict(text=wrong,etag=s.etag,reviewed=True),bad=True)
    invoke('publish-plan',dict(text=edited,etag=s.etag,reviewed=True))
    assert invoke('plan',flags=('--full',))['text']==edited and not s.stale
    invoke('publish',dict(first,etag=s.match),flags=('--new-retest',))
    assert s.version==2 and s.rev==1 and 'Версия: 2' in s.report
    clean()
    for error in (401,403,404,409,413,415,422,503):
        s.error=error
        facts['title']='Учебный тест после проверки'
        reason=invoke('publish',dict(first,etag=s.match),bad=True)
        paths=list(root.rglob('*'))
        assert len(paths)==2 and paths[0].is_dir() and paths[1].suffix=='.md'
        assert str(paths[1]) in reason and 'Учебный тест после проверки' in paths[1].read_text('utf8')
        assert s.key not in paths[1].read_text('utf8')
    s.error=0
    with tempfile.TemporaryDirectory() as tmp,patch.object(qa,'ROOT',Path(tmp)):
        for status in (403,404,409,422,503):
            count=s.posts
            s.error=status
            reason=invoke('update-bug',dict(entries=[dict(item,time='2026-12-16T15:50:00Z')],etag=s.match),bad=True)
            assert s.posts==count+1 and len(list(Path(tmp).rglob('*.md')))==1
        s.error=0
    with tempfile.TemporaryDirectory() as tmp,patch.object(qa,'ROOT',Path(tmp)):
        inbox(Path(tmp),s,first)
    assert not any('/api/login' in p or '/api/me' in p or '/api/board' in p for _,p in s.calls)


with tempfile.TemporaryDirectory() as tmp, HTTPServer(('127.0.0.1',0),API) as server:
    server.receipts={}
    server.pending=None
    server.history={}
    server.swap={}
    server.stale_header=False
    server.key=secrets.token_urlsafe(35)
    server.report=server.results=server.other=None
    server.tag=TAG
    server.plan=PLAN
    server.version=1
    server.fmt='md'
    server.ident=server.rev=server.error=server.posts=server.run=0
    server.etag='"initial"'
    server.stale=server.race=server.drop=server.redirect=False
    server.calls=[]
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    def connection(host,port,*,timeout,context):
        assert host=='unit.invalid' and port is None and context.check_hostname
        return http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=10)
    try:
        root=Path(tmp).resolve()
        with patch.object(qa,'ROOT',root),patch.object(hub,'configured_url',return_value=URL), \
             patch.object(http.client,'HTTPSConnection',side_effect=connection):
            pairing(server)
            with patch.object(hub,'read_credential',return_value=server.key):
                test(root,server)
    finally:
        server.shutdown()
        thread.join()
print('OK: pairing, inbox, brief, observations, regression JSON, consent, ETags, no retry, recovery')
