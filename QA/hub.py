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
import journal
import mdreport as md
import qa
import supervisor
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
JOURNALS='/api/reports/'+ID+'/journals'
CURSOR=r'[A-Za-z0-9_-]{1,256}'
TASK_JOURNALS=re.compile('/api/tasks/'+NUMBER+r'/journals(?:\?cursor='+CURSOR+r')?')
JOURNAL_QUERY=r'(?:\?case='+md.KEY+r'(?:&platform=[a-z0-9]+)?|\?platform=[a-z0-9]+)?'
JOURNAL_GET=re.compile(JOURNALS+'(?:/'+journal.RUN+'(?:/reviews)?'+JOURNAL_QUERY+')?')
JOURNAL_POST=re.compile(JOURNALS+'(?:/'+journal.RUN+'/reviews)?')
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
        publishing=method=='POST' and path=='/api/reports'
        recording=method=='POST' and JOURNAL_POST.fullmatch(path)
        need((method=='GET' and (JOURNAL_GET.fullmatch(path) or TASK_JOURNALS.fullmatch(path) or
                                 ROUTES.fullmatch(path) or QUEUE.fullmatch(path) or
                                 re.fullmatch('/api/reports(?:/'+ID+')?',path))) or
             (method=='POST' and (pairing or publishing or recording or SUBMIT.fullmatch(path) or re.fullmatch('/api/reports/'+ID+'/open',path))),
             'Недопустимая команда QA Bot.')
        if recording:
            need(journal.matches(journal.RUN,key) and mime=='application/json' and
                 isinstance(data,bytes) and len(data)<=journal.LIMIT,'Проверьте размер и ключ записи журнала.')
        headers={'Accept':'application/json'}
        if not pairing:
            token=credential(self.origin)
            if not token_ok(token):
                raise Offline(PAIR)
            headers['Authorization']='Bearer '+token
        if data is not None:
            headers['Content-Type']=mime
        if publishing or recording:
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
            if res.status not in ((200,201) if recording else (201,) if publishing else (200,)):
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


class ReportTooLarge(qa.Problem):
    pass


def encode(report,files):
    raw=packed(report)
    if len(raw)>md.LIMIT:
        raise ReportTooLarge('JSON отчёта превышает 1 МиБ.')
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
        if size+len(marker)+2>FORM_LIMIT:
            raise ReportTooLarge('Форма превышает 64 МиБ.')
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
    if 'continuation' in payload or payload.get('facts',payload).get('mode')=='supplement':
        return supplement(client,payload,files,platforms,preview=False)
    report=md.publication(payload,platforms)
    trace=journal.prepare(payload,report)
    supervisor.enforce(payload,report,trace)
    prepared=qa.prepare_handoffs(payload.get('facts',payload),report)
    import journal_io
    journal_io.check_risks(client,payload.get('facts',payload))
    result=publish_report(client,payload,report,files)
    result.update(qa.deliver_handoffs(prepared,report.get('task')))
    return with_journal(client,result,trace)


def with_journal(client,result,trace):
    if trace:
        import journal_io
        result['journal']=journal_io.deliver(client,trace,result)
    return result


def publish_report(client,payload,report,files,*,strict=False):
    # Never retry a POST to negotiate optional material. Size is checked locally.
    facts=payload.get('facts',payload)
    block=report.get('testCases',{})
    warnings=[]
    if (facts.get('mode') not in ('quick','bug','regression') and
            ('caseIds' in facts or 'casePreparation' in facts) and not block.get('cases')):
        warnings.append('Не удалось собрать пять разных кейсов. Проверьте caseIds, условия, шаги и ожидания.')
    prepared={b['issueId'] for b in block.get('bugs',[])}
    missing=[b['id'] for b in report['issues'] if b['id'] not in prepared]
    if missing:
        warnings.append('Для /test_cases проверьте исходные шаги, результаты и привязку у '+', '.join(missing)+'.')
    try:
        try:
            data,mime,key=encode(report,files)
        except ReportTooLarge:
            if 'testCases' not in report:
                raise
            data,mime,key=encode({k:v for k,v in report.items() if k!='testCases'},files)
            warnings=['Материалы /test_cases превысили лимит. Отправлен только основной отчёт.']
    except qa.Problem as error:
        if strict:
            raise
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
    if warnings:
        result['caseWarning']=' '.join(warnings)
    try:
        show(client,identifier)
        result['opened']=True
    except (qa.Problem,OSError) as error:
        result.update(opened=False,reason=str(error) if isinstance(error,qa.Problem) else 'Браузер недоступен.')
    return result


def item(client,identifier,bug,*,criterion=False):
    need(isinstance(bug,str) and re.fullmatch(md.KEY,bug),'Проверьте ID бага.')
    if criterion:
        doc=document(client,identifier,'report.json')
        row=next((r for r in md.rows(doc,'items') if r.get('id')==bug),None)
    else:
        row=client.request('GET',report_path(identifier)+'/items/'+bug)
    need(isinstance(row,dict) and row.get('id')==bug and row.get('kind')=='bug',
         'Для ретеста нужен выбранный баг. Вопросы исключены.')
    if criterion:
        key=row.get('criterion')
        match=next((r for r in md.rows(doc,'checks') if key and r.get('id')==key),None)
        return dict(row,sourceCheck=md.fields(match,('id','name','role','precondition','actions','expected'))
                    if match else None)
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



def matching_reports(client,fresh,options):
    """Only enumerate report metadata. Fetch documents for this exact task/release."""
    from datetime import datetime, timezone
    task=str(fresh.get('task',''))
    release=str(fresh.get('release',''))
    need(re.fullmatch(NUMBER,task) and re.fullmatch(r'[A-Za-z0-9_.+-]{1,99}',release),
         'Для допроверки нужны точный номер основной задачи и релиз.')
    env=('branch','frontend','backend')
    need(all(md.has_text(fresh.get(k)) for k in ('branch','backend')) and
         (md.has_text(fresh.get('frontend')) or all(set(c.get('cells',{}))=={'backend'}
          for c in md.rows(fresh,'checks'))),'Сверьте ветку и обе сборки допроверки.')
    listing=client.request('GET','/api/reports')
    need(isinstance(listing,list) and all(isinstance(r,dict) for r in listing),'Нет списка отчётов QA Bot.')
    def matches(r):
        return (str(r.get('task'))==task and not r.get('sample') and r.get('source')!='planfix'
                and release in (str(r.get('rid','')),r.get('tag')))
    def date(r):
        try:
            d=datetime.fromisoformat(r['date'].replace('Z','+00:00'))
            if d.tzinfo:
                return d.astimezone(timezone.utc)
        except (ValueError,KeyError,AttributeError):
            pass
        raise qa.Problem('Нельзя установить порядок исходных отчётов.')
    rows=[r for r in listing if matches(r)]
    base=options.get('base')
    supplements=options.get('additions',[])
    need(isinstance(supplements,list) and (not supplements or base),'Для дополнений укажите ID основы.')
    explicit=([base]+supplements) if base else []
    for key in explicit:
        path=report_path(key)
        if not any(r.get('id')==key for r in rows):
            need('additions' in options,'Основа за пределами списка. Сверьте и укажите ID всех дополнений в additions.')
            meta=client.request('GET',path)
            need(isinstance(meta,dict) and meta.get('id')==key and matches(meta),
                 'Выбранная основа или дополнение не соответствует задаче и релизу.')
            rows.append(meta)
    need(rows,'В последних 50 отчётах нет подходящей основы. Уточните задачу, релиз и ID полного отчёта.')
    need(len({(str(r.get('rid')),r.get('tag')) for r in rows})==1,'Неоднозначный релиз. Уточните его ID.')
    ordered=sorted(rows,key=date,reverse=True)
    need(len({r['id'] for r in rows})==len(rows),'Дубли ID в списке QA Bot.')
    selected=[]
    for meta in ordered:
        doc=document(client,meta['id'],'report.json')
        need(all(str(doc.get(k,''))==str(meta.get(k,'')) for k in ('task','rid','tag','date')) and
             re.fullmatch(NUMBER,str(doc.get('rid',''))) and md.has_text(doc.get('tag')),
             'Документ расходится с номером задачи, релизом или датой в списке.')
        if any(doc.get(k) and doc[k]!=fresh.get(k,'') for k in env):
            continue
        need(all(doc.get(k,'')==fresh.get(k,'') for k in env),
             'Не хватает сведений об окружении исходного отчёта. Сверьте ветку и сборки.')
        need(not selected or date(doc)!=date(selected[-1]),'Нельзя определить порядок дополнений с одной датой.')
        if 'bugs' in meta:
            need(sum(card.get('kind')=='bug' for card in md.rows(doc,'items'))==
                 meta['bugs']+meta.get('fixedBugs',0),'Не хватает исходных багов. Публикация остановлена.')
        decision=doc.get('decision') or ''
        full=doc.get('mode')=='full' or decision.startswith(
            ('Задача принята','Нужна доработка','Приёмка остаётся открытой'))
        part=doc.get('mode') in ('quick','bug','supplement','regression') or decision.startswith(
            ('Быстрая проверка','Проверка бага','Регресс','Допроверка','Дополнение','Дополнительная проверка'))
        need(full or part or meta['id'] in explicit,
             'Не определён тип отчёта '+meta['id']+'. Сверьте ID основы и дополнений.')
        selected.append(doc)
        if full or meta['id']==base:
            need(not part and (not base or meta['id']==base) and set(explicit)<={r['id'] for r in selected},
                 'Основа устарела или дополнение относится к другой приёмке. Сверьте источники.')
            return list(reversed(selected)),[r['id'] for r in ordered if r in listing]
    raise qa.Problem('Нет полного отчёта для этой ветки и сборки. Отдельный отчёт не отправлен.')


def collect_media(sources,fresh,files):
    """Keep captions per card. Reuse identical immutable content across cards."""
    remote={}
    local={}
    for doc in sources:
        for item in md.rows(doc,'items'):
            attachments=[]
            for a in md.rows(item,'attachments'):
                name=a.get('name','')
                mime=a.get('mime')
                need(isinstance(name,str) and re.fullmatch(MEDIA,name) and
                     md.FORMATS.get(mime)==name.split('.')[-1],'Неполные сведения об исходном вложении.')
                remote[name]=(doc['id'],mime)
                attachments.append(dict(file=name,device=a.get('device','all'),label=a.get('label') or name))
            item['attachments']=attachments
    used=set()
    for card in md.rows(fresh,'issues')+md.rows(fresh,'questions'):
        for a in md.rows(card,'attachments'):
            original=a.get('file')
            need(isinstance(original,str) and md.FILE.fullmatch(original) and original in files,
                 'Не хватает нового вложения допроверки.')
            raw=files[original]
            mime=md.identify(raw)
            name=digest(raw)+'.'+md.FORMATS[mime]
            used.add(original)
            local[name]=raw
            a.update(file=name,device=a.get('device','all'),label=a.get('label') or original)
    need(used==set(files),'Есть непривязанные вложения допроверки.')
    need(len(set(local)|set(remote))<=24,'В полном отчёте больше 24 файлов. Нужна сверка до отправки.')
    return remote,local


def supplement(client,payload,files,platforms,*,preview,handoff=False):
    from copy import deepcopy
    fresh=deepcopy(payload.get('facts',{}))
    options=payload.get('continuation',{})
    need(isinstance(fresh,dict) and isinstance(options,dict) and
         set(options)<={'base','additions','plan','resolved','review'},
         'Сверьте facts и параметры continuation.')
    need('continuation' in payload or fresh.get('mode')=='supplement',
         'Укажите facts.mode = supplement, чтобы не отправить дополнение отдельно.')
    need(not any(fresh.get(k) for k in ('media','attachments')),
         'Прикрепите материалы к конкретному багу или вопросу.')
    need(all(k not in payload or str(payload[k])==str(fresh.get(k)) for k in ('task','release')),
         'Номера задачи или релиза расходятся.')
    batch=md.matrix(md.rows(fresh,'checks'))
    need(batch and all(c['cells'] for c in batch.values()),'Нужны фактические результаты допроверки.')
    for scope in (platforms,fresh.get('platforms')):
        if scope:
            need(all(set(c['cells'])<=set(scope) for c in batch.values()) and
                 all(r.get('platform') in scope for r in md.rows(fresh,'retests')),
                 'Допроверка вне запрошенного охвата.')
            for bug in md.rows(fresh,'issues'):
                history.systems(bug,fresh.get('configurations',{}),scope)
    sources,index=matching_reports(client,fresh,options)
    remote,media=collect_media(sources,fresh,files)
    facts,retained,updates,changed=history.combine(sources,fresh,options)
    removed,notes=history.reconcile(facts,sources,updates,options)
    coverage={}
    for field in ('casePreparation','caseIds'):
        if field in fresh:
            facts[field]=fresh[field]
    report=md.publication(facts,retained=retained,sources=sources,review_out=coverage)
    source_ids=[r['id'] for r in sources]
    stamp=digest(packed([source_ids,report]))
    base=sources[0]
    trace=journal.prepare(payload,report,base=base['id'])
    prepared=qa.prepare_handoffs(fresh,report,title=base.get('title'))
    if not preview and 'audit' in facts:
        import journal_io
        journal_io.check_risks(client,facts)
    materials=report.get('testCases',{})
    if 'caseIds' in fresh or 'casePreparation' in fresh:
        changed |= bool(materials.get('cases') and materials!=base.get('testCases'))
    warnings=history.incomplete(sources,facts,coverage,options)
    if warnings and coverage['verdict']=='ok':
        coverage.update(verdict='other',gaps=coverage['gaps']+warnings)
        report['recap']['decision']='Приёмка остаётся открытой. '+warnings[0]
    if preview:
        info=dict(base=base['id'],additions=source_ids[1:],review=None if warnings else stamp,
                  testCases=dict(ids=[case['id'] for case in materials.get('cases',[])],
                                 bugs=[case['issueId'] for case in materials.get('bugs',[])]),
                  missing=warnings,checks=len(facts['checks']),
                  issues=len(facts['issues']),files=len(set(remote)|set(media)),coverage=coverage,
                  failureLinks=md.failure_summary(report),
                  decision=report['recap']['decision'],context=report.get('context',''),
                  removed=removed,limitations=notes,unchanged=not changed and not removed)
        history.clean(qa.inline(info))
        if trace:
            info['journalPreview']=journal.summary(trace)
        info.update(qa.handoff_previews(prepared))
        if handoff:
            need(not warnings,'Сначала устраните пробелы исходной матрицы в bot preview.')
            info.update(qa.deliver_handoffs(prepared,report.get('task')))
        return info
    need(not warnings,'Неполные исходные данные. Проверьте missing в bot preview. Публикации не было.')
    supervisor.enforce(payload,report,trace,coverage)
    if not changed and not removed:
        result=dict(confirmation(client,base['id']),unchanged=True,opened=False,
                    **qa.deliver_handoffs(prepared,report.get('task')))
        return with_journal(client,result,trace)
    need(options.get('review')==stamp,'Перед отправкой выполните bot preview и сверьте новый состав, ограничения и покрытие.')
    for name,(identifier,mime) in remote.items():
        if name not in media:
            raw,kind=client.request('GET',report_path(identifier)+'/media/'+name,limit=md.MEDIA_LIMIT)
            need(kind==mime==md.identify(raw) and name==digest(raw)+'.'+md.FORMATS[mime],
                 'Исходное вложение не прошло проверку типа или SHA-256. Отчёт не отправлен.')
            media[name]=raw
            need(sum(map(len,media.values()))<=FORM_LIMIT,'Вложения превышают лимит формы. Отчёт не отправлен.')
    # Recheck the source window after downloading media. The service has no conditional POST.
    latest=client.request('GET','/api/reports')
    current={r['id'] for r in latest if str(r.get('task'))==str(base['task']) and
             str(r.get('rid'))==str(base['rid']) and r.get('tag')==base['tag'] and
             not r.get('sample') and r.get('source')!='planfix'}
    need(current==set(index),'Список отчётов изменился. Повторите сверку через bot preview.')
    result=publish_report(client,payload,report,media,strict=True)
    result.update(qa.deliver_handoffs(prepared,report.get('task')))
    return with_journal(client,result,trace)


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
    preview=commands.add_parser('preview',help='Сверить дополнение с полной приёмкой без публикации')
    preview.add_argument('--platforms')
    preview.add_argument('--media-stdin',action='store_true')
    preview.add_argument('--handoff',action='store_true',help='Выдать памятку по объединённым фактам без отправки')
    commands.add_parser('receipt',help='Сверить квитанцию по requestKey из JSON в stdin')
    commands.add_parser('clear').add_argument('handle')
    for action in ('open','item','media','find','document'):
        cmd=commands.add_parser(action)
        cmd.add_argument('id')
        if action in ('item','media'):
            cmd.add_argument('bug')
        if action=='item':
            cmd.add_argument('--criterion',action='store_true',help='Извлечь условия связанной проверки в памяти')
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
    if a.action in ('send','preview'):
        payload,files=read_input(sys.stdin.buffer,a.media_stdin)
        if a.action=='preview':
            print(qa.inline(supplement(Client(),payload,files,qa.platform_scope(a.platforms),
                                       preview=True,handoff=a.handoff)))
            return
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
        result=item(client,a.id,a.bug,criterion=a.criterion)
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
