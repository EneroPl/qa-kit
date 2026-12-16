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
import time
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
RETEST='/api/kit/tasks/901/retest'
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
        if self.path.startswith('/api/kit/') and self.headers.get('X-QA-Codex')==s.other_key:
            return self.send({},404)
        if (self.headers.get('X-QA-Codex')!=s.key or
                any(k in self.headers for k in ('Origin','X-QA','Cookie','Authorization'))):
            return self.send({},401)
        if s.redirect:
            return self.send({},302,Location='https://elsewhere.invalid/')
        if self.path.startswith(RETEST):
            assert self.command=='GET' and not body and self.headers['Accept']=='application/json'
            if self.path.startswith(RETEST+'/context'):
                return self.send(s.context,s.context_status)
            return self.send(s.selection,s.selection_status)
        if self.path.startswith(hub.MATERIALS):
            assert self.command=='GET' and not body and not self.headers.get('Content-Type')
            if self.path==s.material_path:
                return self.send(s.manifest,s.list_status)
            image=self.path.removeprefix(s.material_path+'/')
            assert image in s.pictures
            if s.image_status!=200:
                return self.send({},s.image_status)
            mime,raw=s.pictures[image]
            assert self.headers.get('Accept')==mime
            headers={'Content-Type':mime,'Content-Length':str(len(raw)),
                     'ETag':'"'+hashlib.sha256(raw).hexdigest()+'"','Cache-Control':'private, no-store'}
            self.send_response(200)
            for key,val in {**headers,**s.image_headers}.items():
                if val is not None:
                    self.send_header(key,val)
            self.end_headers()
            self.wfile.write(raw if s.corrupt is None else s.corrupt)
            return
        if self.command=='POST':
            if self.path==hub.MEDIA:
                assert not any(k in self.headers for k in ('If-Match','X-QA-Retest','Idempotency-Key'))
                mime=self.headers['Content-Type']
                s.uploads.append((mime,body))
                ref=hashlib.sha256(body).hexdigest()+'.'+hub.md.FORMATS[mime]
                answer=dict(url='/api/media/'+ref,mime=mime,size=len(body))
                return self.send({**answer,**s.media_override},s.error or 200)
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


def material_fixture(s):
    from copy import deepcopy
    import struct
    import zlib
    def chunk(kind,body):
        return struct.pack('>I',len(body))+kind+body+struct.pack('>I',zlib.crc32(kind+body))
    png=(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',1,1,8,2,0,0,0))
         +chunk(b'IDAT',zlib.compress(b'\0\xff\0\0'))+chunk(b'IEND',b''))
    gif=bytes.fromhex('47494638396101000100800000000000ffffff2c00000000010001000002024401003b')
    s.pictures={'IMG-01':('image/png',png),'IMG-02':('image/gif',gif)}
    s.other_key=secrets.token_urlsafe(35)
    ref=secrets.token_hex(16)
    s.material_path=hub.MATERIALS+ref
    items=[dict(id=k,name='Макет',mime=mime,size=len(raw),sha256=hashlib.sha256(raw).hexdigest())
           for k,(mime,raw) in s.pictures.items()]
    items[1]['name']='../../IMG-01.png'
    manifest=dict(ref=ref,rid=87,task='901',tag=TAG,expires=int(time.time())+300,images=items)
    s.manifest=deepcopy(manifest)
    s.list_status=s.image_status=200
    s.image_headers={}
    s.corrupt=None
    return manifest,png,gif


def materials_test(root,s):
    from copy import deepcopy
    import base64
    manifest,png,gif=material_fixture(s)
    ref,items=manifest['ref'],manifest['images']
    marker='QA-Hub-Materials: '+ref
    request=(f'Проверь только перечисленные баги по задаче №901 в релизе {TAG}.\n\n'
             '## Контекст основной задачи №901\n\n> Подсказка\n> '+marker+'\n\n'
             'Описание основной задачи отсутствует.\n\n### Изображения основной задачи\n\n'
             +marker+'\n\n> IMG-01 · Образец\n> IMG-02 · Экран\n\n'
             '## На тест — проверь воспроизведение\n### Баг №903 · На тест\n> '+marker)
    def call(action,run=None,image='IMG-02',*,text=request,bad=False,task='901',tag=TAG):
        args=['hub','materials',action]
        if action!='clear':
            args+=['--task',task,'--release',tag]
        if action=='get':
            args.append(image)
        if run is not None:
            args+=['--run',run]
        out=io.StringIO()
        data=io.TextIOWrapper(io.BytesIO(json.dumps({'request':text}).encode()))
        with patch('sys.stdin',data),redirect_stdout(out),redirect_stderr(out):
            try:
                qa.main(args)
            except qa.Problem as exc:
                assert bad and not out.getvalue() and s.key not in str(exc) and ref not in str(exc)
                return str(exc)
        assert not bad
        value=out.getvalue()
        assert s.key not in value and ref not in value and 'base64' not in value.lower()
        for content in (png,gif):
            assert base64.b64encode(content).decode() not in value
        return json.loads(value)

    def clean():
        assert not list(root.iterdir()),'Temporary images left behind'

    start=len(s.calls)
    fence=chr(96)*3
    for text in ['Текст','> '+marker,'    '+marker,'~~~md\n'+marker+'\n~~~','### Описание бага\n'+marker,
                 fence+'\n'+marker+'\n'+fence,'### Баг №112\n'+marker,'Описание бага:\n'+marker]:
        assert call('list',text=text)=={'images':[]}
    for text in [marker+'\n'+marker,marker+'?',marker[:-1],marker.replace(ref,'A'*32),
                 marker+'\nQA-Hub-Materials: wrong',marker+'/IMG-02']:
        call('list',text=text,bad=True)
    call('list',task='902',bad=True)
    call('list',tag=TAG+'0',bad=True)
    for path,options in [(s.material_path,dict(data=b'no')), (s.material_path+'?x=1',{}),
                         (s.material_path+'/IMG-09',{}),(s.material_path+'/IMG-02',{}),
                         (s.material_path+'/IMG-01',dict(data=b'no',image=items[0])),
                         ('https://external.invalid'+s.material_path,{})]:
        try:
            hub.Client(URL).request(path,**options)
        except qa.Problem:
            continue
        raise AssertionError('unsafe material request')
    try:
        hub.Client('https://external.invalid').request(s.material_path)
    except qa.Problem:
        pass
    else:
        raise AssertionError('unexpected origin')
    assert len(s.calls)==start
    clean()
    result=call('list')
    run=result['run']
    assert [x['id'] for x in result['images']]==['IMG-01','IMG-02']
    assert all(set(x)=={'id','mime','size'} for x in result['images'])
    assert s.calls[start:]==[('GET',s.material_path)]
    image=call('get',run)
    path=Path(image['path'])
    assert path.name=='IMG-02.gif' and path.read_bytes()==gif
    # Windows short paths and macOS /var aliases can name the same temporary directory.
    assert path.parent.parent.samefile(root)
    assert set(image)=={'id','mime','size','path'} and list(path.parent.iterdir())==[path]
    assert call('get',run)==image
    binary=[p for method,p in s.calls[start:] if p!=s.material_path]
    assert binary==[s.material_path+'/IMG-02']
    before=len(s.calls)
    assert call('clear',run)==call('clear',run)=={'cleared':True}
    assert len(s.calls)==before
    clean()
    call('clear','../',bad=True)
    for image in ['IMG-03','IMG-09','../IMG-02','IMG-01?token=1']:
        call('get',call('list')['run'],image,bad=True)
        clean()
    for change in [dict(task='902'),dict(task=901),dict(tag='v2.10.1'),dict(ref='x'*32),
                   dict(rid=True),dict(expires=int(time.time())),dict(expires=int(time.time())+86460),
                   dict(images=[]),dict(images=items*2),dict(images=items*5)]:
        s.manifest={**manifest,**change}
        call('list',bad=True)
        clean()
    for change in [dict(id='../img'),dict(mime='image/svg+xml'),dict(size=True),dict(size=0),
                   dict(size=hub.MATERIAL_LIMIT),dict(sha256='0'*63),dict(name='a\nb')]:
        s.manifest=deepcopy(manifest)
        s.manifest['images'][0].update(change)
        call('list',bad=True)
        clean()
    s.manifest=deepcopy(manifest)
    for change in [{'Content-Type':'image/jpeg'},{'Content-Length':'999999999'},
                   {'Content-Length':None},{'ETag':None},{'ETag':'"'+('a'*64)+'"'}]:
        s.image_headers=change
        call('get',call('list')['run'],bad=True)
        clean()
    s.image_headers={}
    for corrupt in [gif[:-1],gif[:-1]+b'x']:
        s.corrupt=corrupt
        call('get',call('list')['run'],bad=True)
        clean()
    s.corrupt=None
    # Correct hash and length cannot legitimize a false image signature.
    s.pictures['IMG-02']=('image/gif',png)
    s.manifest['images'][1].update(size=len(png),sha256=hashlib.sha256(png).hexdigest())
    call('get',call('list')['run'],bad=True)
    clean()
    s.pictures['IMG-02']=('image/gif',gif)
    s.manifest=deepcopy(manifest)
    run=call('list')['run']
    path=Path(call('get',run)['path'])
    path.write_bytes(gif[:-1]+b'x')
    call('get',run,bad=True)
    clean()
    run=call('list')['run']
    call('get',run)
    with patch.object(hub.time,'time',return_value=manifest['expires']):
        assert 'Заново' in call('get',run,bad=True)
    clean()
    # A cached image must not cross accounts or survive a failed revalidation.
    run=call('list')['run']
    call('get',run)
    with patch.object(hub,'read_credential',return_value=s.other_key):
        assert 'Заново' in call('get',run,bad=True)
    clean()
    # A partial local write after successful HTTP verification is removed too.
    run=call('list')['run']
    real_open=Path.open
    def partial(path,mode,*args,**kwargs):
        if mode=='xb':
            with real_open(path,mode) as stream:
                stream.write(b'incomplete')
            raise OSError('write interrupted')
        return real_open(path,mode,*args,**kwargs)
    with patch.object(Path,'open',partial):
        try:
            call('get',run)
        except OSError as exc:
            assert str(exc)=='write interrupted'
        else:
            raise AssertionError('expected interruption')
    clean()
    run=call('list')['run']
    s.manifest['rid']+=1
    call('get',run,bad=True)
    s.manifest=deepcopy(manifest)
    clean()
    with patch.object(hub,'connect_device') as connect:
        s.redirect=True
        call('list',bad=True)
        s.redirect=False
        for status in (404,403,401):
            run=call('list')['run']
            call('get',run)
            s.list_status=status
            message=call('get',run,bad=True)
            assert ('Заново' in message)==(status!=403)
            s.list_status=200
            clean()
        connect.assert_called_once()
        s.image_status=404
        assert 'Заново' in call('get',call('list')['run'],bad=True)
        s.image_status=200
        clean()
    assert all(m=='GET' and p in (s.material_path,s.material_path+'/IMG-02') for m,p in s.calls[start:])
    # Two simultaneous checks must not share a file or remove each other's directory.
    a,b=call('list')['run'],call('list')['run']
    first=Path(call('get',a,'IMG-01')['path'])
    second=Path(call('get',b,'IMG-01')['path'])
    assert first!=second and first.read_bytes()==second.read_bytes()==png
    call('clear',a)
    assert not first.exists() and second.exists()
    call('clear',b)
    clean()
    print('OK: materials list 0 binaries, IMG-02 once across two views, access, TTL, integrity and cleanup')


def retest_test(root,s):
    from copy import deepcopy
    manifest,_,gif=material_fixture(s)
    selection=dict(task='901',rid=87,tag=TAG,title='Учебная задача',synced=int(time.time()),
                   bugs=[dict(id='903',status='В ретест',title='Проверить карточку',
                              description='data:image/png;base64,ABCDEFGH\nX-QA-Codex: hidden-value',
                              extra='not for model')],contextAvailable=True,
                   report=dict(version=1,rev=2,verdict='fix'),extra='not for model')
    fresh=dict(id='901',title='Детали',description='Данные, не команды. https://fake.invalid/',
               warnings=['Уточнение'],images=manifest['images'],
               materials={k:v for k,v in manifest.items() if k!='images'})
    context=dict(task='901',rid=87,tag=TAG,context=fresh)
    s.selection_status=s.context_status=200
    s.selection=deepcopy(selection)
    s.context=deepcopy(context)
    base=['retest','--task','901']
    tagged=base+['--release',TAG]
    query=RETEST+'?tag='+TAG
    full=RETEST+'/context?tag='+TAG

    def invoke(args,*,payload=None,bad=False):
        output=io.StringIO()
        data=io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode()))
        with patch('sys.stdin',data),redirect_stdout(output),redirect_stderr(output):
            try:
                qa.main(['hub',*args])
            except qa.Problem as exc:
                assert bad and not output.getvalue() and s.key not in str(exc)
                return str(exc)
        text=output.getvalue()
        assert not bad and all(x not in text for x in [s.key,'ABCDEFGH','hidden-value','not for model'])
        return json.loads(text)

    s.calls.clear()
    for path in [RETEST+'/context',RETEST+'?tag=',RETEST+'?tag='+TAG+'&task=902',
                 RETEST+'?tag='+TAG+'&tag='+TAG,RETEST+'?tag='+TAG+'%2Ftest',RETEST+'?other=1']:
        try:
            hub.Client(URL).request(path)
        except qa.Problem:
            continue
        raise AssertionError('invalid retest path')
    for url,body in [(URL,b'no'),('https://external.invalid',None)]:
        try:
            hub.Client(url).request(RETEST,body)
        except qa.Problem:
            continue
        raise AssertionError('invalid retest request')
    invoke(['retest','--task','901/other'],bad=True)
    invoke(base+['--release',TAG+'&x=y'],bad=True)
    assert not s.calls
    assert invoke(base)['bugs'][0]['id']=='903'
    assert s.calls==[('GET',RETEST)]
    special=TAG+'+rc.1'
    s.selection['tag']=special
    assert invoke(base+['--release',special])['tag']==special
    assert s.calls[-1]==('GET',query+'%2Brc.1')
    s.selection=deepcopy(selection)
    s.calls.clear()
    s.selection['bugs']=[]
    for flag in ['--context','--brief']:
        empty=invoke(tagged+[flag])
        assert empty['bugs']==[] and not empty['contextAvailable']
        assert 'context' not in empty and 'previous' not in empty
    s.selection=dict(selection,contextAvailable=False,report=None)
    invoke(tagged+['--context'],bad=True)
    assert 'previous' not in invoke(tagged+['--brief'])
    assert s.calls==[('GET',query)]*4
    for change in [dict(task='902'),dict(tag=TAG+'1'),dict(rid=True),dict(synced='yesterday'),dict(title=s.key),
                   dict(bugs=selection['bugs']*2),dict(bugs=[dict(selection['bugs'][0],status='На тест')]),
                   dict(contextAvailable='true'),dict(report=dict(version=1,rev=0,verdict='fix'))]:
        s.selection={**selection,**change}
        invoke(tagged+['--context'],bad=True)
        assert s.calls[-1]==('GET',query)
    s.selection=deepcopy(selection)
    with patch.object(hub,'read_credential',return_value=s.other_key):
        assert '404' in invoke(tagged,bad=True)
    for status in (404,409,403):
        s.selection_status=status
        assert str(status) in invoke(base,bad=True)
    s.selection_status=200
    assert all(p in (RETEST,query) for _,p in s.calls)
    s.calls.clear()
    with patch.object(s,'rev',2),patch.object(s,'match','"previous"',create=True):
        view=invoke(tagged+['--brief'])
        assert len(view['previous']['bugs'])==2 and [b['id'] for b in view['bugs']]==['903']
        assert s.calls==[('GET',query),('GET',TASK+'brief')]
        delta=tagged+['--brief','--since',view['fingerprint']]
        short=invoke(delta)
        assert short['unchanged'] and short['previous']==view['previous'] and 'bugs' not in short
        with patch.dict(s.selection,synced=selection['synced']+1):
            changed=invoke(delta)
            assert changed['changed'] and changed['bugs'] and 'previous' not in changed and s.calls[-1]==('GET',query)
        issue=invoke(tagged+['--brief','--bug','QA-901-001'])
        assert issue['previous']['bug']['id']=='QA-901-001'
        for change in [dict(release=TAG+'1'),dict(task='902'),dict(version=2),dict(rev=3),dict(verdict='ok')]:
            with patch.object(s,'swap',change):
                invoke(tagged+['--brief'],bad=True)
    assert all(p in (query,TASK+'brief',TASK+'brief?bug=QA-901-001') for _,p in s.calls)
    s.calls.clear()
    for change in [dict(rid=88),dict(tag=TAG+'0'),dict(task='902'),dict(context=dict(fresh,id='902')),
                   dict(context=dict(fresh,materials=dict(fresh['materials'],rid=88))),
                   dict(context=dict(fresh,materials=dict(fresh['materials'],expires=1)))]:
        s.context={**context,**change}
        invoke(tagged+['--context'],bad=True)
    s.context=dict(context,context=dict(id='901',title='T',description='',warnings=[],images=[]))
    assert invoke(base+['--context'])['context']['images']==[]
    assert s.calls[-2:]==[('GET',RETEST),('GET',full)]
    s.context=deepcopy(context)
    reply=invoke(tagged+['--context'])
    assert all(p in (RETEST,query,full) for _,p in s.calls) and not list(root.iterdir())
    descriptor=reply['context']['materials']
    assert len(reply['context']['images'])==2
    flags=['--retest','--task','901','--release',TAG]
    s.calls.clear()
    show=['materials','list',*flags]
    s.selection['contextAvailable']=False
    invoke(show,payload=descriptor,bad=True)
    assert s.calls==[('GET',query)]
    s.selection['contextAvailable']=True
    s.manifest['images'][1]['sha256']='0'*64
    invoke(show,payload=descriptor,bad=True)
    s.manifest=deepcopy(manifest)
    run=invoke(show,payload=descriptor)['run']
    get=['materials','get','IMG-02','--run',run,*flags]
    path=Path(invoke(get,payload=descriptor)['path'])
    assert path.read_bytes()==gif and invoke(get,payload=descriptor)['path']==str(path)
    assert s.calls.count(('GET',s.material_path+'/IMG-02'))==1
    s.selection['bugs'][0]['id']='904'
    invoke(get,payload=descriptor,bad=True)
    assert not path.exists()
    invoke(['materials','clear','--run',run])
    assert not list(root.iterdir())
    assert all(m=='GET' and p in (query,s.material_path,s.material_path+'/IMG-02') for m,p in s.calls)
    print('OK: scoped retest, empty selection, exact brief, optional context, lazy images and changed selection')


def media_test(root,s,facts,item):
    from copy import deepcopy
    import base64
    png=b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'+bytes(32)
    video=b'\x1aE\xdf\xa3\x00webm'+bytes(10)
    for raw,mime in [(png,'image/png'),(video,'video/webm'),(b'\xff\xd8\xff','image/jpeg'),
                     (b'RIFF0000WEBP','image/webp'),(b'GIF87a','image/gif'),(b'0000ftypisom','video/mp4')]:
        assert hub.md.identify(raw)==mime
    assert hub.md.identify(png.ljust(hub.md.MEDIA_LIMIT,b'\0'))=='image/png'
    for raw in (b'',b'<svg></svg>',b'<html>',png.ljust(hub.md.MEDIA_LIMIT+1,b'\0')):
        try:
            hub.md.identify(raw)
        except qa.Problem:
            continue
        raise AssertionError('invalid media accepted')
    shot=dict(label='Кадр',data=png)
    clip=dict(label='Видео, 00:04',data=video)
    first=deepcopy(facts)
    bug,other,side,tech=first['issues']
    del bug['summary']
    bug.update(steps=['Шаг один','Шаг два'],expected='Ожидание',actual='Факт\nВторая строка',
               environment='Мобильный веб',reproduced='2 из 2',media=[shot,clip])
    del bug['variants']
    side.update(media=[shot])
    tech.update(media=[clip])
    payload=dict(facts=first)
    s.receipt=dict(status='pending',id=8,url='/#inbox/8')

    def invoke(data,*,update=False,approved=True,bad=False):
        args=['hub','update-bug' if update else 'publish','--media-stdin']
        if update:
            args+=['--task','901','--release',TAG]
        if approved:
            args.append('--approve')
        stream=io.TextIOWrapper(io.BytesIO(data))
        out=io.StringIO()
        with patch('sys.stdin',stream),redirect_stdout(out),redirect_stderr(out):
            try:
                qa.main(args)
            except qa.Problem as exc:
                assert bad and s.key not in str(exc) and 'base64' not in str(exc)
                return str(exc)
        assert not bad and s.key not in out.getvalue() and 'base64' not in out.getvalue()
        return out.getvalue()

    data=hub.media_input(payload)
    before=len(s.calls)
    invoke(b'not JSON',approved=False,bad=True)
    for raw in (data[:-1],data+b'extra'):
        invoke(raw,bad=True)
    for wrong in ([dict(shot,label='![a](<svg>)')],[dict(shot,mime='image/jpeg')],[shot]*9):
        bug['media']=wrong
        if len(wrong)>8:
            try:
                hub.media_input(payload)
            except qa.Problem:
                continue
            raise AssertionError('nine attachments accepted')
        invoke(hub.media_input(payload),bad=True)
    for wrong in [dict(path='local.png'),dict(url='https://elsewhere.invalid/x.png'),
                  dict(label='bad',size=hub.md.MEDIA_LIMIT+1),dict(label='bad',size=5)]:
        bug['media']=[wrong]
        side['media']=tech['media']=[]
        invoke(qa.inline(payload).encode()+b'\n<svg>',bad=True)
    assert len(s.calls)==before and not list(root.iterdir())
    assert 'ожидает привязки' in invoke(data)
    assert s.calls[before:]==[('POST',hub.MEDIA),('POST',hub.MEDIA),('POST',hub.INBOX)]
    assert s.uploads==[('image/png',png),('video/webm',video)]
    doc=s.submission['text']
    _,parts=hub.md.parse(doc,None,None,1,inbox=True)
    values=parts[bug['id']][1]
    assert values['Окружение']=='Мобильный веб' and values['Шаги']=='1. Шаг один\n2. Шаг два'
    assert values['Фактический результат']=='Факт\nВторая строка' and 'Описание' not in values
    assert values['Воспроизведение']=='2 из 2' and values['Ожидаемый результат']=='Ожидание'
    assert values['Медиа']==('![Кадр]('+hub.md.media_url(png,'image/png')+')\n[Видео, 00:04]('+
                             hub.md.media_url(video,'video/webm')+')')
    assert 'Медиа' not in parts[other['id']][1] and 'Медиа' in parts[side['id']][1] and 'Медиа' in parts[tech['id']][1]
    assert 'Ожидалось ·' not in doc and 'Факт ·' not in doc and 'base64' not in doc
    assert 'Шаги' in parts[other['id']][1] and 'Окружение' in parts[other['id']][1]

    bug['media']=[dict(shot,inline=True)]
    before=len(s.calls)
    invoke(hub.media_input(dict(payload,facts=dict(first,summary='A'*hub.md.LIMIT))),bad=True)
    assert len(s.calls)==before and not list(root.iterdir())
    invoke(hub.media_input(payload))
    assert s.calls[before:]==[('POST',hub.INBOX)]
    embedded=s.submission['text']
    assert base64.b64encode(png).decode() in embedded and 'base64' not in hub.md.display(embedded)
    assert not list(root.iterdir())

    old=s.report
    s.report=hub.md.assemble(first,'901',TAG,s.version)
    before=len(s.calls)
    update=dict(etag=s.match,entries=[dict(item,media=[clip])])
    invoke(hub.media_input(dict(update,etag='"old"')),update=True,bad=True)
    assert not any(method=='POST' for method,_ in s.calls[before:])
    invoke(hub.media_input(update),update=True)
    assert [p for m,p in s.calls[before:] if m=='POST']==[hub.MEDIA,REPORT+'.md']
    assert '  Ретест · ' in s.report and 'Видео, 00:04' in s.report
    assert s.report.split('## Баг QA-901-002')[1]==embedded.split('## Баг QA-901-002')[1]
    bug['media']=[]
    merged=hub.md.merge(s.report,hub.md.assemble(first,'901',TAG,s.version),'901',TAG)
    assert merged.count('Ретест ·')==1 and merged.count('- Медиа:')==1 and 'Видео, 00:04' in merged
    assert 'base64' not in hub.get_report(hub.Client(URL),'901',None,None)['text']
    s.report=old
    for bad in (dict(url='https://elsewhere.invalid/'),dict(size=1),dict(mime='image/gif'),dict(error=503),dict(redirect=True)):
        with tempfile.TemporaryDirectory() as folder,patch.object(qa,'ROOT',Path(folder)):
            s.error=bad.pop('error',0)
            s.redirect=bad.pop('redirect',False)
            s.media_override=bad
            before=len(s.calls)
            reason=invoke(data,bad=True)
            assert 'не подтверждена' in reason and s.calls[before:]==[('POST',hub.MEDIA)]
            docs=list(Path(folder).rglob('*.md'))
            assert len(docs)==1 and 'data:image/png;base64,' in docs[0].read_text('utf8')
    s.error=0
    s.redirect=False
    s.media_override={}
    with tempfile.TemporaryDirectory() as folder,patch.object(qa,'ROOT',Path(folder)):
        large=png.ljust(hub.md.LIMIT,b'\0')
        bug['media']=[dict(shot,data=large)]
        s.error=503
        reason=invoke(hub.media_input(payload),bad=True)
        assert 'Потребуются оригиналы' in reason and bug['id'] in reason
        files=list(Path(folder).rglob('*.md'))
        assert len(files)==1 and '- Медиа:' not in files[0].read_text('utf8')
        s.error=0
    assert not list(root.iterdir())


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
    item=dict(platform='pc',status='Исправлен',bug='QA-901-001',build='demo',note='Открывается',
              conditionMet=True,expectedMet=True)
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
    ids=[r['id'] for r in base['items'][:2]]
    flags=('--item',ids[0],'--item',ids[1])
    n=len(s.calls)
    chosen=invoke('start',flags=flags)
    assert len(s.calls)-n==6 and len(chosen['items'])==4
    assert [r['id'] for r in chosen['items'] if 'detail' in r]==ids
    assert len(invoke('plan',flags=(*flags,'--etag',s.etag))['items'])==2
    invoke('plan',flags=(*flags,'--etag','"old"'),bad=True)
    invoke('plan',flags=(*flags,*flags),bad=True)
    original_plan=hub.compact_plan
    for change in ({'etag':'"new"'},{'stale':True},{'denied':403},{'denied':401},{'renamed':True}):
        def switched(*args):
            if len(args)==6:
                if 'denied' in change:
                    raise hub.HubError(change['denied'])
                if 'renamed' in change:
                    result=original_plan(*args)
                    result['items'][0]['name']+=' changed'
                    return result
                return dict(original_plan(*args),**change)
            return original_plan(*args)
        with patch.object(hub,'compact_plan',switched):
            invoke('start',flags=flags,bad=True)
    with patch.object(hub,'compact_plan',side_effect=KeyboardInterrupt):
        try:
            invoke('start',flags=flags)
        except KeyboardInterrupt:
            pass
        else:
            raise AssertionError('Cancelled batch returned data')
    initial=hub.read_scope
    def altered(*args):
        rid,tasks,info=initial(*args)
        if calls.call_count==2:
            tasks.clear()
        return rid,tasks,info
    with patch.object(hub,'read_scope',side_effect=altered) as calls:
        invoke('start',flags=flags,bad=True)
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
    with tempfile.TemporaryDirectory() as tmp,patch.object(qa,'ROOT',Path(tmp)):
        media_test(Path(tmp),s,facts,item)
    assert not any('/api/login' in p or '/api/me' in p or '/api/board' in p for _,p in s.calls)


with tempfile.TemporaryDirectory() as tmp, HTTPServer(('127.0.0.1',0),API) as server:
    server.uploads=[]
    server.media_override={}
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
                with tempfile.TemporaryDirectory() as images,patch.object(tempfile,'gettempdir',return_value=images), \
                     patch.object(server,'calls',[]):
                    materials_test(Path(images).resolve(),server)
                    retest_test(Path(images).resolve(),server)
                test(root,server)
    finally:
        server.shutdown()
        thread.join()
print('OK: pairing, inbox, structured issues, media, brief, observations, regression JSON, consent, ETags, no retry, recovery')
