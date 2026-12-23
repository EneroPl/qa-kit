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
    # Chronological observations of one task/bug/configuration supersede each other.
    latest={}
    active={'fail','Повторяется','Повторно открыт','Частично исправлен'}
    for bug in rows(data,'bugs'):
        p=bug.get('platform')
        need(p in qa.PLATFORMS,'Проверьте платформу наблюдения.')
        if p not in qa.ANDROID or p not in platforms or bug.get('technical') is True:
            continue
        status=history.clean(bug.get('status'))
        need(status in STATES or status in qa.STATUSES,'Проверьте статус наблюдения Android.')
        if bug.get('iosChecked') is True:
            need(partial,'Результат iOS указан для прогона без iOS. Сверьте охват.')
        number=bug.get('task',task)
        need(number is None or re.fullmatch(TASK,str(number)),'Проверьте номер задачи наблюдения.')
        need(task is None or str(task)==str(number),'Для нескольких задач опустите общий номер задачи.')
        key=bug.get('id')
        need(isinstance(key,str) and re.fullmatch(KEY,key),'Нужен ID проверяемого бага.')
        config=bug.get('systemIndex',0)
        need(type(config) is int and 0<=config<300,'Проверьте systemIndex наблюдения.')
        identity=(str(number or ''),key,p,config)
        prior=latest.get(identity)
        if prior and prior[0]==status and prior[1]!=bug and status in active:
            need('systemIndex' in bug or prior[1].get('build')!=bug.get('build'),
                 'У одного ID разные наблюдения. Различайте сборки и конфигурации.')
        latest[identity]=(status,bug)

    groups={}
    for (number,key,p,_),(status,bug) in latest.items():
        if status not in active or bug.get('iosChecked') is True:
            continue
        if number and task is None:
            key=f'№{number} · {key}'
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
        need(old_name==name,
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


def matrix(checks):
    """Use the same cells for coverage, retest evidence and transmission."""
    result={}
    for check in checks:
        key=check.get('id')
        need(isinstance(key,str) and re.fullmatch(KEY,key) and key not in result,
             'Проверьте ID и повторы проверок.')
        raw=check.get('cells',{})
        need(isinstance(raw,dict),'Проверьте cells '+key)
        cells={}
        for p,v in raw.items():
            need(p in qa.PLATFORMS,'Сверьте платформу '+key)
            cell=fields({'status':v} if isinstance(v,str) else v,('status','detail','method'))
            need(cell.get('status') in STATES,f'Проверьте статус {key}/{p}.')
            cells[p]=cell
        result[key]=dict(check,cells=cells)
    return result


def coverage(facts,platforms=None):
    """Compare an independently chosen scope with this run. No Markdown or I/O."""
    return evaluate(facts,platforms,matrix(rows(facts,'checks')))[0]


def evaluate(facts,platforms,checks,*,retained=()):
    need(facts.get('mode','full') in ('full','quick','bug','regression'),'Проверьте mode прогона.')
    plan={}
    for item in rows(facts,'plan'):
        key=item.get('id')
        need(isinstance(key,str) and re.fullmatch(KEY,key) and key not in plan,
             'Проверьте ID и повторы в плане.')
        plan[key]=item
    explicit=facts.get('platforms',[])
    need(isinstance(explicit,(list,dict)) and len(set(explicit))==len(explicit)
         and set(explicit)<=set(platforms or qa.PLATFORMS),'Проверьте охват платформ')
    selected=list(platforms or (sorted(explicit) if isinstance(explicit,dict) else explicit))
    gaps=[]
    if facts.get('mode','full')!='full':
        gaps.append('проверка ограничена заданными сценариями')
    counts={'required':0,'passed':0,'failed':0,'na':0}
    if not plan:
        gaps.append('нет предварительного плана')
    planned={}
    verified=set()
    server_seen=flow_seen=False
    for key,item in plan.items():
        clients=item.get('platforms',selected)
        need(isinstance(clients,list) and clients and len(set(clients))==len(clients)
             and set(clients)<=set(selected or qa.PLATFORMS),'Проверьте платформы плана '+key)
        excluded=item.get('na',{})
        need(isinstance(excluded,dict) and set(excluded)<=set(clients)
             and all(has_text(v) for v in excluded.values()),'Обоснуйте неприменимость '+key)
        planned[key]=clients
        check=checks.get(key,{})
        mismatch=False
        for name in ('role','precondition','expected','risk'):
            if name in item and (check.get(name,item[name])!=item[name] or
                                 name in ('role','precondition') and not has_text(check.get(name))):
                gaps.append(key+' '+name)
                mismatch=True
        if not has_text(item.get('expected')):
            gaps.append(key+' ожидание')
        for p in clients:
            cell=check.get('cells',{}).get(p,{})
            status=cell.get('status','unknown')
            if p in excluded and status=='na' and has_text(cell.get('detail')):
                counts['na']+=1
                continue
            counts['required']+=1
            if mismatch:
                continue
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
                if status=='pass':
                    verified.add((key,p))
            else:
                gaps.append(f'{key}/{p} {status}')
    scope=set(selected) or {p for clients in planned.values() for p in clients}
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
        if not any(p in clients for clients in planned.values()):
            gaps.append(p+' вне плана')
    for key,check in checks.items():
        if key not in plan and not check['cells']:
            gaps.append(key+' вне плана')
        for p in sorted(check['cells']):
            need(not selected or p in selected,'Проверьте охват '+key+'/'+p)
            if p not in planned.get(key,[]):
                gaps.append(f'{key}/{p} вне плана')
    issues,entries,open_bugs=assess_issues(facts,checks,selected,verified if plan else None,retained)
    gaps.extend(key+' основной баг' for key in open_bugs)
    if not counts['required']:
        gaps.append('нет применимых проверок')
    verdict='fix' if counts['failed'] else 'other' if gaps else 'ok'
    return dict(verdict=verdict,**counts,gaps=gaps),issues,entries


def verify_fix(item):
    status=history.clean(item.get('status'))
    need(status in qa.STATUSES,'Сверьте статус ретеста.')
    if status=='Исправлен':
        need(item.get('conditionMet') is True and item.get('expectedMet') is True
             and has_text(item.get('build')) and has_text(item.get('note')),
             'Для исправления подтвердите исходное условие и ожидаемый результат на указанной сборке.')
        if item.get('unstable'):
            need(type(item.get('attempts')) is int and item['attempts']>1,
                 'Для нестабильного бага нужны повторные попытки и частота в наблюдении.')
    return status


def assess_issues(facts,checks,scope,verified,retained=()):
    """Bind observations to immutable, per-issue configurations in input order."""
    issues={}
    latest={}
    entries=[]
    bugs=rows(facts,'issues')
    for i,bug in enumerate(bugs):
        key=bug.get('id',f'B-{i+1:02d}')
        need(isinstance(key,str) and re.fullmatch(KEY,key) and key not in issues,'Сверьте ID багов.')
        need(not (bug.get('technical') or bug.get('incidental')),
             key+' — вынесите техническое или попутное замечание в context, за пределы issues.')
        need(bug.get('criterion') is None or isinstance(bug['criterion'],str),'Сверьте criterion '+key)
        need('fixedDuringDevelopment' not in bug,'Статус исправления вычисляется по результатам ретеста.')
        info=history.systems(bug,facts.get('configurations',{}),scope)
        if 'foundDuringDevelopment' in bug or 'developmentFix' in bug:
            need(facts.get('featureDevelopment') is True and bug.get('foundDuringDevelopment') is True,
                 'Укажите контекст реализации фичи и находку этого прогона.')
            need(bug.get('id') and bug.get('criterion') in checks,'Укажите ID и проверку бага разработки.')
            info['foundDuringDevelopment']=True
            fix=history.clean(bug.get('developmentFix',''))
            if fix:
                info['developmentFix']=fix
        issues[key]=info
        latest[key]={}
    for row in rows(facts,'retests'):
        entry=fields(row,('bug','platform','note','time','build'))
        key=entry.get('bug')
        p=entry.get('platform')
        need(key in issues and p in qa.PLATFORMS and (not scope or p in scope),
             'Ретест возможен только по выбранному багу в пределах охвата.')
        # report.json keeps the published status, not the raw confirmation flags.
        # Only the exact objects imported by the client can be historical.
        if id(row) in retained:
            need(row.get('status') in qa.STATUSES,'Неизвестный статус в истории ретеста.')
            entry['status']=row['status']
        else:
            entry['status']=verify_fix(row)
        info=issues[key]
        matches=[i for i,s in enumerate(info['systems']) if s['platform']==history.platform(p)
                 and (p not in history.ANDROID or s.get('osVersion','').split('.')[0]==history.ANDROID[p])]
        if 'systemIndex' in row:
            i=row['systemIndex']
            need(type(i) is int and i in matches,'Проверьте systemIndex и платформу ретеста '+key)
        else:
            need(len(matches)<=1,'Укажите исходную конфигурацию через systemIndex для '+key)
            i=matches[0] if matches else None
        if i is not None:
            entry['systemIndex']=i
        else:
            # A new client or a legacy bug without a system is not evidence for an original one.
            need(not info.get('foundDuringDevelopment'),'Сверьте исходную конфигурацию '+key)
        latest[key][i if i is not None else p]=entry
        entries.append(entry)

    pending=[]
    for bug,(key,info) in zip(bugs,issues.items()):
        cells=checks.get(bug.get('criterion'),{}).get('cells',{})
        observations=latest[key]
        resolved=all(i in observations for i in range(len(info['systems'])))
        for entry in observations.values():
            cell=cells.get(entry['platform'],{})
            if verified is not None and (bug.get('criterion'),entry['platform']) not in verified:
                resolved=False
            if entry['status']!='Исправлен' or cell.get('status')!='pass' or not has_text(cell.get('detail')):
                resolved=False
        if info.get('foundDuringDevelopment'):
            resolved=resolved and bool(info.get('developmentFix'))
            info['fixedDuringDevelopment']=resolved
        if not resolved:
            pending.append(key)
    return issues,entries,pending


def decision(facts,review,checks):
    """Only a complete acceptance run may produce a task-level decision."""
    mode=facts.get('mode','full' if 'plan' in facts or 'verdict' in facts else 'quick')
    labels={'quick':'Быстрая проверка','bug':'Проверка бага','regression':'Регресс'}
    claimed=facts.get('verdict')
    if mode=='full':
        verdict=review['verdict']
        failed=[f'{c["id"]}/{p}' for c in checks for p,v in sorted(c['cells'].items()) if v['status']=='fail']
        reasons=failed+review['gaps']
        need(claimed is None or claimed==verdict,
             f'Вердикт расходится с проверкой ({verdict}). Сверьте coverage. '+', '.join(reasons[:6]))
        title={'ok':'Задача принята.','fix':'Нужна доработка.','other':'Приёмка остаётся открытой.'}[verdict]
        if verdict=='ok':
            return title+f' Пройдено {review["passed"]} из {review["required"]} обязательных проверок.'
        return title+' '+' · '.join(reasons[:6])
    need(claimed is None,'Для частичного прогона не указывайте вердикт всей задачи.')
    cells=[cell for c in checks for cell in c['cells'].values()]
    passed=sum(c['status']=='pass' and has_text(c.get('detail')) for c in cells)
    failed=sum(c['status']=='fail' and has_text(c.get('detail')) for c in cells)
    return (labels[mode]+f'. Пройдено {passed}, с ошибкой {failed}, остальные {len(cells)-passed-failed}. '
            'Оценка только в пределах прогона.')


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


# Only reproduction instructions go into the bot's release checklist. Never copy
# arbitrary report sections, decisions, evidence, build metadata or retest notes.
_INTERNAL = re.compile(
    r'(?i)\b(?:stage|canary|develop|staging|dev|prod|localhost|qa[\s_-]*(?:bot|kit|hub))\b|'
    r'\b(?:ветк[аеуи]|стенде?|окружени[еяи]|сборк[аеуи]|прогон[ае]?|ретест[ае]?|branch|build)\b|'
    r'\bv\d+(?:\.\d+)*\b|\b(?!\d+\b)[0-9a-f]{8,40}\b|[a-z]+://|www\.|<[^>]+>|[\x00-\x08\x0b-\x1f]')
_CASE_LABELS={'pc':'ПК','web':'Браузер','mobile':'Мобильный браузер','app':'Приложение',
              'android':'Android','ios':'iOS','backend':'API'}


def case_text(value,limit=4000):
    if not isinstance(value,str) or history.SENSITIVE.search(value) or re.search(r'[\ud800-\udfff]',value):
        return ''
    value=one(value)
    return value if len(value.encode('utf-16-le'))<=limit*2 and not _INTERNAL.search(value) else ''


def case_steps(value):
    if isinstance(value,str):
        value=[s for s in value.splitlines() if s.strip()]
    if not isinstance(value,list) or not 1<=len(value)<=50:
        return []
    steps=[re.sub(r'^(?:\d+[.)]|[-*])\s+','',case_text(s,1000)) for s in value]
    return steps if all(steps) else []


def task_cases(report,facts,sources):
    """Keep a curated five on a supplement. Otherwise select complete distinct checks."""
    if facts.get('mode') in ('bug','regression','quick'):
        return {}
    checks={c['id']:c for c in report['checks']}
    order=facts.get('caseIds')
    saved={}
    for doc in reversed(sources):
        block=doc.get('testCases')
        if isinstance(block,dict) and isinstance(block.get('cases'),list) and len(block['cases'])==5:
            saved=block
            break
    if saved and order is None:
        candidates=saved['cases']
    else:
        if order is not None and (not isinstance(order,list) or len(order)!=5 or
                                  not all(isinstance(k,str) and k in checks for k in order)):
            return {}
        candidates=[]
        plan={p['id']:p for p in facts.get('plan',[])}
        for key in order if order is not None else checks:
            c=checks[key]
            if not any(cell['status'] in ('pass','fail','partial') for cell in c['cells'].values()):
                continue
            spec=plan.get(key,{})
            candidates.append(dict(id=key,title=c['name'],steps=c.get('actions'),expected=c.get('expected'),
                                   role=c.get('role') or spec.get('role'),
                                   precondition=c.get('precondition') or spec.get('precondition')))
    selected=[]
    for row in candidates:
        if not isinstance(row,dict) or not isinstance(row.get('id'),str) or row['id'] not in checks:
            continue
        title=case_text(row.get('title'),500)
        steps=case_steps(row.get('steps'))
        expected=case_text(row.get('expected'))
        if not title or not steps or not expected:
            continue
        prefix=[case_text(row[k]) for k in ('role','precondition') if row.get(k)]
        if not all(prefix):
            continue
        if any(c['id']==row['id'] or c['title'].casefold()==title.casefold() or
               (' '.join([*c['steps'],c['expected']]).casefold()==' '.join([*steps,expected]).casefold()
                and conditions==prefix)
               for c,conditions in selected):
            continue
        selected.append((dict(id=row['id'],title=title,steps=steps,expected=expected),prefix))
        if len(selected)==5:
            break
    if len(selected)!=5:
        return {}
    common=[s for s in selected[0][1] if all(s in conditions for _,conditions in selected)]
    prep=case_text(facts.get('casePreparation',saved.get('preparation',' '.join(common))))
    if not prep and 'casePreparation' in facts:
        return {}
    distinct=set()
    for c,conditions in selected:
        extra=[s for s in conditions if s not in prep]
        if extra:
            c['steps'][:0]=[s if s.endswith(('.','?','!')) else s+'.' for s in extra]
        distinct.add(' '.join([*c['steps'],c['expected']]).lower())
    if len(distinct)!=5:
        return {}
    result=dict(cases=[c for c,_ in selected])
    if prep:
        result['preparation']=prep
    return result


def bug_case(issue,original):
    """Use original observations only, including platform-specific differences."""
    name=case_text(issue.get('title'),500)
    number=issue.get('planfixId')
    if not name or name!=case_text(original.get('title'),500) or re.fullmatch(
            r'\[?(?:bug|баг|дефект)[\s:._\]-]*',name,re.I):
        return None
    if original.get('planfixId') and str(original['planfixId'])!=number:
        return None
    variants=original.get('variants') or {}
    devices=set(original.get('platforms') or [])
    if devices & {'android','ios'}:
        devices.add('app')
    if devices & {'pc','mobile'}:
        devices.add('web')
    common=variants.get('all',{})
    def parts(field,convert):
        base=convert(common.get(field) or original.get(field))
        values=[base] if base else []
        if not base and (common.get(field) or original.get(field)):
            return []
        for device,label in _CASE_LABELS.items():
            if device not in devices:
                continue
            raw=variants.get(device,{}).get(field)
            if not raw:
                continue
            specific=convert(raw)
            if not specific:
                return []
            if specific!=base:
                if isinstance(specific,list):
                    values.append([label+' — '+s for s in specific])
                else:
                    values.append(label+' — '+specific)
        return values
    steps=[s for group in parts('steps',case_steps) for s in group]
    actual=' '.join(parts('actual',case_text))
    expected=' '.join(parts('expected',case_text))
    if (not steps or len(steps)>100 or not actual or not expected or
            re.fullmatch(r'(?i)(исправлен[ао]?|не повторяется|не воспроизводится|пройдено|pass|fixed)[.!]?',actual)
            or max(len(text.encode('utf-16-le')) for text in (actual,expected))>16000):
        return None
    entry=dict(issueId=issue['id'],title=name,steps=steps,expected=expected,actual=actual)
    if number:
        entry['planfixId']=number
    return entry


def release_cases(report,facts,sources):
    """Build additional JSON for /test_cases without rendering or persisting Markdown."""
    private={report.get(k) for k in ('branch','frontend','backend')}
    private.update(s.get('branch') for b in report['issues'] for s in b.get('systems',[]))
    private={v.casefold() for v in private if isinstance(v,str) and len(v)>=4 and not v.isdecimal()}
    def contains_internal_text(entry):
        values=[*entry['steps'],entry['title'],entry['expected'],entry.get('actual','')]
        return any(key in text.casefold() for key in private for text in values)

    material=task_cases(report,facts,sources)
    if (any(key in material.get('preparation','').casefold() for key in private)
            or any(contains_internal_text(c) for c in material.get('cases',[]))):
        material={}
    originals={}
    for doc in sources:
        saved=doc.get('testCases') or {}
        by_id={b['issueId']:b for b in rows(saved,'bugs') if isinstance(b.get('issueId'),str)}
        for b in doc['items']:
            if b.get('kind')=='bug':
                originals.setdefault(b['id'],by_id.get(b['id'],b))
    bugs=[]
    for issue,raw in zip(report['issues'],facts.get('issues',[])):
        if raw.get('confirmed') is False:
            continue
        if issue.get('planfixId') and issue['planfixId']==report.get('task'):
            continue
        source=originals.get(issue['id'],issue)
        entry=bug_case(issue,source)
        if entry and not contains_internal_text(entry):
            bugs.append(entry)
    # Explicitly exclude ineligible material from the bot's legacy auto-extraction.
    if bugs or (not material and (report['issues'] or len(report['checks'])==5)):
        material['bugs']=bugs
    return material


def report(payload,platforms=None,*,retained=(),sources=()):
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
    recap=facts.get('recap',{})
    need(isinstance(recap,dict),'Проверьте recap.')
    # Free text is never an authoritative decision. Keep explanations separate.
    note=history.clean(recap.get('note',''))
    seen=set()
    def identity(obj,prefix,index):
        key=obj.get('id',f'{prefix}-{index+1:02d}')
        need(isinstance(key,str) and re.fullmatch(KEY,key) and key not in seen,'Проверьте ID и повторы.')
        seen.add(key)
        return key

    raw=rows(facts,'checks')
    need(raw,'Нужна хотя бы одна проверка.')
    if 'plan' in facts or facts.get('mode')=='full':
        need(all(c.get('id') for c in raw),'Для сверки с планом укажите исходные ID проверок.')
    checked=matrix([dict(c,id=identity(c,'C',i)) for i,c in enumerate(raw)])
    checks=result['checks']=[]
    for c in checked.values():
        need(not c.get('attachments') and not c.get('media'),'Вложения допустимы у бага или вопроса.')
        check=fields(c,('name','actions','expected','role','precondition'))
        need(check.get('name') and len(check['name'])<=500 and c['cells'],'Укажите имя проверки и результаты.')
        checks.append(dict(check,id=c['id'],cells=c['cells']))
    review,issues,result['retests']=evaluate(facts,platforms,checked,retained=retained)
    # The bot returns checks but does not expose the original plan on reread.
    expectations={x['id']:x.get('expected') for x in facts.get('plan',[])}
    for check in checks:
        expected=expectations.get(check['id'])
        if 'expected' not in check and has_text(expected):
            check['expected']=history.clean(expected)
    result['recap']=dict(decision=decision(facts,review,checks))
    # The bot accepts custom cell keys but only knows the Android family for
    # indexed retests on 17. Keep the local version gate above, then use its wire format.
    for entry in result['retests']:
        if entry['platform']=='a17':
            entry['platform']='android'
            entry['note']=' · '.join(filter(None,('Android 17',entry.get('note'))))
    # A separately tested physical phone may already occupy the generic column.
    generic=any('android' in check['cells'] for check in checks)
    for check in checks:
        cells=check['cells']
        if 'a17' in cells:
            cell=cells['a17']
            if not generic:
                cells['android']=cells.pop('a17')
            if cell.get('detail'):
                cell['detail']='Android 17 · '+cell['detail']
    if note:
        result['context']='\n'.join(filter(None,(result.get('context'),'Пояснение к проверке — '+note)))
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
                     (not item.get('criterion') or item['criterion'] in checked),'Проверьте название и criterion бага.')
                item.update(issues[key])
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
                if item.get('foundDuringDevelopment'):
                    status=('Найден и исправлен при разработке фичи.' if item['fixedDuringDevelopment']
                            else 'Найден при разработке фичи. Исправление не подтверждено полностью.')
                    item['summary']='\n'.join(filter(None,(status,item.get('summary'),item.get('developmentFix'))))
            for a in rows(src,'attachments'):
                attachment=fields(a,('file','label','device'))
                need(FILE.fullmatch(attachment.get('file','')) and attachment.setdefault('device','all') in DEVICES,
                     'Проверьте имя и устройство вложения.')
                item.setdefault('attachments',[]).append(attachment)
            output.append(item)
    materials=release_cases(result,facts,sources)
    if materials:
        result['testCases']=materials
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
                label='Ретест'
                if 'systemIndex' in entry:
                    label+=f' (система {entry["systemIndex"]+1})'
                add(label,' · '.join(entry[k] for k in ('time','build','platform','status','note') if k in entry))
    return '\n'.join(lines)+'\n'
