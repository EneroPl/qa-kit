"""Explicit QA Hub operations. No network activity from local QA commands."""
import argparse
import getpass
import hashlib
import http.cookiejar
import http.client
import json
import os
from pathlib import Path
import re
import sys
import warnings
import urllib.error
import urllib.parse
import urllib.request

import mdreport as md
import qa

need = qa.need
ERRORS = {
    401: 'Сеанс отсутствует или истёк. Войдите в QA Hub снова.',
    403: 'Нет прав на действие или правку этой редакции.',
    404: 'Документ или релиз не найден.',
    409: 'Конфликт. Получите свежий документ и сверьте изменения вручную.',
    413: 'Документ превышает 2 МиБ.',
    415: 'Сервер ожидает текст Markdown в UTF-8.',
    422: 'Проверьте поля документа и полноту результата.',
}


class HubError(ValueError):
    def __init__(self, status):
        self.status = status
        super().__init__(f'QA Hub HTTP {status}. '+ERRORS.get(status,'Запрос отклонён.'))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def number(value, digits=10):
    need(re.fullmatch(r'[1-9][0-9]{0,'+str(digits-1)+'}',str(value)), 'Некорректный ID или версия')
    return str(value)


def origin(url):
    parts = urllib.parse.urlsplit(url)
    need(parts.hostname and parts.path in ('','/') and not parts.query and not parts.fragment
         and not parts.username and not parts.password and re.fullmatch(r'[A-Za-z0-9.-]+(:[0-9]+)?',parts.netloc)
         and (parts.scheme=='https' or (parts.scheme=='http' and parts.hostname in ('localhost','127.0.0.1'))),
         'Укажите HTTPS-адрес сервиса без пути в QA_HUB_URL')
    parts.port  # Validate the port before reading any credentials.
    return parts.scheme+'://'+parts.netloc


def configured_url():
    if os.environ.get('QA_HUB_URL'):
        return os.environ['QA_HUB_URL']
    # A workspace cannot decide where a session supplied by the user is sent.
    need(not os.environ.get('QA_HUB_SESSION'),'Для сеанса укажите QA_HUB_URL в том же окружении')
    local = qa.ROOT/'.qa-kit'/'hub-url'
    return qa.text(local).strip() if local.is_file() else ''


class Client:
    def __init__(self, url):
        self.url = origin(url)
        self.jar = http.cookiejar.CookieJar()
        self.http = urllib.request.build_opener(NoRedirect(),urllib.request.HTTPCookieProcessor(self.jar))
        self.headers = {'X-QA':'1','Origin':self.url}
        self.key = digest(self.url)[:16]

    def login(self):
        token = os.environ.get('QA_HUB_SESSION')
        if token:
            need(self.url.startswith('https://') and re.fullmatch(r'[A-Za-z0-9_-]{16,256}',token),
                 'Проверьте защищённый сеанс и адрес QA Hub')
            self.headers['Cookie'] = '__Host-ygqa='+token
            return
        need(sys.stdin.isatty(),'Нужен пользовательский сеанс QA Hub. Войдите в интерактивном терминале.')
        print('QA Hub',self.url,file=sys.stderr)
        user = input('Логин QA Hub > ')
        with warnings.catch_warnings():
            warnings.simplefilter('error',getpass.GetPassWarning)
            try:
                secret = getpass.getpass('Пароль QA Hub > ')
            except (getpass.GetPassWarning,EOFError):
                raise ValueError('Нужен терминал с защищённым вводом') from None
        self.request('/api/login',json.dumps(dict(login=user,password=secret)).encode(),login=True)
        need(len(self.jar)>0, 'QA Hub не вернул сеанс')

    def request(self, path, data=None, *, login=False, headers=None, document=False):
        hdr = {**self.headers,**(headers or {})}
        if data is not None:
            need(0<len(data)<=md.LIMIT,'Нужен непустой документ до 2 МиБ')
            hdr['Content-Type'] = 'application/json' if login else 'text/markdown; charset=utf-8'
        req = urllib.request.Request(self.url+path,data,headers=hdr)
        try:
            with self.http.open(req,timeout=35) as response:
                typ = response.headers.get_content_type()
                limit = md.LIMIT if document else 32*1024*1024
                raw = response.read(limit+1)
                need(len(raw)<=limit,'Слишком большой ответ QA Hub')
                if document:
                    need(typ=='text/markdown','Ожидался Markdown. Проверьте адрес API и сеанс.')
                    return md.decode(raw),response.headers
                need(typ=='application/json','Ожидался JSON. Проверьте адрес API и сеанс.')
                payload = json.loads(raw)
                need(isinstance(payload,dict),'Некорректный ответ QA Hub')
                return payload
        except urllib.error.HTTPError as error:
            error.close()
            raise HubError(error.code) from None
        except (OSError,http.client.HTTPException):
            raise ValueError('Ошибка соединения с QA Hub. Проверьте адрес, TLS и сеть. Перед повтором сверьте сервер.') from None

    def document(self,path):
        return self.request(path,document=True)

    def post(self,path,text,headers=None):
        return self.request(path,text.encode(),headers=headers)


def releases(client):
    result = client.request('/api/me')
    return [(number(r['id']),r['tag']) for r in result['releases']]


def board(client,tag,rid=None):
    need(re.fullmatch(md.TAG,tag),'Нужен точный тег релиза')
    chosen = [k for k,name in releases(client) if tag==name and (rid is None or k==rid)]
    need(len(chosen)==1,'Тег не найден или неоднозначен. Проверьте --release и --rid.')
    rid = chosen[0]
    data = client.request('/api/board/'+rid)
    need(number(data['id'])==rid and data['tag']==tag,'Доска другого релиза')
    tasks = {number(t['id']):t for t in data['tasks']}
    need(len(tasks)==len(data['tasks']),'Дубли задач на доске')
    return rid,tasks,data.get('regression',{})


def identity(text, task, tag=None, version=None):
    # HTML projections may lack valid check sections. Read them only, never POST as a new report.
    top = text.split('\n## ',1)[0]
    def get(label):
        values = re.findall(r'^- '+label+r': (.+)$',top,re.M)
        need(len(values)==1,'Неоднозначное поле '+label)
        return values[0]
    need(text.startswith('# QA · ') and get('Задача')==task,'Получен отчёт другой задачи')
    release = get('Релиз')
    need(tag is None or release==tag,'Получен отчёт другого релиза')
    found = int(number(get('Версия'),6))
    need(version is None or version==found,'Версия отчёта отличается от доски')
    return release,found


def report_ref(task,tag,card):
    ref = card['report']
    if not ref:
        return None
    need(str(ref.get('task',task))==task and ref.get('release',tag)==tag,
         'Задача или точный тег в отчёте доски не совпадают')
    return int(number(ref['version'],6)),int(number(ref['rev'],9))


def exact(client,task,tag,card):
    pair = report_ref(task,tag,card)
    need(pair,'Для этой задачи в выбранном релизе нет отчёта')
    version,rev = pair
    text,_ = client.document(f'/api/reports/{task}/v{version}/r{rev}.md')
    identity(text,task,tag,version)
    return text,version,rev


def snapshots(client,task):
    return qa.source(task).parent/'hub'/client.key


def remember(client,task,tag,text,version,rev):
    folder = snapshots(client,task)
    file = folder/(digest(text)+'.json')
    qa.save(file,dict(task=task,tag=tag,version=version,rev=rev,markdown=text))
    qa.save(folder/(digest(tag)+'.json'),dict(version=version,rev=rev,sha=digest(text)))
    return file


def get_report(client,task,tag,card,adopt):
    if card is None:
        text,_ = client.document(f'/api/reports/{task}.md')
        tag,version = identity(text,task)
        file = snapshots(client,task)/('latest-'+digest(text)+'.json')
        qa.save(file,dict(task=task,tag=tag,version=version,markdown=text))
        print(file)
        return
    text,version,rev = exact(client,task,tag,card)
    print(remember(client,task,tag,text,version,rev))
    if adopt:
        need(card['report'].get('format')=='md','Проекция HTML доступна только для чтения')
        md.parse(text,task,tag,version)
        data = qa.load(task) if qa.source(task).exists() else {'task':task,'title':text.split('\n',1)[0][7:]}
        need(not data.get('release') or data['release']==tag,'Проверьте локальный релиз')
        path = md.path_for(data)
        need(not path.exists(),'Рабочий Markdown уже есть. Сверьте его с загруженным снимком.')
        md.commit(path,None,text)


def publish(client,task,tag,card,retest):
    data = qa.load(task) if qa.source(task).exists() else None
    if data:
        need(data.get('release')==tag,'Локальная задача относится к другому релизу')
    path = md.path_for(data or {'task':task,'title':''})
    raw = path.read_bytes()
    text = md.decode(raw)
    meta,_ = md.parse(text,task,tag)
    version = int(meta['Версия'])
    reference = report_ref(task,tag,card)
    remote = None
    if reference:
        remote,v,r = exact(client,task,tag,card)
        saved = snapshots(client,task)/(digest(tag)+'.json')
        if text!=remote:
            need(saved.exists() and qa.read(saved)==dict(version=v,rev=r,sha=digest(remote)),
                 'Сначала получите точную редакцию через hub get и сверьте изменения.')
        need(version==v,'Локальная версия расходится с выбранным релизом')
    endpoint = f'/api/reports/{task}.md'
    try:
        latest,_ = client.document(endpoint)
    except HubError as err:
        if err.status!=404 or reference or card.get('otherReport'):
            raise
        latest = None
    if latest is not None:
        latest_tag,last = identity(latest,task)
        if latest_tag==tag:
            need(reference and latest==remote,'Серверная редакция изменилась. Повторите hub get и сверьте данные.')
        else:
            need(retest,'Глобальный отчёт относится к другому релизу. Правка этой версии запрещена.')
    else:
        need(not retest and not reference,'Для нового ретеста нужен предыдущий отчёт')
    outgoing = text
    if retest:
        need(last<999999 and text!=remote,'Для новой версии нужны результаты нового прогона')
        version = last+1
        outgoing = re.sub(r'^- Версия: [0-9]+$',f'- Версия: {version}',text,count=1,flags=re.M)
        md.parse(outgoing,task,tag,version)
    need(path.read_bytes()==raw,'Локальный документ изменён во время сверки')
    response = client.post(endpoint,outgoing,{'X-QA-Retest':'1'} if retest else {})
    action = response['action']
    need(action in ('duplicate','new','revision','retest'),'Неизвестный результат публикации')
    number(response['id'])
    if action!='duplicate':
        rev = int(number(response['rev'],9))
        need(str(response['version'])==str(version),'Сверьте опубликованную версию')
        remember(client,task,tag,outgoing,version,rev)
        if retest:
            if data and data.get('markdownHash')==digest(text):
                data['markdownHash'] = digest(outgoing)
            md.commit(path,raw,outgoing,data)
    elif remote==text and not retest:
        remember(client,task,tag,text,*reference)
    print(qa.inline(dict(action=action,id=response['id'],version=version)))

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


def validate_run(base,text, *, plan=False, complete=False):
    args = base['rid'],base['tag'],base['tasks']
    marker,original = rows(base['text'],*args)
    current,entries = rows(text,*args)
    need(current==marker,'Строка «План» изменилась')
    need(all(k in entries and entries[k][1]==item[1] for k,item in original.items()),
         'Изменены ID или названия проверок')
    flags = [entry[0] for entry in entries.values()]
    if plan:
        need(all(f==' ' for f in flags),'В плане нельзя отмечать результаты')
        need(not any(re.match(r'[0-9]+-(?:qa|pf)-',k) for k in entries.keys()-original.keys()),
             'Добавляйте только ручные пункты к плану сервера')
    else:
        need(entries.keys()==original.keys(),'В результате посторонние пункты')
        if complete:
            need(flags and ' ' not in flags and any(f!='-' for f in flags),
                 'Пустой, незавершённый или полностью пропущенный прогон')
    return entries


def directory(client,rid):
    return qa.BANK/'hub'/client.key/rid


def store_once(path,text):
    if not path.exists():
        md.replace(path,None,text.encode())


def check_scope(client,tag,tasks,entries):
    """Only inspect QA reports actually referenced by the plan, once per task."""
    loaded = {}
    for key in entries:
        row = re.fullmatch(r'([0-9]+)-qa-([0-9]+)-([1-9][0-9]*)',key)
        if not row:
            continue
        tid,report_id,index = row.groups()
        card = tasks[tid]
        ref = card['report']
        need(ref and str(ref.get('id',report_id))==report_id,'План ссылается на другой отчёт')
        if tid not in loaded:
            text,version,_ = exact(client,tid,tag,card)
            if ref.get('format')=='md':
                _,parts = md.parse(text,tid,tag,version)
                checks = [k for k,(kind,_,_) in parts.items() if kind=='Проверка']
                side = {v.get('Проверка') for kind,v,_ in parts.values() if kind in ('Техническое','Попутно')}
                direct = {v.get('Проверка') for kind,v,_ in parts.values() if kind=='Баг'}
                loaded[tid] = {str(i) for i,k in enumerate(checks,1) if k not in side-direct}
            else:
                loaded[tid] = None
        need(loaded[tid] is None or index in loaded[tid],'В плане посторонняя проверка или замечание')


def fetch_plan(client,rid,tag,tasks,info,start=False):
    api = f'/api/releases/{rid}/regression/'
    text,headers = client.document(api+'plan.md')
    etag = headers.get('ETag','')
    need(re.fullmatch(r'"[^"\r\n]+"',etag),'QA Hub не вернул ETag плана')
    stale = headers.get('X-Plan-Stale')=='1' or info.get('outdated',False)
    root = directory(client,rid)/digest(etag)
    if stale:
        store_once(root/'outdated.md',text)
        text,fresh = client.document(api+'generated.md')
        need(fresh.get('ETag',etag)==etag,'План изменился во время сверки. Получите его заново.')
        store_once(root/'generated.md',text)
    base = dict(rid=rid,tag=tag,etag=etag,text=text,tasks=sorted(tasks),stale=stale)
    entries = validate_run(base,text,plan=True)
    check_scope(client,tag,tasks,entries)
    state = root/'base.json'
    if state.exists():
        need(qa.read(state)==base,'Снимок плана изменился. Сверьте данные вручную.')
    else:
        qa.save(state,base)
    store_once(root/'plan.md',text)
    if stale:
        print('Исходные данные изменились. Сверьте outdated.md и generated.md в',root,file=sys.stderr)
    if start:
        need(not stale,'Сверьте и сохраните актуальный план перед прогоном')
        need(entries and all(t['treeLoaded'] for t in tasks.values()),'Нет пунктов или загружены не все задачи')
        need(md.decode((root/'plan.md').read_bytes())==text,'В плане есть неопубликованные правки')
        store_once(root/'results.md',text)
    return root,base


def mark(path,key,status,note):
    need(path.name=='results.md' and not path.is_symlink(),'Нужен рабочий results.md')
    base = qa.read(path.parent/'base.json')
    need(not base['stale'],'План устарел')
    original = path.read_bytes()
    text = md.decode(original)
    entries = validate_run(base,text)
    need(key in entries and note.strip(),'Нужен ID из плана и комментарий')
    _,name,index = entries[key]
    lines = text.split('\n')
    lines[index] = f'- [{MARKS[status]}] **{key}** {name}'
    lines.insert(index+1,'  > '+md.one(note))
    updated = '\n'.join(lines)
    validate_run(base,updated)
    md.replace(path,original,updated.encode())
    print(path)


def regression(client,cmd,rid,tag,tasks,info,file):
    api = f'/api/releases/{rid}/regression/'
    if cmd=='results':
        text,headers = client.document(api+'results.md')
        stale = headers.get('X-Plan-Stale')=='1' or (info.get('result') or {}).get('stale')
        # Historical results may include tasks no longer on the board. Never use them as input.
        need(text.startswith('# Регресс '+tag+'\n') and f'- Релиз: {rid}' in text.split('\n'),
             'Получен результат другого релиза')
        target = directory(client,rid)/('published-'+digest(text)+'.md')
        store_once(target,text)
        print(target,'устарел' if stale else '')
        return
    root,base = fetch_plan(client,rid,tag,tasks,info,cmd=='start')
    if cmd in ('start','plan'):
        print(root/('results.md' if cmd=='start' else 'plan.md'))
        return
    plan = cmd=='publish-plan'
    expected = root/('plan.md' if plan else 'results.md')
    need(file.resolve()==expected.resolve() and not file.is_symlink(),
         f'План или данные изменились. Сверьте новый план в {root}. Локальные результаты сохранены.')
    if not plan:
        need(not base['stale'] and all(t['treeLoaded'] for t in tasks.values()),'Сверьте актуальность плана и состав задач')
    text = md.decode(file.read_bytes())
    validate_run(base,text,plan=plan,complete=not plan)
    try:
        response = client.post(api+expected.name,text,{'If-Match':base['etag']})
    except HubError as error:
        if error.status==409:
            rid,tasks,info = board(client,tag,rid)
            fresh,_ = fetch_plan(client,rid,tag,tasks,info)
            print('Сверьте текущий план в',fresh,file=sys.stderr)
        raise
    print('Сохранена редакция',number(response['rev']))
    if plan:
        rid,tasks,info = board(client,tag,rid)
        fresh,_ = fetch_plan(client,rid,tag,tasks,info)
        print(fresh/'plan.md')


def main(argv):
    parser = argparse.ArgumentParser(prog='qa.py hub',description='Явные операции QA Hub. Адрес задаёт QA_HUB_URL.')
    commands = parser.add_subparsers(dest='cmd',required=True)
    commands.add_parser('me',help='ID и теги доступных релизов')
    for command in ['board','get','publish','plan','start','publish-plan','publish-results','results']:
        sub = commands.add_parser(command)
        if command=='get':
            mode = sub.add_mutually_exclusive_group(required=True)
            mode.add_argument('--latest',action='store_true',help='Общий последний отчёт только для чтения')
            mode.add_argument('--release',metavar='TAG')
            sub.add_argument('--adopt',action='store_true',help='Сохранить как первый рабочий Markdown')
        else:
            sub.add_argument('--release',required=True,metavar='TAG')
        sub.add_argument('--rid',help='ID для выбора среди одинаковых тегов')
        if command in ('get','publish'):
            sub.add_argument('--task',required=True)
        if command=='publish':
            sub.add_argument('--new-retest',action='store_true',help='Только по запросу повысить версию полного ретеста')
        if command in ('publish-plan','publish-results'):
            sub.add_argument('--file',type=Path,required=True)
    sub = commands.add_parser('mark',help='Локальная запись результата без сети')
    sub.add_argument('--file',type=Path,required=True)
    sub.add_argument('--item',required=True)
    sub.add_argument('--status',choices=MARKS,required=True)
    sub.add_argument('--note',required=True)
    args = parser.parse_args(argv)
    if args.cmd=='mark':
        return mark(args.file,args.item,args.status,args.note)
    if args.cmd in ('publish','get'):
        number(args.task)
    if args.cmd=='get' and args.latest:
        need(not args.rid and not args.adopt,'Для выбора релиза и сохранения нужен --release')
    client = Client(configured_url())
    client.login()
    if args.cmd=='me':
        print(qa.inline([dict(id=k,tag=v) for k,v in releases(client)]))
        return
    if args.cmd=='get' and args.latest:
        return get_report(client,args.task,None,None,False)
    rid,tasks,info = board(client,args.release,args.rid)
    if args.cmd=='board':
        print(qa.inline(dict(id=rid,tag=args.release,tasks={k:report_ref(k,args.release,v) for k,v in tasks.items()})))
    elif args.cmd in ('get','publish'):
        need(args.task in tasks,'Задача отсутствует в выбранном релизе')
        if args.cmd=='get':
            get_report(client,args.task,args.release,tasks[args.task],args.adopt)
        else:
            publish(client,args.task,args.release,tasks[args.task],args.new_retest)
    else:
        regression(client,args.cmd,rid,args.release,tasks,info,getattr(args,'file',None))
