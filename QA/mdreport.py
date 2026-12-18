"""Local coverage, iOS assignment and emergency Markdown. Reports travel as JSON."""
import re
import qa
import history

LIMIT = 1024 ** 2
MEDIA_LIMIT = 32 * 1024 * 1024
FORMATS = {'image/png':'png','image/jpeg':'jpg','image/webp':'webp','image/gif':'gif',
           'video/mp4':'mp4','video/webm':'webm'}
TASK = r'[1-9][0-9]{0,9}'
KEY = r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}'
STATES = {'pass','fail','partial','na','unknown','note','blocked','skip'}
need = qa.need


def identify(data):
    need(isinstance(data,bytes) and 12<len(data)<=MEDIA_LIMIT,'Проверьте вложение, предел 32 МиБ.')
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


def one(value):
    return ' '.join(str(value).split())


def handoff_text(value):
    """Keep markup, internal tool names and sensitive metadata out of the assignment."""
    need(isinstance(value,str) and value.strip(),'Заполните текст и шаги задания на iOS.')
    text=one(value)
    need(not re.search(r'(?i)qa[\s_-]*(?:kit|hub|bot|acceptance)|\bqa\.(?:py|cmd)\b|codex|planfix|'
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
        if scope-{'backend'} and not flow_seen:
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
    resolved=set()
    for bug in index(facts.get('issues',[])).values():
        systems=history.systems(bug,facts.get('configurations',{}),selected)['systems']
        flags=development_flags(facts,bug,systems,checks)
        if flags.get('fixedDuringDevelopment'):
            resolved.add(bug['id'])
            continue
        if not (bug.get('technical') or bug.get('incidental')):
            gaps.append(bug['id']+' основной баг')
    for item in facts.get('retests',[]):
        verify_fix(item)
        if item.get('bug') not in resolved and item.get('status')!='Исправлен':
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


def development_flags(facts,bug,systems,checks):
    """Only a fix in the feature task with a verified final result can close a finding."""
    need('fixedDuringDevelopment' not in bug,'Статус исправления вычисляется по результатам ретеста.')
    if 'foundDuringDevelopment' not in bug and 'developmentFix' not in bug:
        return {}
    need(facts.get('featureDevelopment') is True and bug.get('foundDuringDevelopment') is True,
         'Укажите контекст реализации фичи и находку этого прогона.')
    need(bug.get('id') and bug.get('criterion') in checks,'Укажите ID и проверку бага разработки.')
    cells=checks[bug['criterion']]['cells']
    flags=dict(foundDuringDevelopment=True,fixedDuringDevelopment=False)
    fix=history.clean(bug.get('developmentFix',''))
    if fix:
        flags['developmentFix']=fix

    # Android releases are distinct in the matrix even though systems uses "android".
    latest={}
    for row in rows(facts,'retests'):
        if row.get('bug')!=bug['id']:
            continue
        verify_fix(row)
        p=row.get('platform')
        need(p in qa.PLATFORMS and row.get('status') in qa.STATUSES,'Сверьте платформу и статус ретеста.')
        matches=[i for i,s in enumerate(systems) if s['platform']==history.platform(p)
                 and (p not in history.ANDROID or s.get('osVersion','').split('.')[0]==history.ANDROID[p])]
        if 'systemIndex' in row:
            i=row['systemIndex']
            need(type(i) is int and i in matches,'Проверьте systemIndex и платформу ретеста.')
        else:
            need(len(matches)==1,'Для ретеста укажите исходную конфигурацию бага через systemIndex.')
            i=matches[0]
        cell=cells.get(p,{})
        passed=isinstance(cell,dict) and cell.get('status')=='pass' and has_text(cell.get('detail'))
        latest[i]=row['status']=='Исправлен' and passed
    flags['fixedDuringDevelopment']=bool(fix) and len(latest)==len(systems) and all(latest.values())
    return flags


DEVICES={'all','app','web','android','ios','pc'}
FILE=re.compile(r'[A-Za-z0-9_-][A-Za-z0-9_.-]{0,125}')
DETAILS=('environment','steps','expected','actual','reproduced')


def fields(data,names):
    need(isinstance(data,dict),'Нужен объект фактов.')
    result={}
    for k in names:
        v=data.get(k)
        if v is None:
            continue
        if k in ('steps','actions') and isinstance(v,list):
            result[k]=[history.clean(x) for x in v]
            need(all(result[k]),'Проверьте шаги.')
        else:
            result[k]=history.clean(v)
    return result


def rows(obj,name):
    data=obj.get(name,[])
    need(isinstance(data,list) and len(data)<=300 and all(isinstance(r,dict) for r in data),
         'Проверьте массив '+name+'.')
    return data


def report(payload,platforms=None):
    """Convert explicitly supplied facts to the bot schema, without writing a document."""
    facts=payload.get('facts',payload)
    need(isinstance(facts,dict),'Нужны факты проверки.')
    result=fields(facts,('title','branch','frontend','backend','context'))
    need(not any(facts.get(k) for k in ('media','attachments')),
         'Привяжите файлы к багу или вопросу через attachments.')
    for key in ('task','release'):
        supplied=[str(obj[key]) for obj in (payload,facts) if obj.get(key) is not None]
        if supplied:
            pattern=TASK if key=='task' else r'[A-Za-z0-9][A-Za-z0-9_.+-]{0,99}'
            need(len(set(supplied))==1 and re.fullmatch(pattern,supplied[0]),'Проверьте номер задачи и релиз.')
            result[key]=supplied[0]
    need(result.get('task') or result.get('title'),'Укажите ID основной задачи или точное название.')
    decision=facts.get('recap',{}).get('decision') or facts.get('decision') or facts.get('summary')
    if decision:
        result['recap']=dict(decision=history.clean(decision))
    scope=platforms or facts.get('platforms')
    seen=set()
    def identity(obj,prefix,index):
        key=obj.get('id',f'{prefix}-{index+1:02d}')
        need(isinstance(key,str) and re.fullmatch(KEY,key) and key not in seen,'Проверьте ID и повторы.')
        seen.add(key)
        return key

    checks=result['checks']=[]
    for i,c in enumerate(rows(facts,'checks')):
        need(not c.get('attachments') and not c.get('media'),'Вложения допустимы у бага или вопроса.')
        check=fields(c,('name','actions','expected','role','precondition'))
        check['id']=identity(c,'C',i)
        need(check.get('name') and len(check['name'])<=500 and c.get('cells'),'Укажите имя проверки и результаты.')
        cells=check['cells']={}
        for p,v in c['cells'].items():
            cell={'status':v} if isinstance(v,str) else v
            need(p in qa.PLATFORMS and (not scope or p in scope) and cell['status'] in STATES,
                 'Проверьте платформу, статус и охват.')
            cells[p]=fields(cell,('status','detail','method'))
        checks.append(check)
    need(checks,'Нужна хотя бы одна проверка.')
    criteria={c['id']:c for c in checks}
    targets=set()
    for group,prefix in [('issues','B'),('questions','Q')]:
        output=result[group]=[]
        for i,src in enumerate(rows(facts,group)):
            need(not src.get('media'),'Укажите вложения QA Bot в attachments.')
            key=identity(src,prefix,i)
            if group=='issues':
                item=fields(src,('title','summary','criterion','priority','severity',*DETAILS))
                if src.get('planfixId') is not None:
                    number=str(src['planfixId'])
                    need(re.fullmatch(TASK,number),'Проверьте номер бага Planfix.')
                    item['planfixId']=number
                need(item.get('title') and len(item['title'])<=500 and
                     (not item.get('criterion') or item['criterion'] in criteria),'Проверьте название и criterion бага.')
                item.update(history.systems(src,facts.get('configurations',{}),scope))
                targets.add(key)
            else:
                item=fields(src,('text','reason','to'))
                need(item.get('text') and len(item['text'])<=1200 and item.get('to') in ('design','developer'),
                     'Укажите текст и адресата вопроса (design или developer).')
            item['id']=key
            for d,part in src.get('variants',{}).items():
                need(d in DEVICES,'Сверьте устройство варианта.')
                item.setdefault('variants',{})[d]=fields(part,DETAILS)
            if group=='issues':
                need(item.get('actual') or item.get('summary') or any(
                     part.get('actual') for part in item.get('variants',{}).values()),'Нужен факт или описание бага.')
                flags=development_flags(facts,src,item['systems'],criteria)
                if flags:
                    item.update(flags)
                    status=('Найден и исправлен при разработке фичи.' if flags['fixedDuringDevelopment']
                            else 'Найден при разработке фичи. Исправление не подтверждено полностью.')
                    item['summary']='\n'.join(filter(None,(status,item.get('summary'),flags.get('developmentFix'))))
            for a in rows(src,'attachments'):
                attachment=fields(a,('file','label','device'))
                need(FILE.fullmatch(attachment.get('file','')) and attachment.setdefault('device','all') in DEVICES,
                     'Проверьте имя и устройство вложения.')
                item.setdefault('attachments',[]).append(attachment)
            output.append(item)
    result['retests']=[]
    for row in rows(facts,'retests'):
        entry=fields(row,('bug','platform','status','note','time','build'))
        need(entry.get('bug') in targets and entry.get('platform') in qa.PLATFORMS and
             entry.get('status') and (not scope or entry['platform'] in scope),'Ретест возможен только по выбранному багу.')
        verify_fix(row)
        result['retests'].append(entry)
    if facts.get('verdict')=='ok':
        review=coverage(dict(facts,checks=checks),platforms)
        need(review['verdict']=='ok','Приёмка не подтверждена. Сверьте план и факты через coverage.')
    return result


def fallback(data,reason):
    """One human-readable copy for confirmed failure. No access URLs, binary data or HTML."""
    def escape(value):
        return str(value).replace('&','&amp;').replace('<','&lt;').replace('>','&gt;').replace('](','] (')
    def add(label,value):
        if isinstance(value,list):
            value='\n'.join(f'{i}. {s}' for i,s in enumerate(value,1))
        if value:
            lines.append(f'- {label} — '+escape(value).replace('\n','\n  '))
    lines=['# QA · '+escape(data.get('title') or data['task']),'','**Загрузка не выполнена.** '+escape(reason),'']
    for k,label in [('task','Задача'),('release','Релиз'),('branch','Ветка'),('frontend','Фронтенд'),
                    ('backend','Бэкенд'),('context','Контекст')]:
        add(label,data.get(k))
    add('Вывод',data.get('recap',{}).get('decision'))
    for c in data['checks']:
        lines.extend(['','## '+c['id']+' · '+escape(c['name'])])
        for k,label in [('role','Роль'),('precondition','Условия'),('actions','Шаги'),('expected','Ожидание')]:
            add(label,c.get(k))
        for p,v in c['cells'].items():
            add(p,' · '.join(filter(None,(v['status'],v.get('method'),v.get('detail')))))
    for item in data['issues']+data['questions']:
        lines.extend(['','## '+item['id']+' · '+escape(item.get('title') or item.get('text'))])
        for k,label in [('to','Кому'),('reason','Причина'),('criterion','Проверка'),('priority','Приоритет'),
                        ('severity','Важность'),('summary','Описание')]:
            add(label,item.get(k))
        for env in item.get('systems',[]):
            add('Система',' · '.join(f'{k}={v}' for k,v in env.items()))
        for device,part in [('',item),*item.get('variants',{}).items()]:
            for k,label in zip(DETAILS,('Окружение','Шаги','Ожидание','Факт','Воспроизведение')):
                add((device+' '+label).strip(),part.get(k))
        for a in item.get('attachments',[]):
            add('Вложение не встроено',' · '.join(filter(None,(a['file'],a['device'],a.get('label')))))
        for entry in data['retests']:
            if entry['bug']==item['id']:
                add('Ретест',' · '.join(entry[k] for k in ('time','build','platform','status','note') if k in entry))
    return '\n'.join(lines)+'\n'
