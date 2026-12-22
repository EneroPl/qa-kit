"""QA Bot observations, structured configurations and in-memory continuations."""
from copy import deepcopy
import re

from qa import ANDROID_VERSIONS as ANDROID, need

PLATFORMS = ('pc','mobile','android','ios','backend','unknown')
TYPES = ('desktop','phone','tablet','server','unknown')
FIELDS = ('model','os','osVersion','browser','browserVersion','appVersion','build',
          'environment','backendEnvironment','branch','locale')
SENSITIVE = re.compile(
    r'(?i)qa_[\w-]{32}\b|/open#|(?:^|\s)bearer\s+|(?:cookie|password|token|authorization|пароль)\s*[:=]|'
    r'[a-z]:[\\/]|/(?:home|users)/|data:[^\s,]*;base64,|\bbase64,|[\w.+-]+@[\w.-]+\.\w+')

def clean(value):
    need(isinstance(value,str) and not SENSITIVE.search(value),
         'Уберите из фактов ключи, контакты, личные пути, ссылки доступа и Base64.')
    return value.strip()


def platform(key):
    value='android' if key in ANDROID else key
    need(value in PLATFORMS,'Проверьте платформу воспроизведения.')
    return value


def system(source):
    """Only non-identifying, explicitly observed properties may enter a report."""
    need(isinstance(source,dict),'Для каждой конфигурации нужен объект.')
    key=source.get('platform') or 'unknown'
    kind=source.get('deviceType') or 'unknown'
    need(kind in TYPES,'Проверьте тип устройства.')
    result=dict(platform=platform(key),deviceType=kind)
    for field in FIELDS:
        value=source.get(field)
        if value is not None and value!='':
            value=clean(value)
            need(len(value)<=240 and '\n' not in value and '\r' not in value and '://' not in value,
                 'Проверьте системные поля.')
            if value:
                result[field]=value
    if key in ANDROID:
        version=result.setdefault('osVersion',ANDROID[key])
        need(version.split('.')[0]==ANDROID[key],'Версия Android расходится с платформой.')
    if result.get('environment')=='custom':
        need(result.get('branch'),'Для custom укажите ветку.')
    if source.get('viewport') is not None:
        size=source['viewport']
        need(result['platform'] in ('pc','mobile') and isinstance(size,dict)
             and all(type(size.get(k)) is int and size[k]>0 for k in ('width','height')),
             'Для веба укажите ширину и высоту окна в CSS-пикселях.')
        result['viewport']={k:size[k] for k in ('width','height')}
    return result


def web_system(page,platform,**known):
    """Read only CSS dimensions and language from the already selected Playwright page."""
    need(platform in ('pc','mobile'),'Для браузера укажите pc или mobile.')
    observed=page.evaluate('() => ({width: innerWidth, height: innerHeight, locale: navigator.language})')
    return system({**known,'platform':platform,'viewport':observed,'locale':observed.get('locale')})


def android_system(getprop,**known):
    """The caller supplies a reader bound to the tested device, never a serial number."""
    return system({**known,'platform':'android','os':'Android',
                   'model':getprop('ro.product.model'),'osVersion':getprop('ro.build.version.release')})


def systems(issue,configurations,scope=None):
    """Never infer a reproduction from the plan, variants or attachment labels."""
    declared=issue.get('platforms',[])
    records=issue.get('systems',[])
    refs=issue.get('observed',[])
    need(isinstance(declared,list) and isinstance(records,list) and isinstance(refs,list)
         and isinstance(configurations,dict) and all(isinstance(r,str) and r in configurations for r in refs),
         'Сверьте конфигурации воспроизведения.')
    rows=[]
    for record in records+[configurations[r] for r in refs]:
        row=system(record)
        if row not in rows:
            rows.append(row)
    for name in declared:
        key=platform(name)
        if not any(r['platform']==key and (name not in ANDROID or
                   r.get('osVersion','').split('.')[0]==ANDROID[name]) for r in rows):
            rows.append(system(dict(platform=name)))
    if not rows:
        rows=[system({})]
    need(len(rows)<=300,'Проверьте число конфигураций.')
    for row in rows:
        if scope and row['platform']!='unknown':
            allowed=row['platform'] in scope
            if row['platform']=='android':
                allowed |= any(ANDROID.get(p)==row.get('osVersion','').split('.')[0] for p in scope)
            need(allowed,'Конфигурация бага вне охвата прогона.')
    return dict(platforms=list(dict.fromkeys(r['platform'] for r in rows)),systems=rows)


def select(report,filters):
    """Apply the entire predicate to the same system. Questions never qualify."""
    need(isinstance(report,dict) and isinstance(report.get('items'),list)
         and set(filters)<=set(FIELDS)|{'platform','deviceType'},'Проверьте отчёт и фильтр.')
    result=[]
    for item in report['items']:
        if item.get('kind')!='bug':
            continue
        matches=[system(s) for s in item.get('systems',[])]
        matches=[s for s in matches if all(s.get(k)==v for k,v in filters.items())]
        if matches or not filters:
            row=dict(id=item['id'],title=clean(item['title']),systems=matches)
            for flag in ('foundDuringDevelopment','fixedDuringDevelopment'):
                if type(item.get(flag)) is bool:
                    row[flag]=item[flag]
            result.append(row)
    return result


# Continuations are assembled in memory from normalized QA Bot documents.
# There is no per-workspace report index or persisted draft.
LIMIT_NOTE=re.compile(r'исключ[её]н|не (?:провер|покры|тестир|вход|вош|включ)|вне (?:охвата|проверки)|пропущ|заблокир|не удалось|ограничен|нет доступ',re.I)
PROVENANCE='Допроверка по сценариям — '


def scenario_plan(check):
    """Only recover conditions actually present in a saved check."""
    cells=check['cells']
    result=dict(id=check['id'],platforms=list(cells))
    for k in ('role','precondition','expected','risk'):
        if check.get(k):
            result[k]=check[k]
    excluded={p:c['detail'] for p,c in cells.items() if c['status']=='na' and c.get('detail')}
    if excluded:
        result['na']=excluded
    return result


def restore(doc):
    """Reverse the public report.json projection, never infer a test from a bug."""
    import mdreport as md
    facts=dict(context=clean(doc.get('context','')),issues=[],questions=[],checks=[],retests=[])
    need(isinstance(doc.get('checks'),list) and doc['checks'] and isinstance(doc.get('items'),list),
         'В источнике нет матрицы или списка карточек. Нужны полные исходные данные.')
    by_id=md.matrix(doc['checks'])
    for c in by_id.values():
        need(c.get('name') and c['cells'],'Не хватает данных исходного сценария '+c['id'])
        # Undo the QA Kit Android 17 wire label before comparing plan cells.
        cells=c['cells']
        p='a17' if 'a17' in cells else 'android'
        if cells.get(p,{}).get('detail','').startswith('Android 17 · '):
            cell=cells.pop(p)
            cell['detail']=cell['detail'].removeprefix('Android 17 · ')
            cells['a17']=cell
        facts['checks'].append({k:v for k,v in c.items() if v})
    facts['plan']=deepcopy(doc.get('plan') or [scenario_plan(c) for c in facts['checks']])
    for raw in md.rows(doc,'items'):
        item=deepcopy(raw)
        kind=item.pop('kind',None)
        need(kind in ('bug','design','developer') and item.get('id'),'Не распознана исходная карточка.')
        if kind=='bug':
            if item.pop('foundDuringDevelopment',False):
                facts['featureDevelopment']=item['foundDuringDevelopment']=True
                # Strip generated lines only. The renderer adds them back exactly once.
                lines=item.get('summary','').splitlines()
                if lines and lines[0] in ('Найден и исправлен при разработке фичи.',
                                          'Найден при разработке фичи. Исправление не подтверждено полностью.'):
                    lines=lines[1:]
                    if lines and lines[-1]==item.get('developmentFix'):
                        lines.pop()
                    item['summary']='\n'.join(lines)
            item.pop('fixedDuringDevelopment',None)
            facts['issues'].append(item)
        else:
            item.update(to=kind,text=item.get('text') or item.get('title'),
                        reason=item.get('reason') or item.get('summary',''))
            facts['questions'].append(item)
    facts['retests']=deepcopy(md.rows(doc,'retests'))
    for bug in facts['issues']:
        saved=[row for row in facts['retests'] if row.get('bug')==bug['id']]
        nested=md.rows(bug,'retests')
        if not saved and nested:
            facts['retests'].extend(nested)
        elif nested:
            need(saved==nested,'Расходится история ретестов '+bug['id'])
        need(not bug.get('history') or saved or nested,'Нет структурированной истории ретеста '+bug['id'])
    for row in facts['retests']:
        if row.get('platform')=='android' and row.get('note','').startswith('Android 17 · '):
            row['platform']='a17'
            row['note']=row['note'].removeprefix('Android 17 · ')
    return facts


def keyed(rows,label):
    result={}
    for row in rows:
        key=row.get('id')
        need(isinstance(key,str) and key and key not in result,'Нужны уникальные ID '+label+'.')
        result[key]=row
    return result


def action_text(value):
    if isinstance(value,list):
        return '\n'.join(f'{i}. {s}' for i,s in enumerate(value,1))
    return value


def note_parts(value):
    return [v.strip() for v in re.split(r'\n+|(?<=[.!?])\s+',value) if v.strip()]


def combine(sources,fresh,options):
    """Merge by scenario/platform and by stable card ID. Never edit input facts."""
    import mdreport as md
    checks,plan,issues,questions={},{},{},{}
    context=[]
    retests=[]
    retained=set()
    updates={}
    base=sources[0]
    prior=restore(base)
    if 'plan' in options:
        prior['plan']=deepcopy(md.rows(options,'plan'))
        need(prior['plan'],'Исходный план пуст.')
    parts=[prior]+[restore(d) for d in sources[1:]]+[deepcopy(fresh)]
    development=False
    changed=len(sources)>1
    for part in parts:
        incoming=part is parts[-1]
        if incoming:
            before=deepcopy((checks,plan,issues,questions,retests,context))
        development |= part.get('featureDevelopment') is True
        batch=md.matrix(md.rows(part,'checks'))
        supplied=keyed(md.rows(part,'plan'),'плана')
        if incoming:
            need(batch and any(c['cells'] for c in batch.values()),'Нужны факты допроверки.')
        for key,c in batch.items():
            need(c['cells'],'Нет результата по '+key)
            if key not in checks:
                need(c.get('name'),'Укажите название нового сценария '+key)
                checks[key]=dict(id=key,cells={})
            current=checks[key]
            for field in ('name','role','precondition','actions','expected','risk'):
                if c.get(field):
                    existing=current.get(field)
                    need(not existing or action_text(existing)==action_text(c[field]),
                         'Различаются условия одного ID. Сверьте '+key+' / '+field+'.')
                    if not existing:
                        current[field]=c[field]
            for p,cell in c['cells'].items():
                if incoming:
                    need(cell.get('detail'),'Укажите наблюдение '+key+'/'+p)
                    updates.setdefault(key,set()).add(p)
                current['cells'][p]=cell
                if key in plan and cell['status']!='na':
                    plan[key].get('na',{}).pop(p,None)
        # Preserve unexecuted platforms and planned scenarios even when only
        # one cell was retested. A new exclusion needs its own justification.
        for key in dict.fromkeys([*supplied,*batch]):
            spec=supplied.get(key,{})
            row=plan.setdefault(key,dict(id=key,platforms=[]))
            for field in ('role','precondition','risk','expected'):
                value=spec.get(field) or checks.get(key,{}).get(field)
                if value:
                    need(not row.get(field) or row[field]==value,'Конфликт исходного плана '+key+' / '+field+'.')
                    row[field]=value
            clients=spec.get('platforms',part.get('platforms',[]) if key in supplied else [])
            need(isinstance(clients,list),'Сверьте платформы плана '+key)
            for p in [*clients,*batch.get(key,{}).get('cells',{})]:
                if p not in row['platforms']:
                    row['platforms'].append(p)
            if spec.get('na'):
                row.setdefault('na',{}).update(spec['na'])
        for group,target in (('issues',issues),('questions',questions)):
            for key,item in keyed(md.rows(part,group),group).items():
                if group=='issues' and item.get('observed'):
                    item.update(systems(item,part.get('configurations',{})))
                    item.pop('observed')
                if key not in target:
                    target[key]=item
                else:
                    existing=target[key]
                    # Never let a local B-01 overwrite an unrelated B-01 or
                    # reorder a systemIndex assigned in the original report.
                    for field in ('criterion','title','text','to','planfixId','systems','platforms'):
                        if field in item and item[field] and existing.get(field):
                            need(item[field]==existing[field],'Конфликт карточки '+key+' / '+field+'. Сверьте ID.')
                    for field,value in item.items():
                        if field not in ('attachments','history','retests') and value:
                            if field=='variants':
                                existing.setdefault(field,{}).update(value)
                            else:
                                existing[field]=value
                    existing.setdefault('attachments',[]).extend(md.rows(item,'attachments'))
                card=target[key]
                unique=[]
                for a in md.rows(card,'attachments'):
                    if a not in unique:
                        unique.append(a)
                if unique:
                    card['attachments']=unique
                else:
                    card.pop('attachments',None)
        for row in md.rows(part,'retests'):
            # The bot serializes status and systemIndex, not local evidence flags.
            # Do not drop a reopen after a fix just because an older note matched.
            if incoming:
                md.verify_fix(row)
            previous=next((r for r in reversed(retests) if r.get('bug')==row.get('bug')
                           and r.get('platform')==row.get('platform') and
                           r.get('systemIndex',0)==row.get('systemIndex',0)),None)
            if previous is None or any(previous.get(f)!=row.get(f) for f in ('time','status','build','note')):
                retests.append(row)
                if not incoming:
                    retained.add(id(row))
        notes=clean(part.get('context','')).splitlines()
        if part.get('recap',{}).get('note'):
            notes.append('Пояснение к проверке — '+clean(part['recap']['note']))
        for line in notes:
            if line and line not in context:
                context.append(line)
    need(set(checks).isdisjoint(issues) and set(checks).isdisjoint(questions) and set(issues).isdisjoint(questions),
         'Совпадают ID проверок, багов или вопросов.')
    changed |= before!=(checks,plan,issues,questions,retests,context)
    facts=dict(task=str(base['task']),release=str(base['rid']),mode='full',featureDevelopment=development,
               checks=list(checks.values()),plan=list(plan.values()),issues=list(issues.values()),
               questions=list(questions.values()),retests=retests,context='\n'.join(context))
    for field in ('branch','frontend','backend'):
        if base.get(field):
            facts[field]=base[field]
    return facts,retained,updates,changed


def incomplete(sources,facts,coverage,options):
    """A projection may omit an entire planned cell. Never silently promote to green."""
    missing=[]
    plan=keyed(facts['plan'],'плана')
    checks=keyed(facts['checks'],'проверок')
    for doc in sources:
        decision=doc.get('decision','')
        for key,p in re.findall(r'([\w.-]+)/([a-z][\w-]*)',decision):
            if p not in plan.get(key,{}).get('platforms',[]):
                missing.append(key+'/'+p+' отсутствует в плане и матрице')
        accepted=re.search(r'Пройдено (\d+) из (\d+) обязательных',decision)
        if accepted and int(accepted[2])>coverage['required']:
            missing.append('Число обязательных проверок меньше, чем в исходном решении.')
    for key,item in plan.items():
        if not item.get('expected') and any(v['status'] in ('pass','fail') for v in
                                              checks.get(key,{}).get('cells',{}).values()):
            missing.append(key+' — нет ожидания. Сверьте исходный план.')
    if coverage['verdict']=='ok' and 'plan' not in options:
        base=sources[0]
        decision=base.get('decision','')
        # No evidence that a previously unrepresented gap was addressed.
        if decision.startswith(('Приёмка остаётся открытой','Нужна доработка')) and not any(
            c['status'] not in ('pass','na') for row in base['checks'] for c in row['cells'].values()
        ) and not base.get('items'):
            missing.append('Не восстановлена причина прежнего решения. Сверьте исходный план.')
    return list(dict.fromkeys(missing))


def reconcile(facts,sources,updates,options):
    """Remove a resolved limitation, not the rest of the paragraph containing it."""
    checked=keyed(facts['checks'],'проверок')
    planned=keyed(facts['plan'],'плана')
    complete={key for key,c in checked.items() if c['cells'] and
              set(planned[key]['platforms'])==set(c['cells']) and
              all(cell.get('status') in ('pass','fail','na') and cell.get('detail') for cell in c['cells'].values())
              and any(cell['status'] in ('pass','fail') for cell in c['cells'].values())}
    resolved=options.get('resolved',{})
    need(isinstance(resolved,dict) and all(k in complete and isinstance(v,list) and
         all(isinstance(s,str) and len(s.strip())>=6 for s in v) for k,v in resolved.items()),
         'Для снятия ограничения укажите ID полностью проверенного сценария и точный текст пометки.')
    phrases={s.strip() for lines in resolved.values() for s in lines}
    removed=set()
    notes=[]
    touched=set(updates)|{c['id'] for doc in sources[1:] for c in doc['checks']}
    labels={x.casefold() for k in complete & touched for x in (k,checked[k]['name'])}
    simple=re.compile(r'(.+?)\s*(?:[—:–-]\s*)?(?:исключ[её]н[аоы]?|не проверен[аоы]?|пропущен[аоы]?)\.?',re.I)

    def revise(value):
        if not value:
            return value
        result=[]
        edited=False
        for line in value.splitlines():
            keep=[]
            for fragment in note_parts(line):
                match=simple.fullmatch(fragment) if LIMIT_NOTE.search(fragment) else None
                if fragment in phrases or (match and match[1].strip(' «»').casefold() in labels):
                    removed.add(fragment)
                    edited=True
                    continue
                if LIMIT_NOTE.search(fragment) and fragment not in notes:
                    notes.append(fragment)
                keep.append(fragment)
            if keep:
                result.append(' '.join(keep))
        return '\n'.join(result) if edited else value

    def field(record,key):
        if isinstance(record.get(key),str):
            record[key]=revise(record[key])
        elif isinstance(record.get(key),list) and key in ('steps','actions'):
            record[key]=[s for s in map(revise,record[key]) if s]

    field(facts,'context')
    for c in facts['checks']:
        for k in ('precondition','actions','expected'):
            field(c,k)
        for cell in c['cells'].values():
            field(cell,'detail')
    for p in facts['plan']:
        for k in ('precondition','expected'):
            field(p,k)
    for card in facts['issues']+facts['questions']:
        for record in (card,*card.get('variants',{}).values()):
            for k in ('summary','actual','expected','environment','reproduced','reason','steps'):
                field(record,k)
    for row in facts['retests']:
        field(row,'note')
    if updates or len(sources)>1 or removed:
        lines=[line for line in facts['context'].splitlines() if not line.startswith(PROVENANCE)]
        scope=', '.join(k+' ('+', '.join(sorted(v))+')' for k,v in updates.items())
        dates=', '.join(d['date'] for d in sources)
        lines.append(PROVENANCE+(scope or 'уточнение отчёта')+
                     '. Остальные результаты перенесены без повторного прогона. Источники от '+dates+'.')
        facts['context']='\n'.join(lines)
    return sorted(removed),notes
