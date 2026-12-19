"""QA Bot client. The module filename is part of the existing installer allowlist."""
import argparse
import ctypes
from ctypes import wintypes
import getpass
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import stat
import subprocess
import sys
import tempfile
import urllib.parse

import history
import mdreport as md
import qa
from qa import need

DEFAULT='https://48.102.180.57'
PAIR=('Отправьте /start в личке @qa_yg_hub_bot и пришлите сюда только код подключения QA Kit. '
      'Код останется в истории чата. Новая привязка заменит предыдущую.')
PAIR_READY='QA_KIT_PAIR_READY'
ID=r'[a-f0-9]{32}'
KEY=r'[A-Za-z0-9_-]{12,100}'
MISSING='/api/requests/unreported'
NUMBER=r'[1-9][0-9]{0,9}'
TARGET=r'(?:bug|task)='+NUMBER
QUEUE=re.compile(re.escape(MISSING)+r'\?limit=(?:[1-9]|10)(?:&after='+NUMBER+r')?(?:&'+TARGET+r')?')
SUBMIT=re.compile(re.escape(MISSING)+r'(?:\?'+TARGET+r')?')
MEDIA=r'[a-f0-9]{64}\.(?:png|jpg|gif|webp|mp4|webm)'
ROUTES=re.compile(r'/api/(?:requests/'+KEY+r'|reports/'+ID+r'/(?:items/'+md.KEY+r'|media/'+MEDIA+r'|report\.md|report\.json|templates\.json))')
FORM_LIMIT=64*1024**2
ERRORS={
    400:'Проверьте формат запроса.',401:PAIR,403:'Нет доступа в QA Bot.',
    404:'Документ или квитанция не найдены.',409:'Уточните ID основной задачи и релиз. Для повторной отправки проверьте конфликт ключа.',
    413:'Превышен допустимый размер отчёта или файлов.',415:'Неподдерживаемый формат данных.',
    422:'Проверьте привязки, проверки и вложения.',429:'QA Bot временно ограничил запросы.',
}


class HTTPError(qa.Problem):
    def __init__(self,status):
        self.status=status
        super().__init__(f'HTTP {status}. '+ERRORS.get(status,'QA Bot не принял запрос.'))


class Offline(qa.Problem):
    """No request was sent."""


class Uncertain(qa.Problem):
    """Do not retry a write without a receipt."""


def origin(raw):
    need(isinstance(raw,str) and re.fullmatch(
        r'https?://(?:[a-zA-Z0-9.-]+|\[::1\])(?::[0-9]{1,5})?',raw),'Проверьте QA_KIT_ORIGIN без пути и данных доступа.')
    uri=urllib.parse.urlsplit(raw)
    try:
        port=uri.port
    except ValueError:
        raise qa.Problem('Проверьте порт QA_KIT_ORIGIN.') from None
    try:
        loopback=ipaddress.ip_address(uri.hostname).is_loopback
    except ValueError:
        loopback=uri.hostname=='localhost'
    need(port!=0 and (uri.scheme=='https' or loopback),'Вне loopback для QA Bot обязателен HTTPS.')
    return raw.lower()


def configured_url():
    return origin(os.environ.get('QA_KIT_ORIGIN',DEFAULT))


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


class Blob(ctypes.Structure):
    _fields_=[('size',wintypes.DWORD),('data',ctypes.c_void_p)]


def dpapi(raw,associated,protect):
    """Current Windows user, UI forbidden, origin bound as optional entropy."""
    lib=ctypes.WinDLL('crypt32',use_last_error=True)
    kernel=ctypes.WinDLL('kernel32')
    source=ctypes.create_string_buffer(raw)
    entropy=ctypes.create_string_buffer(associated)
    src=Blob(len(raw),ctypes.addressof(source))
    extra=Blob(len(associated),ctypes.addressof(entropy))
    out=Blob()
    call=lib.CryptProtectData if protect else lib.CryptUnprotectData
    call.argtypes=[ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.POINTER(Blob),ctypes.c_void_p,
                   ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)]
    call.restype=wintypes.BOOL
    need(call(ctypes.byref(src),None,ctypes.byref(extra),None,None,1,ctypes.byref(out)),
         'Хранилище Windows недоступно. Проверьте профиль пользователя.')
    try:
        return ctypes.string_at(out.data,out.size)
    finally:
        kernel.LocalFree(ctypes.c_void_p(out.data))


def credential(address,value=None):
    target='QA Bot:'+origin(address)
    if sys.platform=='win32':
        folder=Path.home()/'AppData/Local/QA-Kit/devices'
        path=folder/(digest(target.encode())+'.dpapi')
        if value is None:
            if not path.exists():
                return None
            return dpapi(path.read_bytes(),target.encode(),False).decode('ascii')
        encrypted=dpapi(value.encode('ascii'),target.encode(),True)
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        stream=tempfile.NamedTemporaryFile(dir=folder,delete=False)
        tmp=Path(stream.name)
        try:
            with stream:
                stream.write(encrypted)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
        return
    try:
        if sys.platform=='darwin':
            from keyring.backends.macOS import Keyring
        elif sys.platform=='linux':
            from keyring.backends.SecretService import Keyring
        else:
            raise ValueError
        store=Keyring()
        if value is None:
            return store.get_password(target,'QA Kit')
        store.set_password(target,'QA Kit',value)
    except Exception:
        raise qa.Problem('Проверьте Keychain или Secret Service и зависимости QA Kit.') from None


def packed(data):
    return json.dumps(data,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':')).encode()


def token_ok(value):
    return isinstance(value,str) and re.fullmatch(r'qa_[A-Za-z0-9_-]{32}',value)


class Client:
    def __init__(self,address=None):
        self.origin=origin(address or configured_url())
        self.uri=urllib.parse.urlsplit(self.origin)

    def request(self,method,path,data=None,*,mime='application/json',key=None,limit=4*md.LIMIT):
        pairing=path=='/api/pair'
        publishing=path=='/api/reports'
        need((method=='GET' and (ROUTES.fullmatch(path) or QUEUE.fullmatch(path))) or
             (method=='POST' and (pairing or publishing or SUBMIT.fullmatch(path) or re.fullmatch('/api/reports/'+ID+'/open',path))),
             'Недопустимая команда QA Bot.')
        headers={'Accept':'application/json'}
        if not pairing:
            token=credential(self.origin)
            if not token_ok(token):
                raise Offline(PAIR)
            headers['Authorization']='Bearer '+token
        if data is not None:
            headers['Content-Type']=mime
        if publishing:
            need(key and re.fullmatch(KEY,key),'Проверьте идентификатор отправки.')
            headers['Idempotency-Key']=key
        binary='/media/' in path or path.endswith('/report.md')
        if binary:
            headers['Accept']='*/*'
        args=(self.uri.hostname,self.uri.port)
        if self.uri.scheme=='https':
            conn=http.client.HTTPSConnection(*args,timeout=90,context=ssl.create_default_context())
        else:
            conn=http.client.HTTPConnection(*args,timeout=90)
        # http.client never follows redirects, reads cookies or consults proxy settings.
        try:
            try:
                conn.connect()
            except (OSError,http.client.HTTPException):
                raise Offline('Не удалось подключиться к QA Bot.') from None
            conn.request(method,path,body=data,headers=headers)
            res=conn.getresponse()
            if res.status!=(201 if publishing else 200):
                if 400<=res.status<500 or 300<=res.status<400:
                    raise HTTPError(res.status)
                raise Uncertain('Нет подтверждения от QA Bot.')
            kind=res.getheader('Content-Type','').split(';')[0].strip().lower()
            raw=res.read(limit+1)
            if len(raw)>limit or (res.getheader('Content-Length') and int(res.getheader('Content-Length'))!=len(raw)):
                raise Uncertain('Неполный ответ QA Bot.')
            if binary:
                return raw,kind
            if kind!='application/json':
                raise Uncertain('Неожиданный ответ QA Bot.')
            return json.loads(raw.decode('utf8'))
        except qa.Problem:
            raise
        except (OSError,ValueError,http.client.HTTPException,RecursionError):
            raise Uncertain('Ответ QA Bot не получен.') from None
        finally:
            conn.close()


def pair(client,code):
    need(isinstance(code,str) and re.fullmatch(r'[a-zA-Z0-9_-]{32}',code),'Проверьте код подключения. '+PAIR)
    result=client.request('POST','/api/pair',packed({'code':code}))
    need(isinstance(result,dict) and token_ok(result.get('token')),'QA Bot не подтвердил привязку.')
    credential(client.origin,result['token'])
    need(credential(client.origin)==result['token'],'Не удалось подтвердить сохранение ключа QA Bot.')
    return {'paired':True}


def prompt(*,from_stdin=False):
    if sys.stdin.isatty():
        import warnings
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error',getpass.GetPassWarning)
                # Start on a fresh line so the Windows console title cannot split the marker.
                message='\n'+PAIR_READY+'\n' if from_stdin else 'Код QA Kit из /start в @qa_yg_hub_bot (ввод скрыт) — '
                return getpass.getpass(message).strip()
        except (EOFError,getpass.GetPassWarning):
            raise qa.Problem(PAIR) from None
    if from_stdin:
        print(PAIR_READY,file=sys.stderr,flush=True)
        raw=sys.stdin.buffer.readline(35)
        need(re.fullmatch(rb'[A-Za-z0-9_-]{32}(?:\r?\n)?',raw),'Ожидается только код подключения из /start.')
        return raw.rstrip(b'\r\n').decode('ascii')
    try:
        import tkinter as tk
        from tkinter import simpledialog
        root=tk.Tk()
        root.withdraw()
        try:
            return (simpledialog.askstring('QA Bot','Код QA Kit из /start в @qa_yg_hub_bot',show='*',parent=root) or '').strip()
        finally:
            root.destroy()
    except Exception:
        raise qa.Problem(PAIR) from None


def open_browser(url):
    """Keep the one-use URL out of helper command lines, files and stdout."""
    if sys.platform=='win32':
        os.startfile(url)
    elif sys.platform=='darwin':
        subprocess.run(['osascript','-e','open location (read (POSIX file "/dev/stdin") as «class utf8»)'],
                       input=url.encode(),capture_output=True,check=True,timeout=12)
    else:
        from jeepney import DBusAddress, new_method_call, MessageType
        from jeepney.io.blocking import open_dbus_connection
        portal=DBusAddress('/org/freedesktop/portal/desktop',bus_name='org.freedesktop.portal.Desktop',
                           interface='org.freedesktop.portal.OpenURI')
        msg=new_method_call(portal,'OpenURI','ssa{sv}',('',url,{}))
        with open_dbus_connection(bus='SESSION') as conn:
            reply=conn.send_and_get_reply(msg,timeout=12)
            need(reply.header.message_type==MessageType.method_return,'Нет ответа от браузера.')


def report_path(identifier):
    need(isinstance(identifier,str) and re.fullmatch(ID,identifier),'Проверьте ID отчёта QA Bot.')
    return '/api/reports/'+identifier


def show(client,identifier):
    result=client.request('POST',report_path(identifier)+'/open')
    link=result.get('url','') if isinstance(result,dict) else ''
    need(isinstance(link,str) and re.fullmatch(re.escape(client.origin)+r'/open#[A-Za-z0-9_-]{32}',link),
         'Неверный адрес открытия отчёта.')
    try:
        open_browser(link)
    except Exception:
        raise qa.Problem('Браузер не подтвердил открытие отчёта.') from None


def media_input(payload,files):
    """Build the CLI input from bytes in memory. Never put binary data in JSON."""
    header=packed({'payload':payload,'files':{k:len(v) for k,v in files.items()}})
    return header+b'\n'+b''.join(files[k] for k in sorted(files))


def read_input(stream,framed):
    if not framed:
        raw=stream.read(2*md.LIMIT+1)
        need(len(raw)<=2*md.LIMIT,'Слишком большой ввод.')
        return json.loads(raw.decode('utf-8-sig')),{}
    raw=stream.readline(2*md.LIMIT+1)
    need(raw.endswith(b'\n'),'Проверьте заголовок вложений.')
    manifest=json.loads(raw.decode('utf-8-sig'))
    lengths=manifest['files']
    need(isinstance(lengths,dict) and len(lengths)<=24 and
         all(md.FILE.fullmatch(k) and type(n) is int and 12<n<=md.MEDIA_LIMIT for k,n in lengths.items())
         and sum(lengths.values())<=FORM_LIMIT,'Проверьте размеры и имена вложений.')
    files={}
    for name in sorted(lengths):
        files[name]=stream.read(lengths[name])
        need(len(files[name])==lengths[name],'Неполное вложение.')
    need(not stream.read(1),'Обнаружены лишние данные.')
    return manifest['payload'],files


def encode(report,files):
    raw=packed(report)
    need(len(raw)<=md.LIMIT,'JSON отчёта превышает 1 МиБ.')
    expected={a['file'] for item in report['issues']+report['questions'] for a in item.get('attachments',[])}
    need(expected==set(files) and len(files)<=24,'Файлы должны совпадать с attachments. Допустимо до 24.')
    fingerprint=hashlib.sha256(raw)
    if not files:
        return raw,'application/json',fingerprint.hexdigest()
    boundary='QA-'+secrets.token_hex(24)
    marker=('--'+boundary+'\r\n').encode()
    parts=[marker,b'Content-Disposition: form-data; name="report"\r\n\r\n',raw,b'\r\n']
    size=sum(map(len,parts))
    for name,blob in sorted(files.items()):
        need(md.FILE.fullmatch(name),'Укажите имя файла без пути.')
        mime=md.identify(blob)
        need(name.lower().endswith(('.jpg','.jpeg') if mime=='image/jpeg' else ('.'+md.FORMATS[mime],)),
             'Расширение файла не соответствует его формату.')
        fingerprint.update(packed([name,digest(blob)]))
        header=(f'Content-Disposition: form-data; name="file"; filename="{name}"\r\n'
                f'Content-Type: {mime}\r\n\r\n').encode()
        size+=len(marker)+len(header)+len(blob)+2
        need(size+len(marker)+2<=FORM_LIMIT,'Форма превышает 64 МиБ.')
        parts.extend((marker,header,blob,b'\r\n'))
    parts.append(('--'+boundary+'--\r\n').encode())
    return b''.join(parts),'multipart/form-data; boundary='+boundary,fingerprint.hexdigest()


def saved(response):
    if not isinstance(response,dict) or not isinstance(response.get('id'),str) or not re.fullmatch(ID,response['id']):
        raise Uncertain('QA Bot не подтвердил сохранение.')
    return response['id']


def receipt(client,key):
    need(isinstance(key,str) and re.fullmatch(KEY,key),'Проверьте идентификатор отправки.')
    return saved(client.request('GET','/api/requests/'+key))


def confirmation(client,identifier):
    # Only the authenticated page belongs in a receipt. The browser ticket stays in show().
    return dict(saved=True,id=identifier,reportUrl=client.origin+'/r/'+identifier+'/')


def backup(report,reason):
    text=md.fallback(report,reason)
    data=text.encode()
    path=Path('QA-recovery-'+digest(data)[:20]+'.md')
    if not path.exists():
        with path.open('xb') as f:
            f.write(data)
    need(not path.is_symlink() and path.read_bytes()==data,'Резервный файл занят. Сохраните исходные факты.')
    return dict(saved=False,reason=reason,backup=str(path.resolve()))


def send(client,payload,files,platforms,*,approved=True):
    need(approved,'Отправка отчёта отключена.')
    report=md.report(payload,platforms)
    try:
        data,mime,key=encode(report,files)
    except qa.Problem as error:
        return backup(report,str(error))
    if 'requestKey' in payload:
        key=payload['requestKey']
        need(isinstance(key,str) and re.fullmatch(KEY,key),'Проверьте ключ отправки.')
    try:
        identifier=saved(client.request('POST','/api/reports',data,mime=mime,key=key))
    except Uncertain:
        try:
            identifier=receipt(client,key)
        except (qa.Problem,OSError) as error:
            # A 404 can also mean that a write is still pending.
            return dict(saved=None,requestKey=key,reason='Проверьте квитанцию позже. Не повторяйте POST. '+
                        (str(error) if isinstance(error,qa.Problem) else 'Нет связи с QA Bot.'))
    except (qa.Problem,OSError) as error:
        return backup(report,str(error) if isinstance(error,qa.Problem) else 'Нет доступа к хранилищу QA Bot.')
    result=confirmation(client,identifier)
    try:
        show(client,identifier)
        result['opened']=True
    except (qa.Problem,OSError) as error:
        result.update(opened=False,reason=str(error) if isinstance(error,qa.Problem) else 'Браузер недоступен.')
    return result


def item(client,identifier,bug):
    need(isinstance(bug,str) and re.fullmatch(md.KEY,bug),'Проверьте ID бага.')
    row=client.request('GET',report_path(identifier)+'/items/'+bug)
    need(isinstance(row,dict) and row.get('id')==bug and row.get('kind')=='bug',
         'Для ретеста нужен выбранный баг. Вопросы исключены.')
    return row


def download(client,identifier,bug,name):
    need(re.fullmatch(MEDIA,name),'Укажите исходное имя вложения QA Bot.')
    row=item(client,identifier,bug)
    attachments=[a for a in row.get('attachments',[]) if a['name']==name]
    need(attachments,'Нет такого вложения у выбранного бага.')
    raw,mime=client.request('GET',report_path(identifier)+'/media/'+name,limit=md.MEDIA_LIMIT)
    need(md.identify(raw)==mime==attachments[0]['mime'] and name==digest(raw)+'.'+md.FORMATS[mime],
         'Вложение не прошло проверку типа или SHA-256.')
    return raw


def material_path(handle):
    need(re.fullmatch(r'[a-f0-9]{40}\.(?:png|jpg|gif|webp|mp4|webm)',handle),'Проверьте идентификатор просмотра.')
    return Path(tempfile.gettempdir())/('qa-bot-view-'+handle)


def material(client,identifier,bug,name):
    raw=download(client,identifier,bug,name)
    handle=secrets.token_hex(20)+Path(name).suffix
    target=material_path(handle)
    fd=os.open(target,os.O_CREAT|os.O_EXCL|os.O_WRONLY|getattr(os,'O_BINARY',0),0o600)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(raw)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return {'path':str(target),'handle':handle}


def clear(handle):
    target=material_path(handle)
    if target.exists():
        info=target.lstat()
        need(stat.S_ISREG(info.st_mode) and (os.name=='nt' or info.st_uid==os.getuid()),
             'Недоступен временный файл.')
        target.unlink()
    return {'cleared':True}


def document(client,identifier,name):
    need(name in ('report.json','report.md','templates.json'),'Неизвестный вид документа.')
    value=client.request('GET',report_path(identifier)+'/'+name)
    if name=='report.md':
        return value[0].decode('utf8')
    if name=='report.json':
        need(isinstance(value,dict) and value.get('id')==identifier,'Отчёт не совпадает с запрошенным ID.')
    return value


def target_filter(bug,task):
    need(not (bug is not None and task is not None),'Укажите только одну цель.')
    fields={k:v for k,v in [('bug',bug),('task',task)] if v is not None}
    need(all(isinstance(v,str) and re.fullmatch(NUMBER,v) for v in fields.values()),
         'Укажите числовой номер задачи или бага.')
    return fields


def missing(client,limit,after,target=None):
    need(after is None or re.fullmatch(NUMBER,after),'Проверьте номер для продолжения списка.')
    path=MISSING+'?limit='+str(limit)+('&after='+after if after is not None else '')
    if target:
        path+='&'+urllib.parse.urlencode(target)
    try:
        data=client.request('GET',path)
    except HTTPError as exc:
        if target and exc.status in (404,409):
            raise qa.Problem('Цель не найдена или связь неоднозначна. Проверьте номер и рабочий релиз.') from None
        raise
    error='Проверьте ответ очереди QA Bot.'
    need(isinstance(data,dict) and type(data.get('total')) is int and isinstance(data.get('items'),list)
         and len(data['items'])<=min(limit,data['total']),error)
    items=[]
    result=dict(total=data['total'],items=items)
    if target:
        scope=data.get('scope')
        need(isinstance(scope,dict) and set(scope)=={'task','release'}|set(target)
             and all(isinstance(v,str) and re.fullmatch(NUMBER,v) for v in scope.values())
             and target.items()<=scope.items(),'QA Bot не подтвердил выбранную цель. Операция остановлена.')
        result.update(scope=scope,existing=[])
    last=int(after or 0)
    for row in data['items']:
        need(isinstance(row,dict) and all(isinstance(row.get(k),str) and re.fullmatch(NUMBER,row[k])
             for k in ('bug','task','release')) and int(row['bug'])>last
             and isinstance(row.get('revision'),str) and re.fullmatch(ID,row['revision']),error)
        last=int(row['bug'])
        item={key:row[key] for key in ('bug','task','release','revision')}
        if target:
            need(scope.items()<=item.items(),error)
        for key in ('title','description'):
            text=row.get(key)
            need(isinstance(text,str) and len(text)<=20000,error)
            item[key]='\n'.join(line for line in text.splitlines() if not history.SENSITIVE.search(line))
        items.append(item)
    if target:
        saved=data.get('existing')
        need(isinstance(saved,list) and len(saved)+len(items)<=limit,error)
        seen={row['bug'] for row in items}
        for row in saved:
            need(isinstance(row,dict) and all(isinstance(row.get(k),str) and re.fullmatch(p,row[k])
                 for k,p in [('bug',NUMBER),('id',ID),('item',md.KEY)])
                 and row['bug'] not in seen and int(row['bug'])>int(after or 0)
                 and row['bug']==target.get('bug',row['bug']),error)
            seen.add(row['bug'])
            result['existing'].append({k:row[k] for k in ('bug','id','item')})
            last=max(last,int(row['bug']))
    cursor=data.get('next')
    need(cursor is None or (last>int(after or 0) and cursor==str(last)),error)
    result['next']=cursor
    return result


def backfill(client,payload,target=None):
    path=MISSING+('?'+urllib.parse.urlencode(target) if target else '')
    rows=payload if isinstance(payload,list) else [payload]
    need(1<=len(rows)<=10,'Передайте от 1 до 10 описаний.')
    seen=set()
    for row in rows:
        need(isinstance(row,dict) and {'bug','revision','summary'}<=row.keys()
             and row.keys()<={'bug','revision','summary','steps','expected','actual'}
             and isinstance(row['bug'],str) and re.fullmatch(NUMBER,row['bug'])
             and isinstance(row['revision'],str) and re.fullmatch(ID,row['revision'])
             and row['bug'] not in seen,'Проверьте номер, редакцию и поля описания.')
        seen.add(row['bug'])
        if target and 'bug' in target:
            need(row['bug']==target['bug'],'Баг не соответствует запросу.')
        steps=row.get('steps',[])
        need(isinstance(steps,list) and ('steps' not in row or 1<=len(steps)<=50),'Проверьте шаги.')
        for value in steps+[row[k] for k in ('summary','expected','actual') if k in row]:
            need(history.clean(value) and len(value)<=8000,'Проверьте факты бага.')
        need(len(packed(row))<=65536,'Слишком большое описание.')
    results=[]
    for row in rows:
        bug,revision=row['bug'],row['revision']
        try:
            receipt=client.request('POST',path,packed(row))
            if (not isinstance(receipt,dict) or receipt.get('id')!=revision or receipt.get('bug')!=bug
                    or (target and not target.items()<=receipt.items())):
                raise Uncertain('Не подтверждено сохранение.')
            results.append(dict(bug=bug,id=revision,saved=True))
        except HTTPError as exc:
            results.append(dict(bug=bug,saved=False,status=exc.status))
            if exc.status not in (409,413,422):
                break
        except Uncertain:
            # A concurrent writer may have won. Compare the stored facts, not just the ID.
            try:
                card=item(client,revision,'PF-'+bug)
                same=card.get('planfixId')==bug and all(card.get(k)==row.get(k) for k in ('summary','steps','expected','actual'))
            except qa.Problem:
                same=False
            results.append(dict(bug=bug,id=revision,saved=True) if same else dict(bug=bug,saved=None))
            if not same:
                break
        except Offline as exc:
            results.append(dict(bug=bug,saved=False,reason=str(exc)))
            break
    return dict(results=results,remaining=len(rows)-len(results))


def main(args):
    if args[:1]==['pair']:
        need(all(value in ('--stdin','--replace','-h','--help') for value in args[1:]),
             'Код подключения нельзя передавать аргументом команды.')
    parser=argparse.ArgumentParser(prog='qa.py bot',description=(
        'QA Bot. send отправляет результат прогона, если пользователь не запретил отправку. '
        'Для создания отчётов из очереди нужен явный запрос и backfill --approve.'))
    commands=parser.add_subparsers(dest='action',required=True)
    commands.add_parser('init',help='Проверить наличие локальной привязки без сети')
    missing_cmd=commands.add_parser('missing',help='Баги рабочих релизов без отчёта из снимков QA Bot')
    missing_cmd.add_argument('--limit',type=int,choices=range(1,11),default=5)
    missing_cmd.add_argument('--after')
    fill=commands.add_parser('backfill',help='Сохранить описания без проведения теста из JSON в stdin')
    fill.add_argument('--approve',action='store_true')
    for command in (missing_cmd,fill):
        scope=command.add_mutually_exclusive_group()
        scope.add_argument('--bug',help='Номер одного бага Planfix')
        scope.add_argument('--task',help='Номер основной задачи Planfix')
    pairing=commands.add_parser('pair',help='Подключить QA Kit кодом из лички @qa_yg_hub_bot')
    pairing.add_argument('--stdin',action='store_true',help='Получить код из stdin без окна и без эха в терминале')
    pairing.add_argument('--replace',action='store_true',help='Заменить существующую привязку при вводе из stdin')
    publish=commands.add_parser('send',help='Отправить результаты проверки из stdin в QA Bot')
    # Accept legacy QA Kit invocations. Only backfill still needs a separate flag.
    publish.add_argument('--approve',action='store_true',help=argparse.SUPPRESS)
    publish.add_argument('--platforms')
    publish.add_argument('--media-stdin',action='store_true')
    commands.add_parser('receipt',help='Сверить квитанцию по requestKey из JSON в stdin')
    commands.add_parser('clear').add_argument('handle')
    for action in ('open','item','media','find','document'):
        cmd=commands.add_parser(action)
        cmd.add_argument('id')
        if action in ('item','media'):
            cmd.add_argument('bug')
        if action=='media':
            cmd.add_argument('name')
        if action=='find':
            for field in ('platform','deviceType',*history.FIELDS):
                cmd.add_argument('--'+re.sub('[A-Z]',lambda m:'-'+m[0].lower(),field),dest=field)
        if action=='document':
            cmd.add_argument('name',choices=('report.json','templates.json','report.md'))
    a=parser.parse_args(args)
    if a.action=='missing':
        print(qa.inline(missing(Client(),a.limit,a.after,target_filter(a.bug,a.task))))
        return
    if a.action=='backfill':
        need(a.approve,'Без разрешения описания не отправляются.')
        print(qa.inline(backfill(Client(),read_input(sys.stdin.buffer,False)[0],target_filter(a.bug,a.task))))
        return
    if a.action=='clear':
        print(qa.inline(clear(a.handle)))
        return
    if a.action=='send':
        payload,files=read_input(sys.stdin.buffer,a.media_stdin)
        result=send(Client(),payload,files,qa.platform_scope(a.platforms))
        print(qa.inline(result))
        if result['saved'] is not True:
            raise SystemExit(2)
        return
    client=Client()
    if a.action=='init':
        try:
            present=bool(token_ok(credential(client.origin)))
        except (qa.Problem,OSError):
            raise qa.Problem('Сначала проверьте системное хранилище. '+PAIR) from None
        result={'configured':present,'origin':client.origin,'message':'Привязка есть локально.' if present else PAIR}
    elif a.action=='pair':
        if a.stdin:
            current=credential(client.origin)
            need(a.replace or not current,'Уже есть привязка. При замене или после 401 добавьте --replace.')
        result=pair(client,prompt(from_stdin=a.stdin))
    elif a.action=='receipt':
        response=read_input(sys.stdin.buffer,False)[0]
        result=confirmation(client,receipt(client,response['requestKey']))
    elif a.action=='open':
        show(client,a.id)
        result={'opened':True}
    elif a.action=='item':
        result=item(client,a.id,a.bug)
    elif a.action=='media':
        result=material(client,a.id,a.bug,a.name)
    elif a.action=='document':
        result=document(client,a.id,a.name)
    else:
        filters={k:v for k,v in vars(a).items() if k not in ('id','action') and v is not None}
        result=history.select(document(client,a.id,'report.json'),filters)
    if a.action in ('item','find','document'):
        history.clean(qa.inline(result))
    print(qa.inline(result))
