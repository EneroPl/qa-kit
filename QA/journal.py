"""QA Journal v1. Structured, in-memory observations only. No file or network I/O."""
from copy import deepcopy
import json
import re
import secrets
import time
import unicodedata

import history
import mdreport as md
import qa
from qa import need

LIMIT = 512 * 1024
RUN = r'[a-f0-9]{16}'
REPORT = r'[a-f0-9]{32}'
MODES = ('full','quick','bug','supplement','regression')
KINDS = ('scope','plan','change','setup','action','observe','gap','decision','cleanup','delivery')
ORIGINS = ('manual','driver','test','user','kit','summary')
FIELDS = {'case','platform','at','effect','source','status','attempt','systemIndex',
          'bug','evidence','system','phase','kind','origin','text'}
META = {'schema','run','mode','skill','started','sources','events'}
FINAL = {'report','ended','complete'}
PRIVATE = re.compile(
    r'(?i)https?://|www\.|[a-z]+://|(?:^|\s)(?:[\\/]{2}|/(?:[^ /]+/)+)|'
    r'[\x00-\x1f\x7f\ud800-\udfff]|<[/!a-z][^>]*>|'
    r'\b(?:bearer|authorization|cookie|passwd|password|secret|planfixauth|api[_-]?key|access[_-]?token|'
    r'пароль|токен|секрет|device[_-]?id|user[_-]?id|serial(?:number)?)(?:\s|[=:])|'
    r'@[\w-]+|\b(?:gh[pousr]_|github_pat_|sk-|qa_)[\w-]{12,}|eyJ[\w-]+\.[\w-]+\.|'
    r'[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]|'
    r'(?<!\w)(?:get|post|head|put|patch|options|delete)\s+/|HTTP/\d|'
    r'(?:^|\s)(?:host|content-type|user-agent|assistant|system|developer|user|ассистент|'
    r'пользователь|рассуждения|chain.of.thought)\s*:|'
    r'(?:ключ доступа|код привязки|telegram[_ ]?id|chat[_ ]?id|imei|фио)\s*[:=]|'
    r'\bbasic\s+\S+|\\\\|&lt;/?[a-z]|!\[[^\]]*\]\(|'
    r'(?<!\w)(?:\d{1,3}\.){3}\d{1,3}(?!\w)|'
    r'(?:\+?\d[\s().-]*){10,15}(?!\d)|\b[a-z0-9_-]{42,}\b')
REVIEW = {'id','case','platform','finding','evidence','cause','prevention','verification'}


def now():
    return time.time_ns()//1_000_000


def matches(pattern,value):
    return isinstance(value,str) and re.fullmatch(pattern,value)


def safe(value):
    normalized=unicodedata.normalize('NFKC',value) if isinstance(value,str) else ''
    need(normalized.strip() and len(value)<=1000 and not history.SENSITIVE.search(normalized)
         and not PRIVATE.search(normalized),
         'В журнале нужен короткий текст без личных данных, разметки, ссылок и секретов.')
    return value


def identifier(value):
    need(matches(md.KEY,safe(value)),'Проверьте ID в журнале.')
    return value


def timestamp(value):
    need(type(value) is int and 0<value<10**13,'Проверьте время журнала в миллисекундах UTC.')
    return value


def valid_system(system):
    need(isinstance(system,dict) and set(system)<={'platform','deviceType','viewport',*history.FIELDS}
         and history.system(system)==system,'Сверьте неперсональные поля системы журнала.')
    for k,v in system.items():
        if k!='viewport':
            safe(v)


def validate_event(event,sources):
    need(isinstance(event,dict) and set(event)<=FIELDS and event.get('kind') in KINDS and
         event.get('origin') in ORIGINS,'Неизвестное событие журнала или источник.')
    safe(event.get('text'))
    for key in ('case','effect','source','bug','evidence'):
        if key in event:
            identifier(event[key])
    if 'source' in event:
        need(event['source'] in sources,'Нет ссылки на источник в журнале.')
    if 'platform' in event:
        need(event['platform'] in qa.PLATFORMS,'Проверьте платформу журнала.')
    if 'phase' in event:
        need(event['phase'] in ('transition','final'),'Уточните момент наблюдения.')
    for key,minimum in [('attempt',1),('systemIndex',0)]:
        if key in event:
            need(type(event[key]) is int and minimum<=event[key]<=1_000_000,'Проверьте номер попытки или системы.')
    if 'system' in event:
        valid_system(event['system'])
        if 'platform' in event:
            p=event['platform']
            s=event['system']
            need(s['platform']==history.platform(p) and (p not in qa.ANDROID_VERSIONS or
                 s.get('osVersion','').split('.')[0]==qa.ANDROID_VERSIONS[p]),'Система другого клиента.')
    if 'status' in event:
        need(event['status'] in md.STATES or event['status'] in qa.STATUSES,'Сверьте статус журнала.')
    kind=event['kind']
    if kind in ('plan','action','observe'):
        need('case' in event and 'platform' in event,'Для действия укажите сценарий и платформу.')
    if kind in ('plan','observe'):
        need('effect' in event,'Укажите ID проверяемого признака.')
    if kind=='observe':
        need('status' in event,'Нужен результат наблюдения.')


def validate(doc,*,final=False):
    required=META | (FINAL if final else set())
    need(isinstance(doc,dict) and required<=doc.keys()<=required|{'base','task'} and
         type(doc['schema']) is int and doc['schema']==1 and matches(RUN,doc['run'])
         and doc['mode'] in MODES and matches(r'\d{1,4}\.\d{1,4}\.\d{1,4}',doc['skill']),
         'Проверьте схему, режим и версию журнала.')
    if 'base' in doc:
        need(matches(REPORT,doc['base']),'Неизвестный ID исходного отчёта.')
    if 'task' in doc:
        need(matches(md.TASK,doc['task']),'Ожидается номер основной задачи.')
    start=timestamp(doc['started'])
    end=timestamp(doc['ended']) if final else now()
    need(end>=start,'Дата начала позже конца прогона.')
    if final:
        need(matches(REPORT,doc['report']) and type(doc['complete']) is bool,'Неверная привязка журнала.')
    sources=set()
    for src in md.rows(doc,'sources'):
        need({'id','label'}<=src.keys()<={'id','label','revision'} and identifier(src['id']) not in sources,
             'Проверьте ID и поля источников журнала.')
        safe(src['label'])
        if 'revision' in src:
            safe(src['revision'])
        sources.add(src['id'])
    events=doc['events']
    need(isinstance(events,list) and len(events)<=3000,'В журнале допустимо до 3000 событий.')
    last=start
    for e in events:
        validate_event(e,sources)
        if 'at' in e:
            need(last<=timestamp(e['at'])<=end,'События выходят за границы прогона или перепутаны.')
            last=e['at']
    need(len(json.dumps(doc,ensure_ascii=False,separators=(',',':')).encode())<=LIMIT,
         'Журнал превышает 512 КиБ. Сократите текст без потери наблюдений.')
    return doc


def start(mode,*,sources=(),base=None,task=None,plan=()):
    log=dict(schema=1,run=secrets.token_hex(8),mode=mode,started=now(),events=[],
             skill=(qa.ROOT/'qa-acceptance'/'VERSION').read_text('ascii').strip(),sources=deepcopy(list(sources)))
    if base is not None:
        log['base']=base
    if task is not None:
        log['task']=str(task)
    add_plan(log,plan)
    return validate(log)


def add_plan(log,plan):
    """Record new criteria at their actual point of discovery, without rewriting earlier events."""
    need(isinstance(plan,(list,tuple)) and all(isinstance(row,dict) for row in plan),
         'Для плана журнала нужен список условий.')
    events=[]
    batch=dict(log,events=events)
    for row in plan:
        scope=row.get('platforms')
        need(isinstance(scope,list) and scope,'Укажите платформы исходного плана.')
        need('expected' not in row or md.has_text(row['expected']),
             'При неясном требовании опустите expected и укажите пробел в basis.')
        effects=md.rows(row,'effects')
        specs=[('main',row)]
        specs.extend((identifier(extra.get('id')),extra) for extra in effects)
        conditions=' · '.join(safe(row[k]) for k in ('role','precondition') if row.get(k))
        for p in scope:
            ref=dict(case=identifier(row.get('id')),platform=p)
            if 'source' in row:
                ref['source']=row['source']
            ref.update({k:row[k] for k in ('systemIndex','bug') if k in row})
            if conditions:
                record(batch,'scope',conditions,**ref)
            if p in row.get('na',{}):
                record(batch,'scope',row['na'][p],status='na',**ref)
                continue
            if 'expected' not in row:
                need(not effects,'Отделите проверяемые эффекты от открытого требования.')
                record(batch,'gap',row.get('basis') or 'Не определено ожидание по требованию.',
                       effect='main',status='unknown',**ref)
                continue
            for effect,spec in specs:
                if p not in spec.get('platforms',scope):
                    continue
                fields=dict(ref,effect=effect)
                if 'source' in spec:
                    fields['source']=spec['source']
                need('source' in fields,'Укажите источник ожидания '+ref['case']+'/'+p+'.')
                if 'basis' in spec:
                    record(batch,'scope',spec['basis'],**fields)
                record(batch,'plan',spec.get('expected'),phase=spec.get('phase','final'),**fields)
    log['events'].extend(events)


def record(log,kind,text,*,origin='manual',**fields):
    """Call at the actual boundary. Imported summaries have no fabricated timestamp."""
    event=dict(kind=kind,text=text,origin=origin,**deepcopy(fields))
    if origin!='summary':
        event.setdefault('at',now())
    validate_event(event,{s['id'] for s in log['sources']})
    log['events'].append(event)


def perform(log,action,text,*,case,platform,attempt=1,**fields):
    """Call the test action exactly once. Do not retain any return value or exception."""
    ref=dict(case=case,platform=platform,attempt=attempt,**fields)
    record(log,'action',text,origin='driver',**ref)
    try:
        return action()
    except Exception:
        record(log,'gap','Действие прервано. Нужна новая попытка.',origin='driver',**ref)
        raise


def measure(log,probe,*,case,platform,effect,phase,attempt=1,**fields):
    """Call a read-only UI or API probe once. Return its bool without recording raw output."""
    ref=dict(case=case,platform=platform,effect=effect,attempt=attempt,phase=phase,**fields)
    try:
        ok=probe()
        need(type(ok) is bool,'Наблюдение должно вернуть bool.')
    except Exception:
        record(log,'gap','Измерение не завершено.',origin='driver',**ref)
        raise
    record(log,'observe','Ожидание подтверждено.' if ok else 'Ожидание нарушено.',
           status='pass' if ok else 'fail',origin='driver',**ref)
    return ok


def validate_review(row):
    need(isinstance(row,dict) and row.keys()==REVIEW and matches(RUN,row['id'])
         and identifier(row['case']) and row['platform'] in qa.PLATFORMS,'Проверьте поля разбора.')
    for value in row.values():
        safe(value)
    return row


def unit(event):
    return event.get('case'),event.get('platform'),event.get('bug'),event.get('systemIndex')


def units(facts,report):
    """Only this run's matrix and attempts. A supplement must never replay the base."""
    focused=facts.get('mode')=='bug' or facts.get('mode')=='quick' and facts.get('retests')
    if focused:
        issues={b['id']:b for b in report['issues']}
        for raw,obs in zip(facts.get('retests',[]),report['retests']):
            b=issues[obs['bug']]
            fields=dict(case=b['criterion'],platform=raw['platform'],bug=b['id'])
            if 'systemIndex' in obs:
                fields['systemIndex']=obs['systemIndex']
            yield fields,obs['status'],raw
    supplied=md.matrix(facts['checks'])
    projected={row['id']:row for row in report['checks']}
    for key,c in supplied.items():
        if focused and 'adjacentTo' not in c:
            continue
        for p in c['cells']:
            cells=projected[key]['cells']
            wire='android' if p=='a17' and p not in cells else p
            yield dict(case=key,platform=p),cells[wire]['status'],None
    if not focused and facts.get('mode')!='supplement':
        for spec in facts.get('plan',[]):
            key=spec['id']
            for p in spec.get('platforms',facts.get('platforms',[])):
                if p not in supplied.get(key,{}).get('cells',{}):
                    yield dict(case=key,platform=p),'unknown',None


def observation_window(events,attempt,phase):
    """One trigger per attempt. A later close/reopen may prove only the final state."""
    actions=[i for i,e in enumerate(events) if e['kind']=='action' and e.get('attempt',1)==attempt]
    if not actions:
        return -1,-1
    if phase=='transition':
        boundary=next((i for i in range(actions[0]+1,len(events)) if events[i]['kind']=='action'
                       or (events[i]['kind']=='observe' and events[i].get('phase','final')=='final'
                           and events[i].get('attempt',1)==attempt)),len(events))
        return actions[0],boundary
    return actions[-1],len(events)


def assess(events,*,missing=None):
    """A later snapshot cannot verify a transition. Never join two attempts into a pass."""
    plans={}
    actions={}
    observations={}
    gaps=[]
    failures=[]
    changed=False
    last_attempt=0
    for n,e in enumerate(events):
        kind=e['kind']
        effect=e.get('effect')
        attempt=e.get('attempt',1)
        if kind in ('decision','delivery'):
            continue
        if kind=='change':
            changed=True
        if kind=='plan':
            need(effect not in plans or changed,'Изменение плана требует отдельного основания.')
            plans[effect]=(n,e)
            changed=False
        if kind=='action':
            need(attempt>=last_attempt,'Нарушен порядок попыток.')
            last_attempt=attempt
            actions[attempt]=n
        if kind=='observe':
            observations.setdefault((attempt,effect),[]).append((n,e))
            if e['status']=='fail' or e['status'] in md.REOPEN:
                failures.append((attempt,n))
        if kind=='gap':
            gaps.append((attempt,n,effect))
    reasons=[]
    if not plans:
        reasons.append('нет плана признаков')
    if not actions:
        reasons.append('нет действия')
    if any(attempt not in actions for attempt,_ in observations):
        reasons.append('есть наблюдения без соответствующей попытки')
    if any(a==last_attempt and k not in plans for a,_,k in gaps):
        reasons.append('пробел в текущей попытке')
    windows={phase:observation_window(events,last_attempt,phase) for phase in ('transition','final')}
    for effect,(pos,spec) in plans.items():
        cutoff=max([pos,*[n for a,n,k in gaps if a==last_attempt and k in (None,effect)]])
        action,end=windows[spec.get('phase','final')]
        relevant=[obs for i,obs in observations.get((last_attempt,effect),[])
                  if i>cutoff and pos<action<i<end and
                  obs.get('phase','final')==spec.get('phase','final') and
                  obs.get('source',spec.get('source'))==spec.get('source') and
                  obs['origin']!='summary' and spec['origin']!='summary' and 'at' in obs and 'at' in spec and
                  'at' in events[action] and events[action]['origin']!='summary']
        if not relevant and missing is not None:
            missing.append(effect)
        if not relevant or relevant[-1]['status']!='pass':
            reasons.append(effect+' — нет подтверждения в нужный момент')
    if failures:
        last_fail=max(i for _,i in failures)
        if events[last_fail].get('attempt',1)>=last_attempt or not any(
                last_fail<i<windows['transition'][0] and ev['kind']=='change'
                for i,ev in enumerate(events)):
            reasons.append('есть необъяснённое отклонение')
    return reasons


def check_effects(spec,events,platform):
    """Reconcile an explicit effect list with the plan captured before execution."""
    declared={}
    for effect in md.rows(spec,'effects'):
        if platform not in effect.get('platforms',[platform]):
            continue
        key=identifier(effect.get('id'))
        need(key not in declared and key!='main','Повторяется ID признака в плане.')
        declared[key]=effect
    if 'effects' in spec:
        declared['main']=spec
    recorded={e['effect']:e for e in events if e['kind']=='plan'}
    for key,expected in declared.items():
        observed=recorded.get(key,{})
        source=expected.get('source',spec.get('source'))
        need(observed.get('text')==safe(expected.get('expected')) and
             (source is None or observed.get('source')==source) and
             observed.get('phase','final')==expected.get('phase','final'),
             'В журнале отсутствует или изменён признак '+key+' из плана '+spec['id']+'.')


def check_failure(events,pos,spec,added,cases):
    """A failed observation must test its own requirement, in its own attempt and phase."""
    found=events[pos]
    key,p,effect=found['case'],found['platform'],found['effect']
    label=f'{key}/{p}/{effect}'
    plan_pos=next((i for i in range(pos-1,-1,-1) if events[i]['kind']=='plan'
                   and events[i]['effect']==effect),None)
    plan=events[plan_pos] if plan_pos is not None else None
    source=plan.get('source') if plan else None
    need(source and found.get('source',source)==source and
         plan.get('phase','final')==found.get('phase','final'),
         label+' — сверьте источник, признак и момент провала с планом.')
    action,end=observation_window(events[:pos],found.get('attempt',1),found.get('phase','final'))
    need(plan_pos<action<pos<=end and all(e['origin']!='summary' and 'at' in e for e in (plan,events[action],found)),
         label+' — проверьте действие, попытку и момент наблюдения. Переход фиксируется до следующего действия.')
    declared=spec if effect=='main' else next((e for e in md.rows(spec,'effects')
              if e.get('id')==effect and p in e.get('platforms',[p])),None)
    need(declared is not None or 'effects' not in spec,label+' — признак вне исходного плана.')
    if declared is not None:
        need(declared.get('source',spec.get('source',source))==source and
             declared.get('expected',plan['text'])==plan['text'] and
             ('phase' not in declared or declared['phase']==plan.get('phase','final')),
             label+' — ожидание или источник провала расходится с планом.')
    if (key,effect) in added or (source in cases and source!=key):
        previous=next((i for i in range(plan_pos-1,-1,-1) if events[i]['kind']=='plan'
                       and events[i]['effect']==effect),-1)
        need(any(e['kind'] in ('scope','change') and e.get('source')==source and
                 e.get('effect')==effect for e in events[previous+1:action]),
             label+' — для нового сценария или ссылки на другую проверку укажите основание '
             'для этой роли, сессии и действия в scope с source и effect. Если правило неясно, '
             'сохраните наблюдение и уточните требование до регистрации.')


def compatible(source,observed):
    """Only compare measured fields shared by a bug and this device."""
    for key in ('platform','deviceType','model','browser','os','osVersion'):
        a,b=source.get(key),observed.get(key)
        if not a or not b or 'unknown' in (a,b):
            continue
        if key=='osVersion' and observed.get('platform')=='android' and (a.isdecimal() or b.isdecimal()):
            a,b=a.split('.')[0],b.split('.')[0]
        if a.casefold()!=b.casefold():
            return False
    return True


def prepare(payload,report,*,base=None):
    """Verify before the report POST. A failed upload cannot change an accepted report."""
    if 'journal' not in payload or payload['journal'] is False:
        return None
    log=validate(deepcopy(payload['journal']))
    facts=payload.get('facts')
    need(isinstance(facts,dict),'Журнал передаётся рядом с facts.')
    need(log['mode']==facts.get('mode') and
         log['skill']==(qa.ROOT/'qa-acceptance'/'VERSION').read_text('ascii').strip(),
         'Режим или версия журнала расходятся с проверкой.')
    for key,value in [('task',report.get('task')),('base',base)]:
        if value is not None:
            need(log.get(key,value)==value,'Привязка журнала расходится с проверкой.')
            log[key]=value
    groups={}
    results={}
    for fields,status,raw in units(facts,report):
        results[unit(fields)]=(fields,status,raw)
    # For a shared matrix cell, verify each actual device independently.
    devices={}
    for e in log['events']:
        if 'case' in e and 'systemIndex' in e and 'bug' not in e:
            devices.setdefault((e['case'],e.get('platform'),None,None),set()).add(e['systemIndex'])
    for key,indexes in devices.items():
        need(key in results,'Индекс системы вне текущего охвата.')
        fields,status,raw=results.pop(key)
        for index in sorted(indexes):
            scoped=dict(fields,systemIndex=index)
            results[unit(scoped)]=(scoped,status,raw)
    for event in log['events']:
        need(event['kind'] not in ('delivery','decision'),'Итог и квитанцию записывает клиент.')
        if 'case' in event:
            key=unit(event)
            need(key in results,'Журнал содержит сценарий или конфигурацию вне текущей проверки.')
            groups.setdefault(key,[]).append(event)
    links=md.failure_links(report)
    cards={row['id']:row for row in report['issues']}
    planned={spec['id']:spec for spec in md.rows(facts,'plan')}
    adjacent={row['id']:row['adjacentTo'] for row in md.rows(facts,'checks') if 'adjacentTo' in row}
    cases={key[0] for key in results}
    # Drivers can record their original checks just in time. A later timestamp
    # alone is not proof of a changed requirement.
    added=set()
    started=changed=False
    known=set()
    for event in log['events']:
        if event['kind']=='action':
            started=True
        if event['kind']=='change' and started:
            changed=True
        if event['kind']=='plan':
            pair=(event['case'],event['effect'])
            if changed and pair not in known:
                added.add(pair)
            else:
                known.add(pair)
    failed_units={}
    for key,(_,status,raw) in results.items():
        case,p,bug,index=key
        events=groups.get(key,[])
        if case in adjacent:
            link=adjacent[case]
            targets=[row for (_,client,item,i),(_,_,row) in results.items()
                     if item==link['bug'] and client==p and i is not None and i==link.get('systemIndex',i)]
            need(index is None and len(targets)==1,f'{case}/{p} — сверьте связь с исходной системой.')
            measured=targets[0].get('system')
            if measured:
                need(all(compatible(measured,e['system']) and
                         ('viewport' not in measured or e['system'].get('viewport',measured['viewport'])==measured['viewport'])
                         for e in events if 'system' in e),
                     f'{case}/{p} — другая конфигурация смежной проверки.')
        failures=[i for i,e in enumerate(events) if e['kind']=='observe'
                  and (e.get('status')=='fail' or e.get('status') in md.REOPEN)]
        if not failures:
            continue
        if status=='fail' or status in md.REOPEN:
            attempt=events[failures[-1]].get('attempt',1)
            for pos in failures:
                if events[pos].get('attempt',1)==attempt:
                    check_failure(events,pos,planned.get(case,{}),added,cases)
            ids=links.get((case,p),set())
            if bug:
                ids=ids & {bug}
            # A shared matrix column can combine a passing and a failing device.
            # Use the device of the failure, never the next attempt's setup.
            observed=next((e['system'] for e in reversed(events[:failures[-1]+1])
                           if 'system' in e and e['kind'] in ('observe','setup','action')),None)
            if observed:
                if raw and raw.get('system'):
                    need(compatible(raw['system'],observed),f'{case}/{p} — в журнале другая система ретеста.')
                else:
                    ids={item for item in ids if any(compatible(s,observed) for s in cards[item]['systems'])}
            need(ids,f'{case}/{p} — провал в журнале расходится с карточкой или системой воспроизведения.')
            failed_units[key]=ids
        else:
            # A prior attempt can fail before a documented change and a new test.
            later=events[failures[-1]+1:]
            need(status in ('pass','Исправлен') and any(e['kind']=='change' for e in later),
                 f'{case}/{p} — в журнале остался провал без соответствующего результата проверки.')
    failed_cells={key[:2] for key in failed_units}
    complete=bool(log['sources'] and results)
    builds=[]
    for name,label in [('frontend','Клиент'),('backend','API')]:
        if facts.get(name):
            try:
                builds.append(label+' · '+safe(facts[name]))
            except qa.Problem:
                complete=False
    if builds and sum(map(len,builds))<980:
        record(log,'setup',' / '.join(builds),origin='summary')
    for kind in ('scope','setup','cleanup'):
        if not any(e['kind']==kind and 'at' in e for e in log['events']):
            record(log,'gap','Нет записи этапа '+kind+'.',origin='summary')
            complete=False
    for key,(fields,status,raw) in results.items():
        events=groups.get(key,[])
        missing=[]
        reasons=assess(events,missing=missing)
        case,p,bug,index=key
        if status=='fail' or status in md.REOPEN:
            need(key in failed_units or (not bug and index is not None and (case,p) in failed_cells),
                 f'{case}/{p} — журнал не содержит наблюдения о провале на этой конфигурации.')
            if key not in failed_units:
                # The aggregate cell failed on another device. Preserve this device's own outcome.
                status='pass' if not reasons else 'unknown'
            elif missing and not any(e['kind']=='gap' for e in events):
                record(log,'gap','При подтверждённом дефекте остались непроверенные признаки — '+
                       ', '.join(missing[:5])+'.',origin='summary',**fields)
                complete=False
        if status in ('pass','Исправлен'):
            check_effects(planned.get(fields['case'],{}),events,fields['platform'])
            need(not reasons,'Нет оснований для положительного результата '+
                 fields['case']+'/'+fields['platform']+' — '+', '.join(reasons[:5])+'.')
        if status=='na' and any(e.get('status')=='na' and e['kind']=='scope' for e in events):
            record(log,'decision','Исключено из проверки по указанному основанию.',origin='kit',
                   status=status,**fields)
            continue
        if not all(e.get('source') for e in events if e['kind']=='plan'):
            complete=False
        if not any(e['kind']=='plan' for e in events) or not any(e['kind']=='action' for e in events):
            complete=False
        if status not in ('pass','Исправлен') and not any(
                e['kind']=='gap' or e.get('status')=='fail' or e.get('status') in md.REOPEN for e in events):
            record(log,'gap','Нет записи о результате или ограничении.',origin='summary',**fields)
            complete=False
        if raw and raw.get('system'):
            fields['system']=history.system(raw['system'])
        text='Итог по представленным фактам.'
        if case in adjacent:
            link=adjacent[case]
            text+=' Смежная проверка для '+identifier(link['bug'])+' — '+safe(link['reason'])
        if key in failed_units:
            text+=' Связанные баги — '+', '.join(sorted(failed_units[key]))+'.'
        if raw and 'attempts' in raw:
            text+=f" Проявлений {raw['occurrences']} из {raw['attempts']}."
        record(log,'decision',text,origin='kit',status=status,**fields)
    if any(e['kind']=='gap' or ('at' not in e and e['origin']!='summary') for e in log['events']):
        complete=False
    log['complete']=complete
    # Reserve the actual receipt and enforce limits before any write.
    finish(log,'0'*32)
    return log


def finish(log,report):
    result=deepcopy(log)
    result['report']=report
    if result.get('base')==report:
        # An unchanged supplement reuses the same report with a distinct run.
        result.pop('base')
    record(result,'delivery','Сохранение отчёта подтверждено.',origin='kit')
    result['ended']=now()
    return validate(result,final=True)


def summary(log):
    return dict(run=log['run'],complete=log['complete'],events=len(log['events']),
                gaps=sum(e['kind']=='gap' for e in log['events']))
