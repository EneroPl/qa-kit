"""One editable Markdown report per task. No network operations."""
from datetime import date
from hashlib import sha256
from pathlib import Path
import os
import re
import tempfile

import qa

LIMIT = 2 * 1024 * 1024
TASK = r'[1-9][0-9]{0,9}'
TAG = r'v[0-9]{1,6}(?:\.[0-9]{1,6}){1,3}(?:[-+][\w.-]{1,32})?'
KEY = r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}'
PART = re.compile(rf'## (Проверка|Баг|Попутно|Техническое) ({KEY}) · (.+)')
ALLOWED = {
    'QA': {'Задача','Версия','Релиз','Дата','Вердикт','Вывод','Ветка','Frontend','Backend'},
    'Проверка': {'Роль','Условия','Шаги','Ожидание','Платформы','Смоук'},
    'issue': {'Описание','Проверка','Приоритет','Важность','Платформы'},
}
MULTI = {'Условия','Шаги','Ожидание','Описание','Вывод'}
STATES = {'pass','fail','partial','na','unknown','note','blocked','skip'}
need = qa.need


def decode(raw):
    text = raw.decode('utf-8-sig').replace('\r\n','\n').replace('\r','\n')
    need(text.strip() and not re.search(r'[\x00-\x08\x0b-\x1f\x7f]',text),
         'Пустой Markdown или недопустимые управляющие символы')
    return text


def parse(text, task, tag=None, version=None):
    """Validate local drafts too. Only an exact numbered task and tag can go online."""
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
    need(meta.get('Задача') == task, 'В отчёте другая задача')
    if tag is not None:
        need(re.fullmatch(TASK,task) and re.fullmatch(TAG,tag) and meta.get('Релиз') == tag,
             'Не совпадает номер задачи или точный тег релиза')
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
            need('Описание' in v and ('Проверка' not in v or v['Проверка'] in checks),
                 'Проверьте связь бага с критерием '+key)
            if 'Платформы' in v:
                need(all(re.fullmatch(KEY,p.strip()) for p in v['Платформы'].split(',')),
                     'Некорректная платформа '+key)
    return meta, sections


def path_for(d):
    path = qa.report_folder(d)/(qa.code(d['task'])+'-Report.md')
    need(not path.is_symlink() and (not path.exists() or path.is_file()), 'Проверьте путь Markdown')
    return path


def one(value):
    return ' '.join(str(value).split())


def field(key, value):
    if value is None or not str(value).strip():
        return []
    parts = [s.strip() for s in str(value).splitlines() if s.strip()] if key in MULTI else [one(value)]
    return [f'- {key}: {parts[0]}', *('  '+s for s in parts[1:])]


def observation(entry):
    return ' · '.join(one(entry[k]) for k in ('time','platform','build','status','note'))


def render(d, version):
    recap = d.get('recap',{})
    decision = recap.get('decision') or d.get('decision','')
    verdict = d.get('verdict') or {'принять':'ok','на доработку':'fix'}.get(one(decision).lower(),'other')
    notes = [decision,d.get('summary'),recap.get('scope'),recap.get('success'),recap.get('gaps')]
    for q in d.get('questions',[]):
        notes.append('Вопрос дизайнеру · '+(' '.join([q['text'],q.get('reason','')]) if isinstance(q,dict) else q))
    for c in d['checks']:
        for platform,cell in c.get('cells',{}).items():
            if cell.get('detail'):
                notes.append(f"{c['id']} · {platform} · {cell['detail']}")
    lines = ['# QA · '+one(d['title']), '']
    for label,value in [('Задача',d['task']),('Версия',version),('Релиз',d.get('release')),
                        ('Дата',d['date']),('Вердикт',verdict),('Вывод','\n'.join(filter(None,notes))),
                        ('Ветка',None if d['branch']=='Не подтверждена' else d['branch']),
                        ('Frontend',d.get('frontend')),('Backend',d.get('backend'))]:
        lines.extend(field(label,value))
    for c in d['checks']:
        lines.extend(['',f"## Проверка {c['id']} · {one(c['name'])}",''])
        for label,key in [('Роль','role'),('Условия','precondition'),('Шаги','actions'),('Ожидание','expected')]:
            lines.extend(field(label,c.get(key)))
        cells = c.get('cells',{})
        statuses = [f"{p}={cells.get(p,{}).get('status','unknown')}" for p in dict.fromkeys([*d['platforms'],*cells])]
        lines.extend(field('Платформы',', '.join(statuses)))
        if 'smoke' in c:
            lines.extend(field('Смоук','да' if c['smoke'] else 'нет'))
    for b in d['issues']:
        kind = 'Техническое' if b.get('technical') else 'Попутно' if b.get('incidental') else 'Баг'
        lines.extend(['',f"## {kind} {b['id']} · {one(b['title'])}",''])
        description = [b['summary']]
        for key,v in b['variants'].items():
            if key != 'all':
                description.append({'web':'Веб','app':'Приложение'}.get(key,key))
            description.extend(f'{i}. {step}' for i,step in enumerate(v['steps'],1))
            description.extend(['Ожидалось · '+v['expected'],'Факт · '+v['actual'],'Проверено · '+v['reproduced']])
        description.extend('Ретест · '+observation(t) for t in d['retests'] if t['bug']==b['id'])
        for label,value in [('Проверка',b['criterion']),('Описание','\n'.join(description)),
                            ('Платформы',', '.join(b['platforms'])),('Важность',b['severity']),('Приоритет',b['priority'])]:
            lines.extend(field(label,value))
    result = '\n'.join(lines)+'\n'
    parse(decode(result.encode()),d['task'])
    return result


def replace(path, before, blob):
    """Compare again before committing, including an initially absent file."""
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        tmp = Path(temp)/'new'
        tmp.write_bytes(blob)
        need(not path.is_symlink() and (path.read_bytes() if path.exists() else None)==before,
             'Файл изменился во время записи')
        os.replace(tmp,path)


def commit(path, before, text, d=None):
    blob = text.encode('utf8')
    if before != blob:
        replace(path,before,blob)
    if d is not None:
        try:
            qa.write_source(d)
        except Exception:
            if before is not None:
                replace(path,blob,before)
            elif path.read_bytes()==blob:
                path.unlink()
            raise
    print(path)


def build(d, existing=False, requested=None, reviewed=False):
    path = path_for(d)
    before = path.read_bytes() if path.exists() else None
    legacy = qa.report_path(d) if before is None else None
    need(not existing or before is not None or legacy.is_file(), 'Нет отчёта для обновления')
    if before is not None:
        meta,_ = parse(decode(before),d['task'])
        version = int(meta['Версия'])
        need(requested is None or requested==version, 'При правке версия не меняется')
    else:
        old = re.search(r'-Report-v([0-9]+)\.html$',legacy.name) if legacy.is_file() else None
        version = requested if requested is not None else int(old[1]) if old else 1
    content = render(qa.report_data(d),version)
    if before is not None:
        old_hash = d.get('markdownHash')
        if decode(before)!=content and old_hash!=sha256(decode(before).encode()).hexdigest():
            need(reviewed,'В Markdown есть отдельные правки. Сверьте их с исходными данными до пересборки.')
            backup = qa.source(d['task']).parent/'versions'/(sha256(before).hexdigest()+'.json')
            qa.save(backup,dict(markdown=decode(before)))
    d['markdownHash'] = sha256(content.encode()).hexdigest()
    commit(path,before,content,d)


def update_bug(task,d,item):
    import history
    meta = d or {'task':task,'title':''}
    path = path_for(meta)
    if not path.exists():
        need(d and qa.report_path(meta).is_file(),'Нет отчёта. Сохраните наблюдение через record.')
        need(any(b['id']==item['bug'] and item['platform'] in b['platforms'] for b in d['issues']),
             'Платформа вне охвата бага')
        history.merge(d,dict(schema='yg-retest-1',task=task,entries=[item]))
        return build(d,existing=True)
    before = path.read_bytes()
    text = decode(before)
    header,sections = parse(text,task)
    key = item['bug']
    need(key in sections and sections[key][0] != 'Проверка','Не найдена карточка бага')
    _,values,index = sections[key]
    devices = [p.strip() for p in values.get('Платформы','').split(',') if p.strip()]
    need(not devices or item['platform'] in devices, 'Платформа вне охвата бага')
    if d:
        need((d.get('release') or None) == header.get('Релиз'), 'Сначала сверьте релиз Markdown с базой')
        registered = next((b for b in d['issues'] if b['id']==key),None)
        need(registered and registered['criterion']==values.get('Проверка') and item['platform'] in registered['platforms'],
             'Карточки в базе и Markdown расходятся')
        history.merge(d,dict(schema='yg-retest-1',task=task,entries=[item]))
    else:
        history.validate(dict(issues=[dict(id=key)],platforms=qa.PLATFORMS),item)
        need(not item['proof'],'Для хранения доказательств восстановите базу задачи')
    lines = text.split('\n')
    pos = next(i for i in range(index+1,len(lines)) if lines[i].startswith('- Описание: '))+1
    while pos<len(lines) and (lines[pos].startswith('  ') or not lines[pos].strip()):
        pos+=1
    while not lines[pos-1].strip():
        pos-=1
    lines.insert(pos,'  Ретест · '+observation(item))
    changed = '\n'.join(lines)
    parse(changed,task)
    if b'\r\n' in before:
        changed = changed.replace('\n','\r\n')
    if before.startswith(b'\xef\xbb\xbf'):
        changed = '\ufeff'+changed
    if d and d.get('markdownHash') == sha256(text.encode()).hexdigest():
        d['markdownHash'] = sha256(decode(changed.encode()).encode()).hexdigest()
    commit(path,before,changed,d)
