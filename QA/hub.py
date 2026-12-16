"""QA Hub API. Credentials, documents and regression state live only in this process."""
import argparse
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import hashlib
import http.client
import json
import os
import re
import secrets
import ssl
import time
import sys
import urllib.parse
import uuid
import webbrowser

import history
import mdreport as md
import qa

need = qa.need
DEFAULT_URL = 'https://48.102.180.57'
PAIR = '/api/codex/pair'
INBOX = '/api/reports/inbox'
CONNECT = 'Для подключения запустите python qa.py hub pair в отдельном процессе.'
ERRORS = {
    401:'Доступ Codex отсутствует или отозван. '+CONNECT,
    403:'Нет прав на действие или изменение чужого отчёта.',
    404:'Документ или релиз не найден.',
    409:'Конфликт. Прочитайте актуальный документ и сверьте правки.',
    413:'Документ превышает 2 МиБ.',
    415:'Проверьте тип документа и кодировку UTF-8.',
    410:'Срок подключения истёк. '+CONNECT,
    429:'Слишком много запросов. Повторите позже.',
    422:'Проверьте поля документа и полноту результата.',
}


class HubError(qa.Problem):
    def __init__(self,status):
        self.status=status
        super().__init__(f'QA Hub HTTP {status}. '+ERRORS.get(status,'Запрос отклонён.'))


class AccessError(qa.Problem):
    pass


class Uncertain(qa.Problem):
    """Connection failed or a successful write could not be decoded."""


def number(value,digits=10):
    need(re.fullmatch(r'[1-9][0-9]{0,'+str(digits-1)+'}',str(value)),'Некорректный номер или версия')
    return str(value)


def origin(value):
    # The exact same authority selects the credential and the connection.
    need(re.fullmatch(r'https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?/?',value),
         'Нужен HTTPS-адрес QA Hub без пути или параметров')
    parsed = urllib.parse.urlsplit(value)
    need(parsed.hostname and parsed.port!=0,'Проверьте адрес сервиса')
    return value.removesuffix('/')


def configured_url():
    return origin(os.environ.get('QA_HUB_URL') or DEFAULT_URL)


class Credential(ctypes.Structure):
    _fields_ = [('Flags',wintypes.DWORD),('Type',wintypes.DWORD),
                ('TargetName',wintypes.LPWSTR),('Comment',wintypes.LPWSTR),
                ('LastWritten',wintypes.FILETIME),('CredentialBlobSize',wintypes.DWORD),
                ('CredentialBlob',ctypes.c_void_p),('Persist',wintypes.DWORD),
                ('AttributeCount',wintypes.DWORD),('Attributes',ctypes.c_void_p),
                ('TargetAlias',wintypes.LPWSTR),('UserName',wintypes.LPWSTR)]


def windows_credential(target,value=None):
    api=ctypes.WinDLL('Advapi32.dll',use_last_error=True)
    if value is not None:
        blob=value.encode('utf-16-le')
        buffer=ctypes.create_string_buffer(blob)
        record=Credential(Type=1,TargetName=target,UserName='Codex',Persist=2,
                          CredentialBlobSize=len(blob),CredentialBlob=ctypes.cast(buffer,ctypes.c_void_p))
        api.CredWriteW.argtypes=[ctypes.POINTER(Credential),wintypes.DWORD]
        api.CredWriteW.restype=wintypes.BOOL
        need(api.CredWriteW(ctypes.byref(record),0),'Не удалось записать ключ в хранилище Windows.')
        return
    pointer=ctypes.POINTER(Credential)()
    api.CredReadW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.POINTER(type(pointer))]
    api.CredReadW.restype=wintypes.BOOL
    api.CredFree.argtypes=[ctypes.c_void_p]
    api.CredFree.restype=None
    if not api.CredReadW(target,1,0,ctypes.byref(pointer)):
        if ctypes.get_last_error()==1168:  # ERROR_NOT_FOUND
            return None
        raise AccessError('Нет доступа к системному хранилищу Windows.')
    try:
        record=pointer.contents
        need(record.Type==1 and record.TargetName==target and record.CredentialBlob
             and 0<record.CredentialBlobSize<=1024,'Проверьте запись доступа QA Hub в Windows.')
        try:
            value=ctypes.string_at(record.CredentialBlob,record.CredentialBlobSize).decode('utf-16-le')
        except UnicodeError:
            raise qa.Problem('Некорректное кодирование записи доступа QA Hub.') from None
        need(re.fullmatch(r'[A-Za-z0-9_-]{32,256}',value),'Некорректная запись доступа QA Hub.')
        return value
    finally:
        api.CredFree(pointer)


def keychain(target,value=None):
    # Explicit system backends only. Never consult keyring's fallback providers.
    if sys.platform=='win32':
        return windows_credential(target,value)
    need(sys.platform in ('linux','darwin'),'Поддерживаются Windows, macOS и Linux.')
    try:
        if sys.platform=='darwin':
            from keyring.backends.macOS import Keyring
        else:
            from keyring.backends.SecretService import Keyring
        backend=Keyring()
        if value is not None:
            backend.set_password(target,'Codex',value)
            return
        return backend.get_password(target,'Codex')
    except Exception:
        raise AccessError('Проверьте зависимости и доступ к Keychain или Secret Service в сеансе пользователя.') from None


def valid_key(value):
    need(isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9_-]{32,256}',value),
         'Нет корректного ключа для этого адреса. '+CONNECT)
    return value


class MissingCredential(AccessError):
    pass


def read_credential(url):
    value=keychain('QA Hub Codex:'+origin(url))
    if value is None:
        raise MissingCredential(CONNECT)
    return valid_key(value)


def pair(client):
    """Does not read stdin. Only the public challenge may be shown to the user."""
    target='QA Hub Codex:'+client.url
    existing=keychain(target)
    if existing is not None:
        try:
            releases(client)
        except HubError as exc:
            if exc.status!=401:
                raise
        else:
            print('Этот компьютер уже подключён к QA Hub.',file=sys.stderr)
            return
    token='codex_'+secrets.token_urlsafe(32)
    deadline=time.monotonic()+180
    reply=client.post_json(PAIR,dict(digest=hashlib.sha256(token.encode()).hexdigest()))
    url,code=reply.get('url'),reply.get('code')
    need(isinstance(url,str) and re.fullmatch(re.escape(client.url)+r'/#codex=[A-Za-z0-9_-]{32}',url)
         and isinstance(code,str) and re.fullmatch(r'[0-9A-F]{8}',code)
         and reply.get('expiresIn')==180 and reply.get('interval')==3,
         'Неверные параметры привязки устройства. Ссылка не открыта.')
    print(f'{client.url} · Сверьте код {code[:4]} {code[4:]} в браузере и подтвердите подключение. '
          'Для отмены нажмите Ctrl+C.',file=sys.stderr,flush=True)
    opened=False
    if sys.platform!='linux' or os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'):
        try:
            opened=webbrowser.open(url)
        except (webbrowser.Error,OSError):
            pass
    if not opened:
        print('Откройте в своём браузере '+url,file=sys.stderr,flush=True)
    while time.monotonic()+3<deadline:
        time.sleep(3)
        left=deadline-time.monotonic()
        if left<=0:
            break
        try:
            result=client.request('/api/releases',temporary=token,timeout=min(left,10))
        except HubError as exc:
            if exc.status==401:
                continue
            raise
        need(isinstance(result.get('releases'),list),'Сервер не подтвердил доступ. '+CONNECT)
        if time.monotonic()>=deadline:
            break
        need(keychain(target)==existing,'Запись доступа уже изменилась. Проверьте подключение.')
        keychain(target,token)
        print('Устройство подключено к QA Hub.',file=sys.stderr)
        return
    raise qa.Problem('Привязка не подтверждена за три минуты. '+CONNECT)


def connect_device(client):
    try:
        pair(client)
    except KeyboardInterrupt:
        raise AccessError('Подключение отменено. '+CONNECT) from None
    except Uncertain:
        raise AccessError('Подключение не подтверждено. Проверьте сеть. '+CONNECT) from None


ROUTE = re.compile(
    r'/api/(?:codex/pair|releases(?:/[0-9]+/(?:scope'
    r'|tasks/[0-9]+/(?:brief(?:\?bug=[A-Za-z0-9_.-]{1,200})?|observations)'
    r'|regression/(?:(?:plan|generated|results)\.md|plan\.json(?:\?item=[A-Za-z0-9_.-]{1,200})?|results\.json)))?'
    r'|reports/inbox(?:/[0-9a-f]{32})?|reports/[0-9]+(?:/v[0-9]+/r[0-9]+)?\.md)')


class Client:
    def __init__(self,url,*,connect=False):
        self.url=origin(url)
        self.connect=connect

    def request(self,path,data=None,*,headers=None,document=False,metadata=False,
                json_body=False,temporary=None,timeout=35):
        need(ROUTE.fullmatch(path),'Недопустимый маршрут QA Hub')
        need(data is None or (0<len(data)<=md.LIMIT),'Нужен непустой документ до 2 МиБ.')
        need(set(headers or {})<={'If-Match','If-None-Match','X-QA-Retest','Idempotency-Key'},'Недопустимый заголовок')
        fields={'Accept':'text/plain' if document else 'application/json',**(headers or {})}
        if data is not None:
            fields['Content-Type']='application/json' if json_body else 'text/plain; charset=utf-8'
        if path==PAIR:
            need(json_body and data and not headers and temporary is None,'Проверьте запрос подключения')
            fields['X-QA-Pair']='1'
        elif temporary is not None:
            need(path=='/api/releases' and data is None,'Проверьте маршрут подтверждения')
            fields['X-QA-Codex']=valid_key(temporary)
        else:
            try:
                fields['X-QA-Codex']=read_credential(self.url)
            except MissingCredential:
                if not self.connect:
                    raise
                self.connect=False
                connect_device(self)
                fields['X-QA-Codex']=read_credential(self.url)
            except qa.Problem as err:
                raise AccessError(str(err)) from None
        parsed=urllib.parse.urlsplit(self.url)
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_default_certs()
        connection=http.client.HTTPSConnection(parsed.hostname,parsed.port,timeout=timeout,context=context)
        connection.set_debuglevel(0)
        try:
            # A single direct HTTPS request. No redirects, cookies or environment proxy.
            connection.request('GET' if data is None else 'POST',path,body=data,headers=fields)
            response=connection.getresponse()
            if not 200<=response.status<300:
                raise HubError(response.status)
            if temporary is not None and response.status!=200:
                raise Uncertain('Сервер не подтвердил привязку. '+CONNECT)
            limit=md.LIMIT if document else 16*1024*1024
            raw=response.read(limit+1)
            if len(raw)>limit:
                raise Uncertain('Слишком большой ответ QA Hub.')
            mime=response.headers.get_content_type()
            if document:
                need(mime=='text/plain','Ожидался текст документа QA Hub.')
                return md.decode(raw),response.headers
            if mime!='application/json':
                raise Uncertain('Неожиданный формат ответа QA Hub.')
            result=json.loads(raw)
            if not isinstance(result,dict):
                raise Uncertain('Некорректный ответ QA Hub.')
            return (result,response.headers) if metadata else result
        except (OSError,http.client.HTTPException,UnicodeError,json.JSONDecodeError):
            raise Uncertain('Не удалось подтвердить ответ QA Hub. Проверьте сеть и TLS.') from None
        finally:
            connection.close()
            fields.clear()

    def post_json(self,path,payload,stamp=None):
        headers={'If-Match':stamp} if stamp else {}
        return self.request(path,qa.inline(payload).encode(),headers=headers,json_body=True)

    def document(self,path):
        return self.request(path,document=True)

    def post(self,path,text,headers):
        return self.request(path,text.encode(),headers=headers)


def etag(headers):
    value=headers.get('ETag','')
    need(re.fullmatch(r'"[^"\r\n]+"',value),'QA Hub не вернул ETag документа.')
    return value


def releases(client):
    return [(number(r['id']),r['tag']) for r in client.request('/api/releases')['releases']]


def scope(client,tag,rid=None):
    need(re.fullmatch(md.TAG,tag),'Укажите полный тег релиза')
    ids=[k for k,name in releases(client) if tag==name and (rid is None or rid==k)]
    need(len(ids)==1,'Тег не найден или неоднозначен. Уточните --release и --rid.')
    rid=ids[0]
    data=client.request('/api/releases/'+rid+'/scope')
    need(number(data['id'])==rid and data['tag']==tag,'Получен другой релиз')
    tasks={number(t['id']):t for t in data['tasks']}
    need(len(tasks)==len(data['tasks']),'Повтор задачи в составе релиза')
    return rid,tasks,data['regression']


def report_ref(task,tag,card):
    ref=card['report']
    if ref is None:
        return None
    need(number(ref['task'])==task and ref['release']==tag and ref['format'] in ('md','html'),
         'В составе релиза другой номер задачи, тег или формат отчёта')
    number(ref['id'])
    return int(number(ref['version'],6)),int(number(ref['rev'],9))


def identity(text,task):
    head=text.split('\n## ',1)[0]
    def get(label,optional=False):
        values=re.findall(r'^- '+label+r': (.+)$',head,re.M)
        if optional and not values:
            return None
        need(len(values)==1,'Проверьте метаданные отчёта')
        return values[0]
    need(text.startswith('# QA · ') and get('Задача')==task,'Получен отчёт другой задачи')
    return get('Релиз',True),int(number(get('Версия'),6))


def exact(client,task,tag,card):
    pair=report_ref(task,tag,card)
    need(pair,'Для выбранного релиза отчёта нет')
    version,rev=pair
    text,headers=client.document(f'/api/reports/{task}/v{version}/r{rev}.md')
    actual,found=identity(text,task)
    need(found==version,'Версия не совпадает с составом релиза')
    if card['report']['format']=='md':
        md.parse(text,task,tag,version)
    else:
        # Only scope can establish a historical binding without a full tag.
        need(not actual or not re.fullmatch(md.TAG,actual) or actual==tag,'Архив другого релиза')
    return text,etag(headers)


def get_report(client,task,tag,card):
    if card is None:
        text,headers=client.document(f'/api/reports/{task}.md')
        actual,version=identity(text,task)
        return dict(task=task,release=actual,version=version,etag=etag(headers),text=text)
    text,stamp=exact(client,task,tag,card)
    return dict(report=card['report'],etag=stamp,text=text)


def fields(item,names):
    return {key:item[key] for key in names.split() if key in item}


def brief(client,rid,task,tag,card,bug=None):
    ref=report_ref(task,tag,card)
    need(ref,'Для выбранного релиза отчёта нет')
    endpoint=f'/api/releases/{rid}/tasks/{task}/brief'
    if bug is not None:
        need(re.fullmatch(r'[A-Za-z0-9_.-]{1,200}',bug),'Проверьте ID бага')
        endpoint+='?bug='+bug
    data,headers=client.request(endpoint,metadata=True)
    need(str(data.get('task'))==task and data.get('release')==tag and data.get('format')==card['report']['format']
         and (data.get('version'),data.get('rev'))==ref,'Задача, тег или редакция изменились. Обновите сводку.')
    result=fields(data,'task release version rev format title verdict')
    result['etag']=etag(headers)
    if bug is None:
        bugs=[fields(b,'id title criterion') for b in data['bugs']]
        need(len({str(b['id']) for b in bugs})==len(bugs) and type(data.get('checks')) is int
             and data['checks']>=0,'Проверьте сводку отчёта.')
        return dict(result,checks=data['checks'],bugs=bugs)
    issue=data['bug']
    need(str(issue['id'])==bug,'Получен другой баг')
    result['bug']=fields(issue,'id title criterion summary severity priority platforms')
    if data.get('check'):
        check=data['check']
        need(check['id']==issue.get('criterion'),'Получена другая проверка')
        result['check']=fields(check,'id name role precondition actions expected cells')
    return result


def confirmation(client,task,version,rev,url):
    revision=number(rev,9)
    need(url==f'/reports/{task}/v{version}/r{revision}','Ссылка на редакцию не подтверждена')
    return f'Отчёт в QA Hub, редакция {revision}. {client.url}{url}'


def confirm_after_failure(client,task,tag,rid,text,version):
    latest,_=client.document(f'/api/reports/{task}.md')
    need(latest==text,'Серверный текст отличается')
    _,tasks,_=scope(client,tag,rid)
    card=tasks[task]
    selected,rev=report_ref(task,tag,card)
    need(selected==version and card['report']['format']=='md' and exact(client,task,tag,card)[0]==text,
         'Редакция не подтверждена')
    return confirmation(client,task,version,rev,f'/reports/{task}/v{version}/r{rev}')


def emergency(task,text,reason):
    """The only report write. No temp files, overwrites or duplicate copies."""
    root=qa.ROOT/'Отчёты'
    need(not root.is_symlink() and root.resolve().parent==qa.ROOT.resolve(),'Недопустимый каталог выдачи')
    root.mkdir(exist_ok=True)
    raw=text.encode('utf8')
    name=task+'-Report'
    paths=[root/(name+'.md'),root/(name+'-'+hashlib.sha256(raw).hexdigest()[:12]+'.md')]
    for path in paths:
        if path.is_symlink():
            continue
        try:
            with open(path,'xb',opener=lambda name,flags:os.open(name,flags,0o600)) as dest:
                dest.write(raw)
        except FileExistsError:
            if not path.is_file() or path.read_bytes()!=raw:
                continue
        raise qa.Problem(f'{reason} Единственный файл для передачи пользователю — {path}')
    raise qa.Problem('Не удалось выдать файл без перезаписи существующих документов.')


def uncertain(error):
    return isinstance(error,Uncertain) or (isinstance(error,HubError) and (error.status==408 or error.status>=500))


def report_reply(client,task,version,result,actions):
    rev=result.get('rev')
    if (result.get('action') not in actions or result.get('version')!=version or type(rev) is not int
            or not 0<rev<10**9 or result.get('url')!=f'/reports/{task}/v{version}/r{rev}'):
        raise Uncertain('Сервер не подтвердил редакцию.')
    return confirmation(client,task,version,rev,result['url'])


def observation_entries(items,bugs,platforms):
    need(isinstance(items,list) and items,'Нужны фактические наблюдения')
    seen=set()
    entries=[]
    now=datetime.now(timezone.utc).isoformat(timespec='seconds')
    for item in items:
        entry=fields(item,'bug platform build status note time')
        entry.setdefault('time',now)
        need(len(entry)==6 and all(isinstance(v,str) and v.strip() for v in entry.values()),
             'Проверьте ID, платформу, сборку, статус, наблюдение и время')
        key,platform=entry['bug'],entry['platform']
        need(key in bugs and (key,platform) not in seen,'Посторонний или повторный баг и платформа')
        need(platform in qa.PLATFORMS and (not platforms or platform in platforms)
             and entry['status'] in qa.STATUSES,'Проверьте охват платформ и статус')
        datetime.fromisoformat(entry['time'].replace('Z','+00:00'))
        seen.add((key,platform))
        entries.append(entry)
    return entries


def observations(client,rid,task,tag,card,payload,platforms):
    base=brief(client,rid,task,tag,card)
    need(base['format']=='md','Архивная проекция доступна только для чтения.')
    need(payload.get('etag')==base['etag'],'Прочитайте текущую сводку и сверьте ETag до правки.')
    entries=observation_entries(payload.get('entries'),{b['id'] for b in base['bugs']},platforms)
    endpoint=f'/api/releases/{rid}/tasks/{task}/observations'
    try:
        result=client.post_json(endpoint,dict(tag=tag,entries=entries),base['etag'])
        return report_reply(client,task,base['version'],result,('revision','duplicate'))
    except (Uncertain,HubError,AccessError) as error:
        # Only on failure, reconstruct from the immutable *original* revision.
        try:
            original,stamp=exact(client,task,tag,card)
            need(stamp==base['etag'],'Изменился исходный документ')
            proposal=history.update(original,task,tag,entries,platforms)
        except (ValueError,KeyError,TypeError,OSError):
            raise qa.Problem(f'{error} Нет подтверждённой основы для файла. Сверьте QA Hub перед повтором.') from None
        if uncertain(error):
            try:
                return confirm_after_failure(client,task,tag,rid,proposal,base['version'])
            except (ValueError,KeyError,TypeError,OSError):
                error='Исход отправки не подтверждён. Сверьте QA Hub перед повтором.'
        emergency(task,proposal,error)


def inbox_body(payload,task,tag,platforms):
    """An optional task reference is data only. Never open a user-supplied URL."""
    facts=payload['facts']
    def hint(key,arg=None):
        values=[v for v in (arg,payload.get(key),facts.get(key)) if v is not None]
        need(all(str(v)==str(values[0]) for v in values),'Противоречивые подсказки для распределения')
        return values[0] if values else None
    task=hint('task',task)
    tag=hint('release',tag)
    body=dict(title=md.one(facts['title']))
    if task is not None:
        body['task']=task=number(task)
    if tag is not None:
        need(re.fullmatch(md.TAG,tag),'Проверьте тег релиза')
        body['release']=tag
    link=hint('planfixUrl')
    if link is not None:
        match=re.fullmatch(r'(https://[A-Za-z0-9.-]+/task/([1-9][0-9]{0,9}))/?(?:[?#][^\r\n]*)?',link)
        need(match and (not task or match[2]==task),'Проверьте ссылку Planfix и номер задачи')
        body['planfixUrl']=match[1]
    keywords=hint('keywords')
    if keywords is not None:
        need(isinstance(keywords,list) and len(keywords)<=20 and
             all(isinstance(k,str) and k.strip() and len(k)<=100 for k in keywords),
             'Допустимо до 20 ключевых слов по 100 символов')
        if keywords:
            body['keywords']=[md.one(k) for k in keywords]
    body['text']=md.assemble(facts,task,tag,1,platforms,inbox=True)
    return body


def receipt(client,body,result):
    key=result.get('id')
    url=result.get('url')
    if type(key) is not int or key<=0:
        raise Uncertain('Нет номера квитанции.')
    if result.get('status')=='pending' and url==f'/#inbox/{key}':
        return f'В QA Hub, ожидает привязки. {client.url}{url}'
    task=str(result.get('task'))
    tag=result.get('release')
    version,rev=result.get('version'),result.get('rev')
    if (result.get('status')!='published' or not re.fullmatch(md.TASK,task)
            or not isinstance(tag,str) or not re.fullmatch(md.TAG,tag)
            or body.get('task',task)!=task or body.get('release',tag)!=tag
            or ('planfixUrl' in body and not body['planfixUrl'].endswith('/'+task))
            or type(version) is not int or not 0<version<10**6
            or type(rev) is not int or not 0<rev<10**9 or url!=f'/reports/{task}/v{version}/r{rev}'):
        raise Uncertain('Сервис не подтвердил привязку отчёта.')
    return confirmation(client,task,version,rev,url)


def submit(payload,task=None,tag=None,platforms=None):
    body=inbox_body(payload,task,tag,platforms)
    key=uuid.uuid4().hex
    try:
        client=Client(configured_url(),connect=True)
        data=qa.inline(body).encode()
        need(len(data)<=md.LIMIT,'Объём запроса превышает 2 МиБ.')
        try:
            result=client.request(INBOX,data,headers={'Idempotency-Key':key},json_body=True)
            return receipt(client,body,result)
        except (Uncertain,HubError) as exc:
            if not uncertain(exc):
                raise
            try:
                return receipt(client,body,client.request(INBOX+'/'+key))
            except (ValueError,OSError):
                raise qa.Problem('Сервис не подтвердил приём. Сверьте QA Hub перед повтором.') from None
    except (ValueError,OSError) as exc:
        reason=exc if isinstance(exc,qa.Problem) else 'Проверьте адрес и подключение QA Hub.'
        emergency(body.get('task','QA'),body['text'],reason)


def publish(client,task,tag,rid,payload,*,single=False,retest=False,platforms=None):
    """One read/modify/write transaction, with no automatic retry of a POST."""
    need(re.fullmatch(md.TAG,tag) and re.fullmatch(md.TASK,task),'Проверьте тег и номер задачи')
    need(not (single and retest),'Точечная проверка не повышает версию')
    if single:
        rid,tasks,_=scope(client,tag,rid)
        need(task in tasks,'Задачи нет в составе релиза')
        return observations(client,rid,task,tag,tasks[task],payload,platforms)
    facts=payload.get('facts')
    requested=payload.get('etag')
    proposal=None
    version=1
    try:
        rid,tasks,_=scope(client,tag,rid)
        need(task in tasks,'Задачи нет в составе релиза')
        card=tasks[task]
        pair=report_ref(task,tag,card)
        current=None
        if pair:
            version=pair[0]
            current,stamp=exact(client,task,tag,card)
            need(card['report']['format']=='md' or retest,
                 'Проекция HTML доступна только для чтения. Для нового ретеста нужны факты.')
            need(requested==stamp,'Прочитайте текущую редакцию и сверьте её ETag до правки.')
        else:
            need(not requested,'Нужен существующий отчёт выбранного релиза')
        endpoint=f'/api/reports/{task}.md'
        try:
            latest,headers=client.document(endpoint)
        except HubError as error:
            if error.status!=404 or pair or card['otherReport'] or retest:
                raise
            conditions={'If-None-Match':'*'}
        else:
            latest_tag,last=identity(latest,task)
            current_tag=etag(headers)
            if pair and current_tag==stamp:
                need(latest==current and last==version,'Редакция изменилась во время чтения')
            else:
                need(retest and latest_tag!=tag and last>=(version if pair else 1),
                     'Последняя редакция не совпадает с выбранным релизом. Сверьте отчёт.')
            conditions={'If-Match':current_tag}
            if retest:
                version=last+1
                conditions['X-QA-Retest']='1'
        prepared=md.assemble(facts,task,tag,version,platforms)
        if current and card['report']['format']=='md':
            prepared=md.merge(current,prepared,task,tag)
        proposal=prepared
        try:
            result=client.post(endpoint,proposal,conditions)
            return report_reply(client,task,version,result,('new','revision','retest','duplicate'))
        except (Uncertain,HubError) as error:
            if not uncertain(error):
                raise
            try:
                return confirm_after_failure(client,task,tag,rid,proposal,version)
            except (ValueError,KeyError,TypeError,OSError):
                raise qa.Problem('Исход отправки не подтверждён. Сверьте QA Hub перед повтором.') from None
    except qa.Problem as error:
        if not proposal and facts and isinstance(error,(HubError,Uncertain,AccessError)):
            # A complete first report remains deliverable even if the service is down.
            if not requested and not retest:
                proposal=md.assemble(facts,task,tag,version,platforms)
        if proposal:
            emergency(task,proposal,error)
        raise


ROW = re.compile(r'- \[([ x!?\-])\] \*\*([A-Za-z0-9_.-]{1,200})\*\* (.+)')
MARKS = {'pass':'x','fail':'!','blocked':'?','skip':'-'}


def rows(text,rid,tag,tasks):
    lines = text.split('\n')
    need(lines[0]==f'# Регресс {tag}' and [s for s in lines if s.startswith('- Релиз:')]==[f'- Релиз: {rid}'],
         'План другого релиза')
    markers = [s for s in lines if s.startswith('- План:')]
    need(len(markers)==1 and re.fullmatch(r'- План: [a-f0-9]{64}',markers[0]),'Проверьте строку «План»')
    result = {}
    for i,line in enumerate(lines):
        if re.match(r'##\s+№',line):
            section = re.match(r'##\s+№\s*([0-9]+)\b',line)
            need(section and section[1] in tasks,'В плане посторонняя задача')
        if not line.startswith('- ['):
            continue
        m = ROW.fullmatch(line)
        need(m and m[3].strip() and m[2] not in result,'Некорректный или повторный пункт')
        flag,key,name = m.groups()
        prefix = re.match(r'([0-9]+)(?:-|$)',key)
        need(not prefix or prefix[1] in tasks,'ID из другой задачи в плане')
        result[key] = (flag,name,i)
    return markers[0],result


def validate_plan(base,text):
    args = base['rid'],base['tag'],base['tasks']
    marker,original = rows(base['text'],*args)
    current,entries = rows(text,*args)
    need(current==marker,'Строка «План» изменилась')
    need(all(k in entries and entries[k][1]==item[1] for k,item in original.items()),
         'Изменены ID или названия проверок')
    need(all(entry[0]==' ' for entry in entries.values()),'В плане нельзя отмечать результаты')
    need(not any(re.match(r'[0-9]+-(?:qa|pf)-',k) for k in entries.keys()-original.keys()),
         'Добавляйте только ручные пункты к плану сервера')


def fetch_plan(client,rid,tag,tasks,info,kind='plan'):
    api=f'/api/releases/{rid}/regression/'
    text,headers=client.document(api+kind+'.md')
    stamp=etag(headers)
    stale=headers.get('X-Plan-Stale')=='1' or info.get('outdated',False)
    if kind=='results':
        stale=stale or (info.get('result') or {}).get('stale',False)
        need(text.startswith('# Регресс '+tag+'\n') and f'- Релиз: {rid}' in text.split('\n'),
             'Получен результат другого релиза')
    else:
        base=dict(rid=rid,tag=tag,tasks=sorted(tasks),text=text)
        validate_plan(base,text)
    return dict(rid=rid,tag=tag,etag=stamp,stale=stale,text=text)


def compact_plan(client,rid,tag,tasks,info,item=None):
    path=f'/api/releases/{rid}/regression/plan.json'
    if item is not None:
        need(re.fullmatch(r'[A-Za-z0-9_.-]{1,200}',item),'Проверьте ID пункта')
        path+='?item='+item
    data,headers=client.request(path,metadata=True)
    need(number(data['rid'])==rid and data['tag']==tag and type(data['stale']) is bool,
         'Проверьте релиз и актуальность плана')
    stale=data['stale'] or headers.get('X-Plan-Stale')=='1' or info.get('outdated',False)
    result=[]
    seen=set()
    for row in data['items']:
        key,task=row['id'],row['task']
        need(re.fullmatch(r'[A-Za-z0-9_.-]{1,200}',key) and key not in seen and row['name'].strip(),
             'Некорректный или повторный пункт плана')
        seen.add(key)
        source=re.match(r'^([0-9]+)-(?:qa|pf)-',key)
        need((task is None or str(task) in tasks) and (not source or source[1]==str(task)),
             'В плане посторонняя задача')
        result.append(fields(row,'id task name detail' if item else 'id task name'))
    if item is not None:
        need(seen=={item} and isinstance(result[0].get('detail'),str),'Получен другой пункт плана')
    return dict(rid=rid,tag=tag,etag=etag(headers),stale=stale,items=result)


def run_entries(base,items):
    need(isinstance(items,list) and items,'Нужны фактические результаты')
    expected={row['id'] for row in base['items']}
    observed={}
    for item in items:
        key=item['id']
        need(key in expected and key not in observed,'Посторонний или повторный пункт')
        need(item.get('status') in MARKS and isinstance(item.get('note'),str) and item['note'].strip(),
             'Нужны статус и комментарий по каждому ID')
        observed[key]=dict(id=key,status=item['status'],note=md.one(item['note']))
    need(observed.keys()==expected,'Остались незавершённые проверки')
    need(any(row['status']!='skip' for row in observed.values()),'Все пункты пропущены')
    return list(observed.values())


def confirm_run(client,rid,tag,info,base,entries):
    """Read back one uncertain write. Never re-submit or apply observations to a changed plan."""
    _,tasks,fresh=scope(client,tag,rid)
    current=fresh.get('result') or {}
    previous=info.get('result') or {}
    need(current.get('rev')==previous.get('rev',0)+1 and not current.get('stale'),'Редакция не подтверждена')
    plan=fetch_plan(client,rid,tag,tasks,fresh)
    need(not plan['stale'] and plan['etag']!=base['etag'],'План не подтверждён')
    lines=plan['text'].split('\n')
    _,original=rows(plan['text'],rid,tag,tasks)
    need({key:v[1] for key,v in original.items()}=={r['id']:r['name'] for r in base['items']},'План изменился')
    for entry in entries:
        key=entry['id']
        _,name,index=original[key]
        lines[index]=f"- [{MARKS[entry['status']]}] **{key}** {name}\n  > {entry['note']}"
    check=fetch_plan(client,rid,tag,tasks,fresh,'results')
    need(not check['stale'] and check['text']=='\n'.join(lines),'Другой результат')


def regression(client,cmd,rid,tag,tasks,info,payload,*,item=None,full=False):
    kind=cmd if cmd in ('generated','results') else 'plan'
    if full or cmd in ('publish-plan','generated','results'):
        base=fetch_plan(client,rid,tag,tasks,info,kind)
    else:
        base=compact_plan(client,rid,tag,tasks,info,item)
    if cmd in ('generated','results') and not full:
        _,entries=rows(base.pop('text'),rid,tag,tasks)
        base['items']=[dict(id=key,name=name,mark=flag) for key,(flag,name,_) in entries.items()]
    if cmd in ('plan','results','generated'):
        return base
    if cmd=='start':
        need(not base['stale'],'Сверьте и сохраните новый план перед прогоном')
        need(base['items'],'В плане отсутствуют проверки')
        return base
    need(payload.get('etag')==base['etag'],'План изменился. Сверьте новый документ без переноса отметок.')
    plan=cmd=='publish-plan'
    api=f'/api/releases/{rid}/regression/'
    if plan:
        need(not base['stale'] or payload.get('reviewed') is True,'Сначала сверьте новый план')
        base['tasks']=sorted(tasks)
        text=md.decode(payload['text'].encode())
        validate_plan(base,text)
    else:
        need(not base['stale'],'План устарел. Требуется сверка и сохранение плана.')
        entries=run_entries(base,payload.get('entries'))
    try:
        if plan:
            result=client.post(api+'plan.md',text,{'If-Match':base['etag']})
        else:
            result=client.post_json(api+'results.json',dict(tag=tag,entries=entries),base['etag'])
        if type(result.get('rev')) is not int or result['rev']<=0:
            raise Uncertain('Нет подтверждения сохранения.')
        return dict(rev=number(result['rev']))
    except (Uncertain,HubError) as err:
        if not uncertain(err):
            raise
        try:
            if plan:
                check,headers=client.document(api+'plan.md')
                normalized=lambda s:re.sub(r'^- План: [a-f0-9]{64}$','- План:',s,flags=re.M)
                need(etag(headers)!=base['etag'] and normalized(check)==normalized(text),'План не подтверждён')
            else:
                confirm_run(client,rid,tag,info,base,entries)
            return dict(confirmed=True)
        except (ValueError,KeyError,TypeError,OSError):
            raise qa.Problem('Сверьте состояние регресса. Отправка не подтверждена.') from None


def input_data():
    need(not sys.stdin.isatty(),'Передайте данные из памяти через стандартный ввод')
    raw=sys.stdin.buffer.read(md.LIMIT*4+1)
    need(len(raw)<=md.LIMIT*4,'Слишком большой ввод')
    data=json.loads(raw.decode('utf-8-sig'))
    need(isinstance(data,dict),'Ожидается объект JSON')
    return data


def main(argv):
    parser=argparse.ArgumentParser(prog='qa.py hub',description='QA Hub. Запись только с разрешения, JSON через stdin.')
    commands=parser.add_subparsers(dest='cmd',required=True)
    commands.add_parser('pair',aliases=['setup'],help='Подключить устройство через браузер за три минуты')
    commands.add_parser('releases',help='ID и точные теги релизов')
    write={'publish','update-bug','publish-plan','publish-results'}
    for command in ['scope','get','publish','update-bug','plan','generated','start','results','publish-plan','publish-results']:
        sub=commands.add_parser(command)
        if command=='get':
            mode=sub.add_mutually_exclusive_group(required=True)
            mode.add_argument('--latest',action='store_true',help='Общий последний отчёт только для чтения')
            mode.add_argument('--release',metavar='TAG')
        else:
            sub.add_argument('--release',required=command!='publish',metavar='TAG')
        sub.add_argument('--rid')
        if command in ('get','publish','update-bug'):
            sub.add_argument('--task',required=command!='publish')
        if command in ('get','plan','generated','results'):
            view=sub.add_mutually_exclusive_group()
            view.add_argument('--full',action='store_true',help='Явно прочитать весь Markdown')
            if command=='get':
                view.add_argument('--bug',metavar='ID',help='Только выбранный баг и связанный критерий')
            if command=='plan':
                view.add_argument('--item',metavar='ID',help='Только выбранный пункт и шаги')
        if command in write:
            sub.add_argument('--approve',action='store_true',help='Пользователь явно разрешил эту запись')
        if command in ('publish','update-bug'):
            sub.add_argument('--platforms')
            sub.add_argument('--no-planfix',action='store_true',help=argparse.SUPPRESS)
        if command=='publish':
            sub.add_argument('--exact',action='store_true',help='Явная работа с заданной задачей и релизом')
            sub.add_argument('--new-retest',action='store_true',help='Явный запрос нового полного ретеста с повышением версии')
    args=parser.parse_args(argv)
    if args.cmd in ('pair','setup'):
        return connect_device(Client(configured_url()))
    data=None
    if args.cmd in write:
        need(args.approve,'Без разрешения пользователя документ не создаётся и не отправляется.')
        data=input_data()
    if args.cmd=='publish':
        if not (args.exact or args.new_retest or args.rid or 'etag' in data):
            print(submit(data,args.task,args.release,qa.platform_scope(args.platforms)))
            return
        need(args.task and args.release,'Для явной правки нужны задача и релиз.')
    if args.cmd in ('get','publish','update-bug'):
        number(args.task)
    try:
        client=Client(configured_url(),connect=True)
    except (OSError,ValueError):
        if args.cmd=='publish' and not args.new_retest and not data.get('etag'):
            doc=md.assemble(data['facts'],args.task,args.release,1,qa.platform_scope(args.platforms))
            emergency(args.task,doc,'Адрес QA Hub не настроен или недоступен.')
        raise qa.Problem('Адрес QA Hub не настроен или недоступен.') from None
    if args.cmd in ('publish','update-bug'):
        print(publish(client,args.task,args.release,args.rid,data,single=args.cmd=='update-bug',
                      retest=getattr(args,'new_retest',False),platforms=qa.platform_scope(args.platforms)))
        return
    if args.cmd=='releases':
        result=dict(releases=[dict(id=k,tag=v) for k,v in releases(client)])
    elif args.cmd=='get' and args.latest:
        need(args.full and not args.rid,'Для общей последней редакции укажите --latest --full')
        result=get_report(client,args.task,None,None)
    else:
        rid,tasks,info=scope(client,args.release,args.rid)
        if args.cmd=='scope':
            for key,card in tasks.items():
                report_ref(key,args.release,card)
            result=dict(id=rid,tag=args.release,tasks=list(tasks.values()),regression=info)
        elif args.cmd=='get':
            need(args.task in tasks,'Задача отсутствует в выбранном релизе')
            if args.full:
                result=get_report(client,args.task,args.release,tasks[args.task])
            else:
                result=brief(client,rid,args.task,args.release,tasks[args.task],args.bug)
        else:
            result=regression(client,args.cmd,rid,args.release,tasks,info,data,
                              item=getattr(args,'item',None),full=getattr(args,'full',False))
    print(qa.inline(result))
