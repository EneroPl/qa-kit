"""Pure Markdown contract and in-memory report assembly."""
import base64
from datetime import date
import hashlib
import re
import qa

LIMIT = 2 * 1024 * 1024
MEDIA_LIMIT = 32 * 1024 * 1024
FORMATS = {'image/png':'png','image/jpeg':'jpg','image/webp':'webp','image/gif':'gif',
           'video/mp4':'mp4','video/webm':'webm'}
MEDIA_LINK = re.compile(r'(!?)\[([^\[\]\r\n]{1,140})\]\(([^()\s]+)\)')
TASK = r'[1-9][0-9]{0,9}'
TAG = r'v[0-9]{1,6}(?:\.[0-9]{1,6}){1,3}(?:[-+][\w.-]{1,32})?'
KEY = r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}'
PART = re.compile(rf'## (Проверка|Баг|Попутно|Техническое) ({KEY}) · (.+)')
ALLOWED = {
    'QA': {'Задача','Версия','Релиз','Дата','Вердикт','Вывод','Ветка','Frontend','Backend'},
    'Проверка': {'Роль','Условия','Шаги','Ожидание','Платформы','Смоук'},
    'issue': {'Описание','Проверка','Приоритет','Важность','Платформы','Окружение','Шаги',
              'Ожидаемый результат','Фактический результат','Воспроизведение','Медиа'},
}
MULTI = {'Условия','Шаги','Ожидание','Описание','Вывод','Окружение','Ожидаемый результат',
         'Фактический результат','Воспроизведение','Медиа'}
STATES = {'pass','fail','partial','na','unknown','note','blocked','skip'}
need = qa.need


def identify(data):
    need(isinstance(data,bytes) and 0<len(data)<=MEDIA_LIMIT,'Вложение должно занимать от 1 байта до 32 МиБ.')
    if data.startswith(b'\x89PNG\r\n\x1a\n') and data[12:16]==b'IHDR':
        return 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data.startswith(b'RIFF') and data[8:12]==b'WEBP':
        return 'image/webp'
    if data.startswith((b'GIF87a',b'GIF89a')):
        return 'image/gif'
    if data[4:8]==b'ftyp' and data[8:12] in (b'isom',b'iso2',b'mp41',b'mp42',b'avc1',b'M4V ',b'dash',b'iso5',b'iso6'):
        return 'video/mp4'
    if data.startswith(b'\x1aE\xdf\xa3') and b'webm' in data[:128]:
        return 'video/webm'
    raise qa.Problem('Проверьте формат вложения. Поддерживаются PNG, JPEG, WebP, GIF, MP4 и WebM.')


def media_url(data,mime):
    return '/api/media/'+hashlib.sha256(data).hexdigest()+'.'+FORMATS[mime]


def valid_url(url,mime):
    return (mime in FORMATS and isinstance(url,str)
            and re.fullmatch(r'/api/media/[0-9a-f]{64}\.'+FORMATS[mime],url))


def media_items(record):
    need(isinstance(record,dict) and all(isinstance(record.get(k,[]),list) for k in ('media','attachments')),
         'Медиа передаются списком вложений конкретного бага.')
    need(not (record.get('media') and record.get('attachments')),'Укажите один список медиа на баг.')
    items=record.get('media') or record.get('attachments',[])
    need(len(items)<=8,'Допустимо до восьми вложений на баг.')
    return items


def label_ok(label):
    return (isinstance(label,str) and label.strip() and len(label)<=140
            and label.isprintable() and not re.search(r'[\[\]<>\\]|://|data:',label,re.I))


def inline_url(raw,mime):
    need(4*((len(raw)+2)//3)<LIMIT,'Для такого вложения отключите inline и используйте загрузку в QA Hub.')
    return 'data:'+mime+';base64,'+base64.b64encode(raw).decode('ascii')


def media_lines(record,uploads):
    lines=[]
    for item in media_items(record):
        need(isinstance(item,dict) and set(item)<={'label','data','mime','inline'} and label_ok(item.get('label')),
             'Нужны подпись и байты вложения. Пути, URL и разметка не принимаются.')
        raw=item.get('data')
        mime=identify(raw)
        need(item.get('mime',mime)==mime and type(item.get('inline',False)) is bool,
             'Проверьте тип файла и параметр inline.')
        if item.get('inline'):
            url=inline_url(raw,mime)
        else:
            need(uploads is not None,'Для вложений нужна отправка через QA Hub.')
            url=media_url(raw,mime)
            uploads[url]=(mime,raw)
        prefix='!' if mime.startswith('image/') else ''
        lines.append(f"{prefix}[{item['label']}]({url})")
    return lines


def check_media(value):
    lines=value.splitlines()
    need(len(lines)<=8,'Вместе с прежними материалами допускается до восьми вложений на баг.')
    for line in lines:
        match=MEDIA_LINK.fullmatch(line)
        need(match and label_ok(match[2]),'Некорректная строка медиа.')
        url=match[3]
        if url.startswith('data:'):
            mime,sep,encoded=url[5:].partition(';base64,')
            need(sep and mime in FORMATS and len(encoded)<LIMIT,'Неверный формат встроенного вложения.')
            try:
                data=base64.b64decode(encoded,validate=True)
            except ValueError:
                raise qa.Problem('Повреждено встроенное вложение.') from None
            need(identify(data)==mime,'Неверный тип встроенного вложения.')
        else:
            mime=next((key for key in FORMATS if valid_url(url,key)),None)
        need(mime and bool(match[1])==mime.startswith('image/'),'Проверьте тип и адрес медиа QA Hub.')


def display(text):
    """Hide inline bytes in CLI output. Original documents stay intact for edits."""
    return re.sub(r'data:[^()\s]*?;base64,[^()\s]+','[вложение скрыто]',text,flags=re.I)


def backup_media(text,uploads,confirmed):
    """Prefer self-contained evidence. Never leave a fabricated link after a failed upload."""
    remaining=LIMIT-len(text.encode())
    lines=text.split('\n')
    missing=set()
    temporary=set()
    embedded=0
    key=None
    for i,line in enumerate(lines):
        section=PART.fullmatch(line)
        if section:
            key=section[2]
        if not line.startswith('- Медиа: '):
            continue
        end=i+1
        while end<len(lines) and lines[end].startswith('  '):
            end+=1
        saved=[]
        for value in [line[len('- Медиа: '):],*(s[2:] for s in lines[i+1:end])]:
            match=MEDIA_LINK.fullmatch(value)
            if match and match[3] in uploads:
                url=match[3]
                mime,raw=uploads[url]
                delta=len('data:;base64,')+len(mime)+4*((len(raw)+2)//3)-len(url)
                if delta<=remaining:
                    value=value[:match.start(3)]+inline_url(raw,mime)+')'
                    remaining-=delta
                    embedded+=1
                elif url in confirmed:
                    temporary.add(key)
                else:
                    missing.add(key)
                    continue
            saved.append(value)
        lines[i:end]=field('Медиа','\n'.join(saved))+['']*(end-i-len(saved))
    notice=[f'Встроено вложений в резервный Markdown — {embedded}.']
    if missing:
        notice.append('Не удалось приложить крупные материалы для '+', '.join(sorted(missing))+'. Потребуются оригиналы.')
    if temporary:
        notice.append('Для '+', '.join(sorted(temporary))+' остались ссылки на загрузки. Без привязки они удаляются через сутки.')
    return '\n'.join(lines),' '.join(notice)


def decode(raw):
    text = raw.decode('utf-8-sig').replace('\r\n','\n').replace('\r','\n')
    need(text.strip() and not re.search(r'[\x00-\x08\x0b-\x1f\x7f]',text),
         'Пустой Markdown или недопустимые управляющие символы')
    return text


def parse(text, task, tag=None, version=None, *, inbox=False):
    """Check the Markdown contract, allowing missing routing hints only in inbox."""
    lines = text.split('\n')
    need(lines[0].startswith('# QA · ') and 0 < len(lines[0][7:].strip()) <= 500,
         'Проверьте название отчёта')
    meta, sections, field = {}, {}, None
    values, kind = meta, 'QA'
    for index, line in enumerate(lines[1:], 1):
        if not line.strip():
            continue
        match = PART.fullmatch(line)
        if match:
            kind, key, name = match.groups()
            need(key not in sections and name.strip(), 'Повтор ID или пустой заголовок')
            values, field = {}, None
            sections[key] = (kind, values, index)
        elif line.startswith('  ') and field in MULTI:
            values[field] += '\n' + line.strip()
        else:
            match = re.fullmatch(r'- ([^:]+): (.+)',line)
            need(match and match[1] in ALLOWED.get(kind, ALLOWED['issue'])
                 and match[1] not in values and match[2].strip(), f'Проверьте строку Markdown {index+1}')
            field = match[1]
            values[field] = match[2].strip()
    need((task is None and inbox or task and re.fullmatch(TASK,task)) and meta.get('Задача')==task,
         'В отчёте другая задача')
    if tag is not None or inbox:
        need((tag is None or re.fullmatch(TAG,tag)) and meta.get('Релиз')==tag,'Проверьте точный тег релиза')
    need(re.fullmatch(r'[1-9][0-9]{0,5}',meta.get('Версия','')), 'Нужна версия от 1 до 999999')
    need(version is None or int(meta['Версия']) == version, 'Версия не совпадает с доской')
    need(meta.get('Вердикт') in ('ok','fix','other'), 'Проверьте вердикт QA')
    need(date.fromisoformat(meta['Дата']).isoformat() == meta['Дата'], 'Проверьте дату')
    checks = {k for k,(kind,_,_) in sections.items() if kind == 'Проверка'}
    need(checks, 'Для Markdown нужна хотя бы одна подтверждённая проверка')
    for key, (kind, v, _) in sections.items():
        if kind == 'Проверка':
            need({'Шаги','Ожидание','Платформы'} <= v.keys() and v.get('Смоук','нет') in ('да','нет'),
                 'Не заполнена проверка '+key)
            devices = set()
            for pair in v['Платформы'].split(','):
                device, _, state = pair.strip().partition('=')
                need(re.fullmatch(KEY,device) and device not in devices and state in STATES,
                     'Проверьте платформы '+key)
                devices.add(device)
        else:
            need('Описание' in v or 'Фактический результат' in v,'Нужны описание или факт для '+key)
            need('Проверка' not in v or v['Проверка'] in checks,
                 'Проверьте связь бага с критерием '+key)
            if 'Медиа' in v:
                check_media(v['Медиа'])
            if 'Платформы' in v:
                need(all(re.fullmatch(KEY,p.strip()) for p in v['Платформы'].split(',')),
                     'Некорректная платформа '+key)
    return meta, sections


def one(value):
    return ' '.join(str(value).split())


def handoff_text(value):
    """Keep markup, internal tool names and sensitive metadata out of the assignment."""
    need(isinstance(value,str) and value.strip(),'Заполните текст и шаги задания на iOS.')
    text=one(value)
    need(not re.search(r'(?i)qa[\s_-]*(?:kit|hub|acceptance)|\bqa\.(?:py|cmd)\b|codex|planfix|'
                       r'base64,|[a-z]+://|www\.|[a-z]:[\\/]|/(?:home|Users)/|'
                       r'\bbearer\s+|\b(?:authorization|cookie|password|token|пароль)\s*[:=]|'
                       r'\S+@\S+\.\S+|[\x00-\x1f]',text),
         'Уберите внутренние инструкции, ссылки, контакты и данные доступа из задания на iOS.')
    return re.sub(r'([\\*\x60_\[\]<>|~])',r'\\\1',text)


def ios_assignment(data,platforms,*,partial=False):
    """Render an independent assignment from this run only, without the report or media."""
    need(isinstance(data,dict) and isinstance(data.get('bugs'),list),'Передайте список bugs для iOS.')
    task=data.get('task')
    need(task is None or re.fullmatch(TASK,str(task)),'Проверьте номер задачи для iOS.')
    title=handoff_text(data.get('title'))
    prefix=f'№{task} · ' if task is not None else ''
    lines=['# Проверка на iOS', '', f'**{prefix}{title}**','']
    for key,label in [('environment','Условия проверки'),('limitations','Ограничения прогона')]:
        if data.get(key):
            lines.extend([f'**{label}** — {handoff_text(data[key])}',''])
    groups={}
    seen={}
    for bug in data['bugs']:
        p=bug.get('platform')
        need(p in qa.PLATFORMS,'Проверьте платформу наблюдения.')
        if p not in qa.ANDROID or p not in platforms or bug.get('technical') is True:
            continue
        status=bug.get('status')
        need(status in STATES or status in qa.STATUSES,'Проверьте статус наблюдения Android.')
        if status not in ('fail','Повторяется','Повторно открыт','Частично исправлен'):
            continue
        if bug.get('iosChecked') is True:
            need(partial,'Результат iOS указан для прогона без iOS. Сверьте охват.')
            continue
        key=bug.get('id')
        need(isinstance(key,str) and re.fullmatch(KEY,key),'Нужен ID проверяемого бага.')
        name=handoff_text(bug.get('title'))
        steps=bug.get('steps')
        need(isinstance(steps,list) and steps,'Для каждого бага нужны шаги проверки на iOS.')
        variant=[]
        for field_name,label in [('build','Сборка Android'),('precondition','Перед началом')]:
            if bug.get(field_name):
                variant.extend([f'**{label}** — {handoff_text(bug[field_name])}',''])
        variant.extend(f'{i}. {handoff_text(step)}' for i,step in enumerate(steps,1))
        variant.extend(['', '**Ожидается** — '+handoff_text(bug.get('expected')), '',
                        '**На Android** — '+handoff_text(bug.get('actual')), ''])
        if bug.get('reproduced'):
            variant.extend(['**Частота на Android** — '+handoff_text(bug['reproduced']),''])
        body='\n'.join(variant)
        old_name,variants=groups.setdefault(key,(name,{}))
        need(old_name==name and seen.setdefault((key,p),body)==body,
             'У одного ID разные наблюдения. Сверьте название и результаты по платформам.')
        variants.setdefault(body,set()).add(p)

    if not groups:
        lines.extend(['Подтверждённых ошибок Android, ожидающих проверки на iOS, нет. '
                      'Это не подтверждает работу приложения на iOS.',''])
        return '\n'.join(lines),0
    lines.extend(['Проверьте, повторяются ли в приложении iOS ошибки, обнаруженные на Android.','',
                  '## Как проверять','',
                  '- Сверьте сборку приложения и подключение к серверу нужного окружения.',
                  '- Используйте приложение на iPhone или в симуляторе iOS. '
                  'Проверки в мобильном браузере недостаточно.',
                  '- Выберите штатный масштаб экрана, размер текста 100% и ширину области приложения '
                  'от 360 CSS px. Задайте ориентацию до начала сценария.',
                  '- Повторите исходные условия на тестовых данных. При вводе используйте системную клавиатуру. '
                  'Проверьте конечное состояние обычными действиями.',
                  '- Если нужное состояние получить не удалось, укажите причину. '
                  'Если ошибка проявляется не всегда, укажите число проявлений и попыток.',''])
    for key,(name,variants) in groups.items():
        lines.extend([f'## {handoff_text(key)} · {name}',''])
        for body,clients in variants.items():
            lines.extend(['**Где замечено** — '+', '.join(qa.PLATFORMS[p] for p in sorted(clients)),'',body])
    lines.extend(['## Что вернуть','',
                  'Укажите модель устройства или симулятора, версию iOS, сборку приложения и окружение. '
                  'Для каждого пункта выберите один статус — «Повторяется», «Не повторяется», '
                  '«Заблокировано» или «Не проверено».','',
                  '| ID | Статус на iOS | Что произошло или что помешало | Проявлений / попыток |',
                  '| --- | --- | --- | --- |'])
    lines.extend(f'| {handoff_text(key)} | | | |' for key in groups)
    lines.append('')
    return '\n'.join(lines),len(groups)


def field(key, value):
    if value is None or not str(value).strip():
        return []
    parts = [s.strip() for s in str(value).splitlines() if s.strip()] if key in MULTI else [one(value)]
    return [f'- {key}: {parts[0]}', *('  '+s for s in parts[1:])]


def observation(entry):
    return ' · '.join(one(entry[k]) for k in ('time','platform','build','status','note'))


def issue_details(issue):
    """New flat fields and older per-client variants share the same Markdown."""
    environment=issue.get('environment')
    if isinstance(environment,dict):
        environment='\n'.join(f'{k}: {v}' for k,v in environment.items() if v)
    need(environment is None or isinstance(environment,str),'Проверьте окружение бага.')
    values={'Окружение':environment}
    for key,label in [('steps','Шаги'),('expected','Ожидаемый результат'),
                      ('actual','Фактический результат'),('reproduced','Воспроизведение')]:
        parts=[]
        sources={'all':issue} if issue.get(key) else issue.get('variants',{})
        for client,variant in sources.items():
            value=variant.get(key)
            if not value:
                continue
            if key=='steps' and isinstance(value,list):
                need(all(isinstance(step,str) and step.strip() for step in value),'Проверьте шаги бага.')
                value='\n'.join(f'{i}. {step}' for i,step in enumerate(value,1))
            need(isinstance(value,str),'Проверьте поле «'+label+'».')
            if client!='all':
                parts.append({'web':'Веб','app':'Приложение'}.get(client,client))
            parts.append(value)
        values[label]='\n'.join(parts)
    return values


def has_text(value):
    return isinstance(value,str) and bool(value.strip())


SERVER_METHODS={'api':'API','integration':'Интеграционный тест','service':'Сервис','job':'Фоновая задача'}


def coverage(facts,platforms=None):
    """Compare an independently chosen scope with this run. No Markdown or I/O."""
    def index(rows):
        result={}
        for row in rows:
            key=row['id']
            need(re.fullmatch(KEY,key) and key not in result,'Проверьте ID и повторы в плане и результатах')
            result[key]=row
        return result

    plan=index(facts.get('plan',[]))
    checks=index(facts.get('checks',[]))
    explicit=facts.get('platforms',[])
    need(isinstance(explicit,(list,dict)) and len(set(explicit))==len(explicit)
         and set(explicit)<=set(platforms or qa.PLATFORMS),'Проверьте охват платформ')
    selected=list(platforms or explicit)
    gaps=[]
    counts={'required':0,'passed':0,'failed':0,'na':0}
    if not plan:
        gaps.append('нет предварительного плана')
    rows={}
    server_seen=flow_seen=False
    for key,item in plan.items():
        clients=item.get('platforms',selected)
        need(isinstance(clients,list) and clients and len(set(clients))==len(clients)
             and set(clients)<=set(selected or qa.PLATFORMS),'Проверьте платформы плана '+key)
        excluded=item.get('na',{})
        need(isinstance(excluded,dict) and set(excluded)<=set(clients)
             and all(has_text(v) for v in excluded.values()),'Обоснуйте неприменимость '+key)
        rows[key]=clients
        check=checks.get(key,{})
        for name in ('role','precondition','expected','risk'):
            if name in item and check.get(name,item[name])!=item[name]:
                gaps.append(key+' '+name)
        if not has_text(item.get('expected')):
            gaps.append(key+' ожидание')
        for p in clients:
            cell=check.get('cells',{}).get(p,{})
            status=cell.get('status','unknown')
            if p in excluded and status=='na' and has_text(cell.get('detail')):
                counts['na']+=1
                continue
            counts['required']+=1
            if not has_text(cell.get('detail')):
                gaps.append(f'{key}/{p} {status} без наблюдения')
            elif status in ('pass','fail'):
                if p=='backend':
                    if not has_text(cell.get('method')) or cell['method'] not in SERVER_METHODS:
                        gaps.append(f'{key}/backend укажите способ серверной проверки')
                        continue
                    server_seen=True
                elif cell.get('method')=='e2e':
                    flow_seen=True
                counts['failed' if status=='fail' else 'passed']+=1
            else:
                gaps.append(f'{key}/{p} {status}')
    scope=set(selected) or {p for clients in rows.values() for p in clients}
    if scope!={'backend'} and not has_text(facts.get('frontend')):
        gaps.append('frontend')
    if not has_text(facts.get('backend')):
        gaps.append('backend')
    if 'backend' in scope:
        if not server_seen:
            gaps.append('нет самостоятельной проверки бэкенда')
        if scope.intersection(qa.CLIENTS) and not flow_seen:
            gaps.append('нет сквозной проверки из клиента (method=e2e)')
    for p in selected:
        if not any(p in clients for clients in rows.values()):
            gaps.append(p+' вне плана')
    for key,check in checks.items():
        if key not in plan and not check['cells']:
            gaps.append(key+' вне плана')
        for p,cell in check['cells'].items():
            need(p in qa.PLATFORMS and cell['status'] in STATES and (not selected or p in selected),
                 'Проверьте платформу и статус '+key)
            if p not in rows.get(key,[]):
                gaps.append(f'{key}/{p} вне плана')
    for bug in facts.get('issues',[]):
        need(set(bug.get('platforms',[]))<=set(selected or qa.PLATFORMS),'Баг вне заданного охвата')
        if not (bug.get('technical') or bug.get('incidental')):
            gaps.append(bug['id']+' основной баг')
    for item in facts.get('retests',[]):
        verify_fix(item)
        if item.get('status')!='Исправлен':
            gaps.append('не подтверждено исправление')
    if not counts['required']:
        gaps.append('нет применимых проверок')
    verdict='fix' if counts['failed'] else 'other' if gaps else 'ok'
    return dict(verdict=verdict,**counts,gaps=gaps)


def verify_fix(item):
    if item.get('status')=='Исправлен':
        need(item.get('conditionMet') is True and item.get('expectedMet') is True
             and has_text(item.get('build')) and has_text(item.get('note')),
             'Для исправления подтвердите исходное условие и ожидаемый результат на указанной сборке.')
        if item.get('unstable'):
            need(type(item.get('attempts')) is int and item['attempts']>1,
                 'Для нестабильного бага нужны повторные попытки и частота в наблюдении.')


def render(d, version, *, inbox=False, uploads=None):
    recap = d.get('recap',{})
    decision = recap.get('decision') or d.get('decision','')
    verdict = d.get('verdict','other')
    notes = [decision,d.get('summary'),recap.get('scope'),recap.get('success'),recap.get('gaps')]
    for q in d.get('questions',[]):
        notes.append('Вопрос дизайнеру · '+(' '.join([q['text'],q.get('reason','')]) if isinstance(q,dict) else q))
    for c in d['checks']:
        for platform,cell in c.get('cells',{}).items():
            if cell.get('detail'):
                detail=one(cell['detail'])
                method=cell.get('method')
                if platform=='backend' and has_text(method) and method in SERVER_METHODS:
                    detail=SERVER_METHODS[method]+' · '+detail
                elif platform in qa.CLIENTS and method=='e2e':
                    detail='Сквозная проверка · '+detail
                notes.append(f"{c['id']} · {platform} · {detail}")
    lines = ['# QA · '+one(d['title']), '']
    for label,value in [('Задача',d['task']),('Версия',version),('Релиз',d.get('release')),
                        ('Дата',d['date']),('Вердикт',verdict),('Вывод','\n'.join(filter(None,notes))),
                        ('Ветка',None if d.get('branch')=='Не подтверждена' else d.get('branch')),
                        ('Frontend',d.get('frontend')),('Backend',d.get('backend'))]:
        lines.extend(field(label,value))
    plan={row['id']:row for row in d.get('plan',[])}
    for c in d['checks']:
        planned=plan.get(c['id'],{})
        lines.extend(['',f"## Проверка {c['id']} · {one(c['name'])}",''])
        for label,key in [('Роль','role'),('Условия','precondition'),('Шаги','actions'),('Ожидание','expected')]:
            lines.extend(field(label,c.get(key,planned.get(key))))
        cells = c.get('cells',{})
        clients=planned.get('platforms',d.get('platforms',[]))
        statuses = [f"{p}={cells.get(p,{}).get('status','unknown')}" for p in dict.fromkeys([*clients,*cells])]
        lines.extend(field('Платформы',', '.join(statuses)))
        if 'smoke' in c:
            lines.extend(field('Смоук','да' if c['smoke'] else 'нет'))
    for b in d.get('issues',[]):
        kind = 'Техническое' if b.get('technical') else 'Попутно' if b.get('incidental') else 'Баг'
        lines.extend(['',f"## {kind} {b['id']} · {one(b['title'])}",''])
        details=issue_details(b)
        summary=b.get('summary') or ''
        need(isinstance(summary,str) and (summary.strip() or details['Фактический результат'].strip()),
             'Укажите описание или фактический результат для '+b['id'])
        details={'Описание':summary,**details}
        history_key='Описание' if summary.strip() else 'Фактический результат'
        for t in d.get('retests',[]):
            if t['bug']==b['id']:
                details[history_key]+='\nРетест · '+observation(t)
        for label,value in [('Проверка',b.get('criterion')),*details.items(),
                            ('Медиа','\n'.join(media_lines(b,uploads))),
                            ('Платформы',', '.join(b.get('platforms',[]))),('Важность',b.get('severity')),('Приоритет',b.get('priority'))]:
            lines.extend(field(label,value))
    result = '\n'.join(lines)+'\n'
    parse(decode(result.encode()),d['task'],d['release'],version,inbox=inbox)
    return result



def assemble(facts,task,tag,version,platforms=None,*,inbox=False,uploads=None):
    need(inbox or task and tag,'Укажите задачу и релиз для изменения отчёта')
    need(isinstance(facts,dict) and str(facts.get('task',task))==str(task)
         and facts.get('release',tag)==tag,'Проверьте задачу и точный тег входных данных')
    need(facts.get('title') and facts.get('date') and facts.get('checks'),
         'Нужны название, дата и фактические проверки')
    d = dict(facts,task=task,release=tag)
    need(not media_items(d),'Привяжите медиа к конкретному багу.')
    review=coverage(d,platforms)
    if d.get('verdict')=='ok':
        need(review['verdict']=='ok','Приёмка не подтверждена. Сверьте план, факты и сборки через coverage.')
    if inbox:
        need(not d.get('retests'),'Для ретеста укажите исходную редакцию.')
    if platforms:
        need(set(d.get('platforms',[]))<=set(platforms),'Факты вне заданного охвата')
        d['platforms']=platforms
    for check in d['checks']:
        need(not media_items(check),'Привяжите медиа к конкретному багу.')
        need(re.fullmatch(KEY,check['id']) and check['name'].strip() and check.get('cells'),
             'Для каждой проверки нужны ID, название и результаты по платформам')
        need(str(check.get('task',task))==str(task) and check.get('release',tag)==tag,
             'Посторонняя задача или релиз в проверке')
        for p,cell in check['cells'].items():
            need(re.fullmatch(KEY,p) and cell['status'] in STATES,'Проверьте платформу и статус')
            need(not platforms or p in platforms,'Проверка вне заданного охвата')
    for bug in d.get('issues',[]):
        need(re.fullmatch(KEY,bug['id']) and bug['title'].strip(),'Проверьте ID и заголовок бага')
        need(str(bug.get('task',task))==str(task) and bug.get('release',tag)==tag,
             'Посторонняя задача или релиз в баге')
        need(not (bug.get('incidental') and bug.get('technical')),'Проверьте тип замечания')
        need(bug.get('criterion') or bug.get('incidental') or bug.get('technical'),'Свяжите баг с критерием')
        need(set(bug.get('platforms',[]))<=set(platforms or d.get('platforms') or qa.PLATFORMS),
             'Баг вне заданного охвата')
    return render(d,version,inbox=inbox,uploads=uploads)


def parts(text,sections):
    lines = text.split('\n')
    starts = [(k,v[2]) for k,v in sections.items()]
    fragments = {}
    for i,(key,pos) in enumerate(starts):
        end = starts[i+1][1] if i+1<len(starts) else len(lines)
        fragments[key]='\n'.join(lines[pos:end]).rstrip()
    return '\n'.join(lines[:starts[0][1]]).rstrip(),fragments


def states(values):
    return dict(pair.strip().split('=') for pair in values['Платформы'].split(','))


def merge(current,proposed,task,tag,*,checks=None,entries=()):
    """A full review replaces the summary, retaining unmentioned cases and issue history."""
    before,old=parse(current,task,tag)
    after,new=parse(proposed,task,tag)
    _,combined=parts(current,old)
    header,updates=parts(proposed,new)
    observed={c['id']:c['cells'] for c in checks or []}
    carried=[]
    notes=before.get('Вывод','').splitlines()
    source=' · '.join(before.get(k,'не указано') for k in ('Дата','Frontend','Backend'))
    for key,(kind,values,_) in old.items():
        if kind!='Проверка':
            continue
        fresh={}
        if key in updates:
            need(new[key][0]==kind,'Изменилось назначение ID')
            new_values=new[key][1]
            fresh=states(new_values)
            if checks is not None:
                fresh={p:v for p,v in fresh.items() if p in observed[key]}
            same_title=combined[key].splitlines()[0]==updates[key].splitlines()[0]
            need(same_title and all(values.get(k)==new_values.get(k)
                 for k in ('Роль','Условия','Шаги','Ожидание')),
                 'Изменён смысл проверки '+key+'. Сверьте критерий и его ID.')
        missing={p:s for p,s in states(values).items() if p not in fresh}
        if missing and key in updates:
            merged={**states(new_values),**missing}
            line=', '.join(f'{p}={s}' for p,s in merged.items())
            updates[key]=re.sub(r'(?m)^- Платформы: .+$','- Платформы: '+line,updates[key])
        for p,status in missing.items():
            prefix=f'{key} · {p} · '
            marker='Ранее · '+prefix
            previous=[line for line in notes if line.startswith(marker)]
            details=[line[len(prefix):] for line in notes if line.startswith(prefix)]
            carried.extend(previous or [' · '.join([marker+status,source,*details])])
    if carried:
        need(after['Вердикт']!='ok','Остались прежние результаты. Перепроверьте их до приёмки.')
        summary=after.get('Вывод','')
        replacement='\n'.join(field('Вывод','\n'.join([summary,*carried])))
        if summary:
            header=header.replace('\n'.join(field('Вывод',summary)),replacement,1)
        else:
            header+='\n'+replacement
    for key,fragment in updates.items():
        if key in old:
            need((old[key][0]=='Проверка')==(new[key][0]=='Проверка'),'Изменилось назначение ID')
            if old[key][0]!='Проверка':
                for label in ('Окружение','Шаги','Ожидаемый результат','Фактический результат','Воспроизведение'):
                    if label in old[key][1] and label not in new[key][1]:
                        fragment+='\n'+'\n'.join(field(label,old[key][1][label]))
                fragment=add_media(fragment,old[key][1].get('Медиа','').splitlines())
            previous=[line for line in combined[key].splitlines() if line.startswith('  Ретест · ')]
            if previous:
                lines=fragment.splitlines()
                pos=description_end(lines)
                lines[pos:pos]=[entry for entry in previous if entry not in lines]
                fragment='\n'.join(lines)
        combined[key]=fragment
    result='\n\n'.join([header,*combined.values()])+'\n'
    _,final=parse(result,task,tag)
    if after['Вердикт']=='ok':
        need(all(s in ('pass','na') for kind,values,_ in final.values() if kind=='Проверка'
                 for s in states(values).values()),'В итоговом документе есть незакрытые проверки.')
        fixed={(e['bug'],e['platform']) for e in entries if e['status']=='Исправлен'}
        for key,(kind,values,_) in old.items():
            if kind!='Баг':
                continue
            criterion=values.get('Проверка')
            need(final[key][0]==kind and criterion in final,'Сверьте связь прежнего бага с критерием.')
            cells=states(final[criterion][1])
            clients=[p.strip() for p in values['Платформы'].split(',')] if 'Платформы' in values else cells
            need(all((key,p) in fixed and cells.get(p)=='pass' for p in clients),
                 'Сверьте прежний баг '+key+' и добавьте подтверждение исправления по платформам.')
    return result


def add_media(fragment,extra):
    if not extra:
        return fragment
    lines=fragment.split('\n')
    start=next((i for i,line in enumerate(lines) if line.startswith('- Медиа: ')),None)
    if start is None:
        return fragment.rstrip()+'\n'+'\n'.join(field('Медиа','\n'.join(extra)))
    end=start+1
    while end<len(lines) and lines[end].startswith('  '):
        end+=1
    current=[lines[start][len('- Медиа: '):],*(line[2:] for line in lines[start+1:end])]
    lines[start:end]=field('Медиа','\n'.join(dict.fromkeys([*current,*extra])))
    return '\n'.join(lines)


def append_media(text,task,tag,additions):
    """Keep unrelated sections byte-for-byte, including whitespace and old history."""
    _,sections=parse(text,task,tag)
    lines=text.split('\n')
    end=len(lines)
    for key,(kind,_,start) in reversed(list(sections.items())):
        if additions.get(key):
            need(kind=='Баг','Нужен ID проверенного бага.')
            while end>start and not lines[end-1].strip():
                end-=1
            lines[start:end]=add_media('\n'.join(lines[start:end]),additions[key]).split('\n')
        end=start
    result='\n'.join(lines)
    parse(result,task,tag)
    return result


def description_end(lines):
    index=next(i for i,line in enumerate(lines) if line.startswith(('- Описание: ','- Фактический результат: ')))+1
    while index<len(lines) and (lines[index].startswith('  ') or not lines[index].strip()):
        index+=1
    while not lines[index-1].strip():
        index-=1
    return index
