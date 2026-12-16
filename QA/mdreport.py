"""Pure Markdown contract and in-memory report assembly."""
from datetime import date
import re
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


def parse(text, task, tag=None, version=None, *, inbox=False):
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
            need('Описание' in v and ('Проверка' not in v or v['Проверка'] in checks),
                 'Проверьте связь бага с критерием '+key)
            if 'Платформы' in v:
                need(all(re.fullmatch(KEY,p.strip()) for p in v['Платформы'].split(',')),
                     'Некорректная платформа '+key)
    return meta, sections


def one(value):
    return ' '.join(str(value).split())


def field(key, value):
    if value is None or not str(value).strip():
        return []
    parts = [s.strip() for s in str(value).splitlines() if s.strip()] if key in MULTI else [one(value)]
    return [f'- {key}: {parts[0]}', *('  '+s for s in parts[1:])]


def observation(entry):
    return ' · '.join(one(entry[k]) for k in ('time','platform','build','status','note'))


def render(d, version, *, inbox=False):
    recap = d.get('recap',{})
    decision = recap.get('decision') or d.get('decision','')
    verdict = d.get('verdict','other')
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
                        ('Ветка',None if d.get('branch')=='Не подтверждена' else d.get('branch')),
                        ('Frontend',d.get('frontend')),('Backend',d.get('backend'))]:
        lines.extend(field(label,value))
    for c in d['checks']:
        lines.extend(['',f"## Проверка {c['id']} · {one(c['name'])}",''])
        for label,key in [('Роль','role'),('Условия','precondition'),('Шаги','actions'),('Ожидание','expected')]:
            lines.extend(field(label,c.get(key)))
        cells = c.get('cells',{})
        statuses = [f"{p}={cells.get(p,{}).get('status','unknown')}" for p in dict.fromkeys([*d.get('platforms',[]),*cells])]
        lines.extend(field('Платформы',', '.join(statuses)))
        if 'smoke' in c:
            lines.extend(field('Смоук','да' if c['smoke'] else 'нет'))
    for b in d.get('issues',[]):
        kind = 'Техническое' if b.get('technical') else 'Попутно' if b.get('incidental') else 'Баг'
        lines.extend(['',f"## {kind} {b['id']} · {one(b['title'])}",''])
        description = [b['summary']]
        for key,v in b.get('variants',{}).items():
            if key != 'all':
                description.append({'web':'Веб','app':'Приложение'}.get(key,key))
            description.extend(f'{i}. {step}' for i,step in enumerate(v['steps'],1))
            description.extend(['Ожидалось · '+v['expected'],'Факт · '+v['actual'],'Проверено · '+v['reproduced']])
        description.extend('Ретест · '+observation(t) for t in d.get('retests',[]) if t['bug']==b['id'])
        for label,value in [('Проверка',b.get('criterion')),('Описание','\n'.join(description)),
                            ('Платформы',', '.join(b.get('platforms',[]))),('Важность',b.get('severity')),('Приоритет',b.get('priority'))]:
            lines.extend(field(label,value))
    result = '\n'.join(lines)+'\n'
    parse(decode(result.encode()),d['task'],d['release'],version,inbox=inbox)
    return result



def assemble(facts,task,tag,version,platforms=None,*,inbox=False):
    need(inbox or task and tag,'Укажите задачу и релиз для изменения отчёта')
    need(isinstance(facts,dict) and str(facts.get('task',task))==str(task)
         and facts.get('release',tag)==tag,'Проверьте задачу и точный тег входных данных')
    need(facts.get('title') and facts.get('date') and facts.get('checks'),
         'Нужны название, дата и фактические проверки')
    d = dict(facts,task=task,release=tag)
    if platforms:
        need(set(d.get('platforms',[]))<=set(platforms),'Факты вне заданного охвата')
        d['platforms']=platforms
    for check in d['checks']:
        need(re.fullmatch(KEY,check['id']) and check['name'].strip() and check.get('cells'),
             'Для каждой проверки нужны ID, название и результаты по платформам')
        need(str(check.get('task',task))==str(task) and check.get('release',tag)==tag,
             'Посторонняя задача или релиз в проверке')
        for p,cell in check['cells'].items():
            need(re.fullmatch(KEY,p) and cell['status'] in STATES,'Проверьте платформу и статус')
            need(not platforms or p in platforms,'Проверка вне заданного охвата')
    for bug in d.get('issues',[]):
        need(re.fullmatch(KEY,bug['id']) and bug['title'].strip() and bug['summary'].strip(),'Проверьте описание бага')
        need(str(bug.get('task',task))==str(task) and bug.get('release',tag)==tag,
             'Посторонняя задача или релиз в баге')
        need(not (bug.get('incidental') and bug.get('technical')),'Проверьте тип замечания')
        need(bug.get('criterion') or bug.get('incidental') or bug.get('technical'),'Свяжите баг с критерием')
        need(not platforms or set(bug.get('platforms',[]))<=set(platforms),'Баг вне заданного охвата')
    return render(d,version,inbox=inbox)


def parts(text,sections):
    lines = text.split('\n')
    starts = [(k,v[2]) for k,v in sections.items()]
    fragments = {}
    for i,(key,pos) in enumerate(starts):
        end = starts[i+1][1] if i+1<len(starts) else len(lines)
        fragments[key]='\n'.join(lines[pos:end]).rstrip()
    return '\n'.join(lines[:starts[0][1]]).rstrip(),fragments


def merge(current,proposed,task,tag):
    """A full review replaces the summary, retaining unmentioned cases and issue history."""
    _,old=parse(current,task,tag)
    _,new=parse(proposed,task,tag)
    _,combined=parts(current,old)
    header,updates=parts(proposed,new)
    for key,fragment in updates.items():
        if key in old:
            need((old[key][0]=='Проверка')==(new[key][0]=='Проверка'),'Изменилось назначение ID')
            previous=[line for line in combined[key].splitlines() if line.startswith('  Ретест · ')]
            if previous:
                lines=fragment.splitlines()
                pos=description_end(lines)
                lines[pos:pos]=[entry for entry in previous if entry not in lines]
                fragment='\n'.join(lines)
        combined[key]=fragment
    result='\n\n'.join([header,*combined.values()])+'\n'
    parse(result,task,tag)
    return result


def description_end(lines):
    index=next(i for i,line in enumerate(lines) if line.startswith('- Описание: '))+1
    while index<len(lines) and (lines[index].startswith('  ') or not lines[index].strip()):
        index+=1
    while not lines[index-1].strip():
        index-=1
    return index
