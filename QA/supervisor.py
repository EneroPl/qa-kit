"""In-memory QA review protocol. The Codex reviewer makes judgements, the client checks the handoff."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
import sys
import time
import threading

import diagnostics
import isolated
import journal as j
import mdreport as md
import qa
from qa import need


def digest(value):
    # Change detection only. A digest cannot attest to the identity of the reviewer.
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()[:24]


def facts_of(data):
    return data.get('facts',data)


def mode_of(data):
    facts=facts_of(data)
    mode=facts.get('mode','full' if 'plan' in facts or 'verdict' in facts else 'quick')
    need('continuation' not in data or mode=='supplement','Для дополнения укажите mode=supplement.')
    need(mode in j.MODES,'Сверьте режим проверки.')
    return mode


def scope(data,source_ids=None):
    f=facts_of(data)
    inventory=f.get('audit',{}).get('inventory')
    if inventory is not None and source_ids is not None:
        inventory={k:inventory.get(k) for k in source_ids}
    return digest([mode_of(data),{k:f.get(k,data.get(k)) for k in ('task','title','branch','frontend','backend','platforms')},
                   inventory])


def review_facts(f):
    # Routing is checked separately by QA Bot and journal_io. Keep the actual prior risks.
    f={k:v for k,v in f.items() if k!='release'}
    audit=f.get('audit',{})
    if isinstance(audit.get('history'),dict):
        f['audit']=dict(audit,history={k:v for k,v in audit['history'].items() if k!='release'})
    return f


def plan_id(data,n):
    f=review_facts(facts_of(data))
    audit=f.get('audit',{})
    return digest([md.rows(f,'plan')[:n],{k:v for k,v in audit.items() if k not in ('suites','noTests','review')}])


def result_id(data):
    f=review_facts(facts_of(data))
    log=data.get('journal')
    if log:
        # Success-only housekeeping after the review needs no second call to the model.
        # Any limitation is recorded as a gap, and remains bound to the result.
        log=dict(log,events=[e for e in log['events'] if e.get('kind')!='cleanup' or e.get('status')])
    return digest([{k:v for k,v in f.items() if k not in ('supervision','answer','journal','requestKey','materials')},
                   log,data.get('continuation')])


def key(value):
    need(isinstance(value,str) and len(value)<=32,'Нужен короткий ID замечания или риска.')
    return j.identifier(value)


def note(value):
    need(isinstance(value,str) and 1<=len(value.strip())<=180,'Для контроля нужен факт до 180 символов.')
    return j.safe(value.strip())


def source_rows(items,fields,limit=60):
    need(isinstance(items,list) and len(items)<=limit,'Нужен список рисков или замечаний.')
    seen=set()
    for row in items:
        need(isinstance(row,dict) and set(row)==set(fields) and key(row['id']) not in seen,
             'Проверьте поля и уникальность ID независимого разбора.')
        seen.add(row['id'])
        for field in fields:
            note(row[field])
    return seen


def observation(data,finding):
    """Tie a correction to the named check and client, including a newly linked card."""
    f=facts_of(data)
    cid,p=finding['case'],finding['platform']
    need(p in qa.PLATFORMS,'Укажите исходный клиент замечания.')
    cell=next((r.get('cells',{}).get(p) for r in md.rows(f,'checks') if r.get('id')==cid),None)
    log=data.get('journal') or {}
    events=[e for e in log.get('events',[]) if e.get('case')==cid and e.get('platform')==p
            and e.get('kind') in ('observe','gap','change')]
    issues=[b for b in md.rows(f,'issues') if b.get('criterion')==cid or p in b.get('relatedChecks',{}).get(cid,[])]
    return cell,digest([cell,events,issues])


def plan_cases(f,ids):
    need(isinstance(ids,list) and ids and all(j.identifier(i) for i in ids)
         and len(ids)==len(set(ids)),'Укажите разные ID проверок замечания.')
    selected={c['id'] for c in md.rows(f,'plan')}
    for identifier in ids:
        need(identifier in selected,'Нет проверки '+identifier+' в текущем охвате.')


def state_of(data):
    state=deepcopy(data.get('supervision',{}))
    need(isinstance(state,dict),'Сверьте supervision.')
    if not state:
        return dict(scope=scope(data),rounds=[])
    if 'waitMs' in state:
        milliseconds(state.pop('waitMs'))
    need(set(state)=={'scope','rounds','seal'} and state['seal']==digest([state['scope'],state['rounds']]),
         'Сводка контроля изменена. Повторите сверку с исходными ответами.')
    need(isinstance(state['rounds'],list) and state['rounds'],'Нет исходных ответов проверяющего.')
    need(all(isinstance(t,dict) and t.get('channel')=='isolated' and t.get('sourcesHash')
             and (t.get('stage') not in ('result','checkpoint') or isinstance(t.get('readings'),dict)) for t in state['rounds']),
         'Сверка без подтверждения изоляции и отдельных оценок недействительна.')
    sources=state['rounds'][0].get('sources')
    need(state['scope']==scope(data,sources),'Изменились материалы, сборка или охват. Нужен новый независимый разбор.')
    if sources is not None and state['scope']!=scope(data):
        need(any(r['stage']=='plan' and r['ready'] for r in state['rounds']),
             'Изменились материалы до подтверждения плана. Повторите независимый разбор.')
    return state


def pending(state,data):
    resolutions={fid:t for t in state['rounds'] for fid in t.get('resolved',{})}
    outstanding={}
    for turn in state['rounds']:
        for row in turn.get('findings',[]):
            fid=row['id']
            if row['level']=='optional':
                continue
            proof=resolutions.get(fid,{}).get('after',{}).get(fid)
            if fid not in resolutions or (proof and proof!=observation(data,row)[1]):
                outstanding[fid]=row
    return outstanding


def plan_ready(data,state):
    plans=[r for r in state['rounds'] if r['stage']=='plan']
    need(plans and plans[-1]['ready'],'Сначала завершите независимую сверку плана.')
    plan=plans[-1]
    if plan['input']!=plan_id(data,plan['count']):
        # Keep earlier rows immutable. Additional requirements are reviewed with the new evidence.
        f=facts_of(data)
        events=(data.get('journal') or {}).get('events',[])
        marks=[i for i,e in enumerate(events) if e.get('effect')=='planAudit' and e.get('origin')=='kit']
        need(digest(md.rows(f,'plan')[:plan['count']])==plan['rows'] and len(marks)>=2
             and events[marks[-1]-1].get('kind')=='change'
             and events[marks[-1]].get('evidence')==j.audit_stamp(f.get('audit',{})),
             'Изменился проверенный план. Сохраните исходные строки и зафиксируйте дополнение аудита.')
    return plan


def milliseconds(value):
    need(type(value) is int and 0<=value<10**11,'Сверьте длительность контроля.')
    return value


def baseline(plan):
    """Count the tester's own draft before reading the independent risks."""
    rows=md.rows({'plan':plan},'plan')
    need(all(isinstance(row.get('platforms'),list) and row['platforms']
             and all(isinstance(p,str) and p in qa.PLATFORMS for p in row['platforms']) for row in rows),
         'Сверьте платформы исходного плана.')
    pairs={(j.identifier(row.get('id')),p) for row in rows for p in row['platforms']}
    return dict(original=len({cid for cid,_ in pairs}),originalPairs=len(pairs))


def response(data,state):
    turn=state['rounds'][-1]
    outstanding=list(pending(state,data))
    return dict(supervision=state,ready=turn['ready'] and not outstanding,pending=outstanding,
                conflicts=deepcopy(turn.get('conflicts',[])))


def _transition(data,phase,*,sources=None,readings=None,conflicts=()):
    """Get a compact request, or bind the independent answer to the exact input just reviewed."""
    f=facts_of(data)
    mode=mode_of(data)
    state=state_of(data)
    turns=state['rounds']
    full=mode=='full'
    evaluation=phase in ('checkpoint','result')
    need(evaluation or (full and phase in ('blind','plan')),'Для этого режима нужна только сверка наблюдений.')
    need(not full or (phase=='blind')==bool(not turns),'Сначала зафиксируйте риски без плана, один раз.')
    if not evaluation:
        need(not any(e.get('kind')=='action' for e in (data.get('journal') or {}).get('events',[])),
             'После начала прогона нельзя оформлять предварительную сверку задним числом.')
    if phase in ('plan','checkpoint'):
        need(not any(r['stage']=='result' or (phase=='plan' and r['stage']=='checkpoint') for r in turns),'После прогона проводите адресную сверку результата.')
    if evaluation and full:
        plan_ready(data,state)
    n=len(md.rows(f,'plan'))
    snapshot=state['scope'] if phase=='blind' else plan_id(data,n) if phase=='plan' else result_id(data)
    stamp=digest([phase,state.get('seal'),snapshot])
    open_items=pending(state,data)
    answer=data.get('answer')
    if answer is None:
        # No source, report, attachment or prior conclusion crosses the blind boundary.
        request=dict(stage=phase,stamp=stamp,mode=mode)
        if phase!='blind':
            request['pending']=list(open_items)
            request['cases']=[j.identifier(c['id']) for c in md.rows(f,'plan' if phase=='plan' else 'checks') if c.get('id')]
        return request
    need(isinstance(answer,dict) and answer.get('stamp')==stamp,
         'Сверьте актуальность задания и этап. Изменившиеся данные нельзя одобрить старым ответом.')
    need(answer.get('independent') is True,'Не подтверждена изоляция. Укажите причину в supervision.unavailable.')
    allowed={'stamp','independent','durationMs'}
    turn=dict(stage=phase,input=snapshot,channel='isolated',sourcesHash=sources)
    if phase=='plan' and not any(t['stage']=='plan' for t in turns) and 'baseline' in data:
        counts=data['baseline']
        need(isinstance(counts,dict) and set(counts)=={'original','originalPairs'}
             and all(type(v) is int and 0<=v<=300*len(qa.PLATFORMS) for v in counts.values())
             and counts['original']<=300 and counts['originalPairs']<=len(qa.PLATFORMS)*counts['original'],
             'Сверьте числа собственного плана.')
        turn['baseline']=counts
    if evaluation:
        if (data.get('journal') or {}).get('run'):
            turn['run']=data['journal']['run']
        turn['readings']=readings
        if conflicts:
            turn['conflicts']=conflicts
        turn['pairs']=[[c['id'],p] for c in md.rows(f,'checks') for p in c.get('cells',{})]
    if 'durationMs' in answer:
        elapsed=answer['durationMs']
        need(type(elapsed) is int and 0<=elapsed<86400000,'Сверьте длительность этапа контроля.')
        turn['durationMs']=elapsed
    if phase=='blind':
        allowed.add('risks')
        source_rows(answer.get('risks'),('id','scenario','basis'))
        need(answer['risks'],'Зафиксируйте проверяемые условия до получения плана.')
        turn.update(risks=answer['risks'],ready=True,sources=sorted(f.get('audit',{}).get('inventory',{})))
    else:
        allowed.update(('findings','resolved'))
        fields=('id','level','scenario','basis','impact','check')
        new=source_rows(answer.get('findings'),fields+(('case','platform') if evaluation else ()),60+len(conflicts))
        if evaluation:
            turn['before']={row['id']:observation(data,row)[1] for row in answer['findings']}
            for row in answer['findings']:
                j.identifier(row['case'])
        prior={r['id'] for t in turns for r in t.get('findings',[])}
        need(not prior & new and all(r['level'] in ('required','significant','optional') for r in answer['findings']),
             'Не дублируйте замечания. Уровни — required, significant, optional.')
        closed=answer.get('resolved',{})
        need(isinstance(closed,dict) and set(closed)<=open_items.keys(),'Закрыть можно только открытое замечание.')
        need(phase!='checkpoint' or not closed,'Замечания к наблюдениям закрываются только при итоговой сверке.')
        for fid,row in closed.items():
            need(isinstance(row,dict),'Нужно основание по замечанию.')
            finding=open_items[fid]
            if phase=='result' and 'exclude' not in row:
                cell,proof=observation(data,finding)
                prior_proof=next(t['before'][fid] for t in turns if fid in t.get('before',{}))
                need(isinstance(cell,dict) and md.has_text(cell.get('detail')),
                     'Нет факта по исходной проверке и клиенту.')
                turn.setdefault('after',{})[fid]=proof
                if set(row)=={'withdraw','basis'}:
                    quote=note(row['withdraw'])
                    need(cell.get('status') in ('pass','fail') and md.direct(finding['platform'],cell)
                         and quote in cell['detail'] and len(quote)>=min(8,len(cell['detail'].strip()))
                         and len(note(row['basis']))>=8,
                         'Для отзыва нужен подтверждённый факт той же ячейки и объяснение ошибки.')
                    continue
                need(proof!=prior_proof,'Нет нового факта по исходной проверке и клиенту.')
                if set(row)=={'blocked'}:
                    need(cell.get('status') in ('unknown','blocked','partial'),'Ограничение не отражено в матрице.')
                    note(row['blocked'])
                    continue
                need(row.get('cases')==[finding['case']] and cell.get('status') in ('pass','fail')
                     and md.direct(finding['platform'],cell),'Подтвердите именно указанный сценарий и клиент.')
            if 'cases' in row:
                need(set(row)=={'cases','basis'},'Укажите cases и основание повторной сверки.')
                if phase=='plan':
                    plan_cases(f,row['cases'])
                note(row['basis'])
            else:
                need(set(row)=={'exclude','authority'} and row['authority'] in ('user','requirement','evidence')
                     and open_items[fid]['level']=='significant','Обязательное замечание нельзя исключить.')
                note(row['exclude'])
        turn.update(findings=answer['findings'],resolved=closed)
        if phase=='plan':
            allowed.add('links')
            links=answer.get('links')
            need(isinstance(links,dict) and set(links)=={r['id'] for r in turns[0]['risks']},
                 'Дайте решение по каждому исходному риску супервайзера.')
            excluded={i for t in [*turns,turn] for i,r in t.get('resolved',{}).items() if 'exclude' in r}
            for rid,value in links.items():
                if isinstance(value,list):
                    plan_cases(f,value)
                    previous=turns[-1].get('links',{}).get(rid)
                    if isinstance(previous,str) and previous in closed:
                        need(set(value)&set(closed[previous].get('cases',[])),
                             'Свяжите риск с проверкой, закрывшей замечание.')
                else:
                    need(isinstance(value,str) and value in ((new|open_items.keys())-closed.keys()|excluded)
                         and any(r['id']==value and r['level']!='optional' for t in [*turns,turn] for r in t.get('findings',[])),
                         'Нужны ID плана или незакрытое существенное замечание.')
            turn.update(count=n,links=links,rows=digest(md.rows(f,'plan')))
        else:
            turn['issues']=[j.identifier(b['id']) for b in md.rows(f,'issues') if b.get('id')]
        turn['pendingCount']=len(pending(dict(rounds=[*turns,turn]),data))
        turn['ready']=phase!='checkpoint' and not turn['pendingCount']
    need(set(answer)<=allowed,'Передайте только ответ текущего этапа контроля.')
    turns.append(deepcopy(turn))
    state['seal']=digest([state['scope'],turns])
    return response(data,state)


def project(row,keys):
    return {k:row[k] for k in keys.split() if k in row}


def plan_row(row,phase):
    fields='id source role precondition action actions platforms'
    if phase in ('result','checkpoint'):
        return project(row,fields)
    result=project(row,fields+' expected na')
    if 'input' in row:
        result['input']=project(row['input'],'target via flow want kind methods skip expect basis omit')
    if 'display' in row:
        result['display']=project(row['display'],'target variant value')
    if 'effects' in row:
        result['effects']=[project(e,'id phase expected platforms') for e in row['effects']]
    return result


def clean_tree(obj):
    if isinstance(obj,list):
        return [clean_tree(x) for x in obj]
    if isinstance(obj,dict):
        need(not any(str(k).lower() in ('history','chat','messages','prompt','answer','instructions','verdict',
             'report','issues','decision','retests','supervision','status','grade') for k in obj),
             'Не передавайте контекст чата и готовые решения для независимой проверки.')
        return {j.identifier(k):clean_tree(v) for k,v in obj.items()}
    if isinstance(obj,str):
        return j.safe(obj)
    need(type(obj) in (int,bool),'Сверьте поля независимой проверки.')
    return obj


def review_packet(data,phase):
    """Positive selection only. Never forward the task envelope, identities or proposed decisions."""
    need('answer' not in data,'Внешнее согласование не принимается.')
    request=_transition(data,phase)
    facts=facts_of(data)
    inputs=data.get('materials')
    scan=diagnostics.source_scan(inputs)
    if request['mode']=='full':
        inventory=facts.get('audit',{}).get('inventory',{})
        need(scan=={k:v for k,v in inventory.items() if 'count' in v},
             'Источники расходятся с исходным аудитом.')
    docs={k:'\n'.join(j.safe(line.strip()) for line in row['text'].splitlines() if line.strip())
          for k,row in inputs.items()}
    packet=dict(stage=phase,mode=request['mode'],sources=docs)
    stamps={k:digest([inputs[k]['kind'],v]) for k,v in docs.items()}
    turns=state_of(data)['rounds']
    if turns:
        need(all(stamps.get(k)==v for turn in turns for k,v in turn['sourcesHash'].items()),
             'Изменились переданные источники. Повторите сверку.')
    if phase=='blind':
        packet['format']='{"risks":[{"id":"R1","scenario":"...","basis":"..."}]}. Поля до 180 символов. basis — дословный фрагмент источника 8–180 символов без URL и переносов. Не добавляй собственные указания на разделы к цитатам.'
        return packet,stamps,{}
    if phase=='plan':
        packet['risks']=turns[0]['risks']
    packet['plan']=clean_tree([plan_row(row,phase) for row in md.rows(facts,'plan')])
    unresolved=pending(state_of(data),data).values()
    packet['pending']=[project(row,'id level case platform check') for row in unresolved] if phase in ('result','checkpoint') else list(unresolved)
    packet['usedIds']=[r['id'] for t in turns for r in t.get('findings',[])]
    packet['format']=('JSON. findings — массив новых замечаний с полями id,level,scenario,basis,impact,check. '
                      'Поля строковые до 180 символов. По каждому устранённому pending дай resolved по ID '
                      'со значением {cases:[ID],basis:текст} либо только для significant {exclude:текст,authority:user|requirement|evidence}. '
                      'Нерешённые оставь null, не дублируй. Новые ID не из usedIds.')
    if any(r['level']=='significant' for r in packet['pending']):
        packet['kinds']={k:v['kind'] for k,v in inputs.items()}
        packet['format']+=(' В exclude нужна дословная цитата исходного ограничения от 8 символов. '
                           'Для user только явная граница из task, для requirement из task/docs/design, '
                           'для evidence доказанная неприменимость из environment. Без неё не исключай.')
    if phase=='plan':
        packet['format']+=' links — объект для каждого риска, значение массив ID плана или строка ID обязательного либо существенного замечания. У замечаний нет case и platform.'
        return packet,stamps,{}
    if phase=='checkpoint':
        packet['format']='Промежуточная сверка только переданной группы. Не оценивай отсутствие остальных групп. Не закрывай pending. Верни findings только о новых пробелах, каждый текст до 180 символов. Не повторяй прежние замечания или ID.'
    elif packet['pending']:
        packet['format']+=' Для ошибочного замечания допустимо {withdraw:точная цитата detail от 8 символов,basis:почему замечание ошибочно} при прямом подтверждении по той же ячейке.'
    packet['format']+=(' В каждом замечании также case (ID проверки) и одна platform. Не объединяй клиентов. Для пропущенной проверки укажи свободный ID. '
                       'Только в result для подтверждённой блокировки допустимо resolved по ID со значением {blocked:причина}. '
                       'В readings для каждого O1, O2 и т.д. одна запись {id,grade,quote}. Дай точную цитату наблюдения 5–180 символов (короткий факт целиком). '
                       'Без факта верни open и пустую цитату. Оцени заявленный метод и условия. Только пропуски проверки в findings. Не дублируй fail, карточки сверит клиент. Короткие режимы ограничены переданными сценариями. '
                       'Ограничения компонента по отношению ко всему приложению остаются открытыми.')
    evidence={}
    statuses={}
    records=(data.get('journal') or {}).get('events',[])
    outputs={row['id']:{e['id'] for e in row.get('effects',[])} for row in md.rows(facts,'plan')}
    pairs=set()
    for check in md.rows(facts,'checks'):
        cid=j.identifier(check['id'])
        for platform,cell in check.get('cells',{}).items():
            need(platform in qa.PLATFORMS and isinstance(cell,dict),'Укажите факты по каждому клиенту.')
            need((cid,platform) not in pairs,'Повтор наблюдения по тому же клиенту.')
            pairs.add((cid,platform))
            observed=project(cell,'detail method first binding rollback hint summary total label value saved after')
            for name in outputs.get(cid,set())-{'main','status','grade','verdict','answer','history','chat','method'}:
                if name in cell and isinstance(cell[name],str):
                    observed[j.identifier(name)]=cell[name]
            events=[project(e,'effect phase attempt systemIndex text') for e in records
                    if e.get('kind')=='observe' and e.get('case')==cid and e.get('platform')==platform]
            ref='O'+str(len(evidence)+1)
            evidence[ref]=dict(case=cid,platform=platform,condition=project(check,'name actions role precondition'),
                               observed=observed,events=events)
            need(cell.get('status','unknown') in md.STATES,'Сверьте статус наблюдения '+ref+'.')
            statuses[ref]=cell.get('status','unknown')
    if phase=='result':
        need(all(tuple(pair) in pairs for t in turns for pair in t.get('pairs',[])),
             'В итоговой матрице отсутствуют ранее проверенные сценарии или клиенты.')
    need(evidence,'Нет наблюдений для независимой оценки.')
    packet['observations']={k:dict(row,observed=clean_tree(row['observed']),events=clean_tree(row['events']),
                                   condition=clean_tree(row['condition'])) for k,row in evidence.items()}
    return packet,stamps,statuses


def response_schema(packet):
    """Constrain syntax only. No expected grades, decisions or issue identifiers enter the schema."""
    def obj(fields):
        return dict(type='object',properties=fields,required=list(fields),additionalProperties=False)

    def array(item):
        return dict(type='array',items=item)

    def choices(values):
        return dict(type='string',enum=list(values))

    string={'type':'string'}
    fields={'contaminated':{'type':'boolean'}}
    if packet['stage']=='blind':
        fields['risks']=array(obj(dict.fromkeys(('id','scenario','basis'),string)))
        return obj(fields)
    finding=dict.fromkeys(('id','scenario','basis','impact','check'),string)
    finding.update(level=choices(['required','significant','optional']))
    allowed=[obj(dict(cases=array(string),basis=string)),{'type':'null'}]
    if packet['stage']=='plan':
        fields['links']=obj({r['id']:dict(anyOf=[string,array(string)]) for r in packet['risks']})
    else:
        finding.update(case=string,platform=choices(qa.PLATFORMS))
        allowed.extend((obj(dict(blocked=string)),obj(dict(withdraw=string,basis=string))))
        fields['readings']=array(obj(dict(id=string,grade=choices(['pass','fail','open','na']),quote=string)))
    fields['findings']=array(obj(finding))
    if packet['pending'] and packet['stage']!='checkpoint':
        exclude=obj(dict(exclude=string,authority=choices(['user','requirement','evidence'])))
        fields['resolved']=obj({r['id']:dict(anyOf=allowed+([exclude] if r['level']=='significant' else []))
                                for r in packet['pending']})
    return obj(fields)


def validate_readings(answer,packet,statuses):
    rows=answer.pop('readings',None)
    need(isinstance(rows,list) and all(isinstance(r,dict) and set(r)=={'id','grade','quote'}
                                       and isinstance(r['id'],str) for r in rows),'Укажите оценки наблюдений.')
    readings={r['id']:r for r in rows}
    need(len(rows)==len(readings) and readings.keys()==statuses.keys(),'Нет отдельной оценки каждой исходной ячейки.')
    findings=answer.get('findings')
    need(isinstance(findings,list) and len(findings)<=60,'Нужен список замечаний.')
    conflicts=[]
    used=set(packet['usedIds'])|{f['id'] for f in findings}
    for ref,r in readings.items():
        row=packet['observations'][ref]
        grade,quote=r['grade'],r['quote']
        facts=[v for k,v in row['observed'].items() if k!='method' and isinstance(v,str)]
        facts.extend(e['text'] for e in row['events'] if e.get('text'))
        need(grade in ('pass','fail','open','na') and isinstance(quote,str) and
             ((grade=='open' and not quote and not facts) or
              (quote.strip() and len(quote)<=180 and any(quote in fact and len(quote.strip())>=min(5,len(fact.strip()))
                                                         for fact in facts))),
             'Подтверждение не найдено в наблюдении '+ref+'.')
        claimed=statuses[ref] if statuses[ref] in ('pass','fail','na') else 'open'
        if grade==claimed:
            if grade=='pass':
                need(md.direct(row['platform'],row['observed']),'Косвенная проверка не подтверждает результат '+ref+'.')
            continue
        # Both grades stay local. A conflicting closure affects only this case and client.
        case,platform=row['case'],row['platform']
        ids=[f['id'] for f in packet['pending']+findings
             if (f.get('case'),f.get('platform'))==(case,platform) and f['level']!='optional']
        for fid in ids:
            answer.get('resolved',{}).pop(fid,None)
        if not ids:
            fid=next('D'+str(i) for i in range(1,len(used)+2) if 'D'+str(i) not in used)
            used.add(fid)
            ids.append(fid)
            findings.append(dict(id=fid,level='required',case=case,platform=platform,
                scenario='Разные оценки одного наблюдения.',basis=quote or 'Нет наблюдения.',
                impact='Не подтверждён вывод по ячейке.',check='Повторно сверьте применимость условия и наблюдение.'))
        conflicts.append(dict(ids=ids,case=case,platform=platform,tester=statuses[ref] or 'unknown',supervisor=grade))
    return {k:v['grade'] for k,v in readings.items()},conflicts


def _stage(data,phase,ask):
    packet,stamps,statuses=review_packet(data,phase)
    need(len(qa.inline(packet).encode())<=400_000,'Сократите вход до относящихся к проверке материалов.')
    state=state_of(data)
    if state['rounds']:
        previous=state['rounds'][-1]
        if previous['stage']==phase and previous['sourcesHash']==stamps:
            snapshot=plan_id(data,len(packet['plan'])) if phase=='plan' else result_id(data)
            if previous['input']==snapshot:
                return response(data,state)
    started=time.monotonic()
    role=(qa.ROOT/'qa-supervisor/SKILL.md').read_text('utf8')
    wire=packet.copy()
    if state['rounds']:
        known=state['rounds'][-1]['sourcesHash']
        wire['sources']={k:v for k,v in packet['sources'].items() if k not in known}
        wire.pop('risks',None)
        wire['round']=len(state['rounds'])+1
        if phase=='checkpoint':
            wire.pop('plan',None)
    answer=deepcopy(ask(role,wire,schema=response_schema(packet)))
    readings,conflicts=None,[]
    if phase in ('checkpoint','result'):
        readings,conflicts=validate_readings(answer,packet,statuses)
    if isinstance(answer.get('resolved'),dict):
        answer['resolved']={k:v for k,v in answer['resolved'].items() if v is not None}
        for decision in answer['resolved'].values():
            if 'exclude' in decision:
                allowed={'user':('task',),'requirement':('task','docs','design'),'evidence':('environment',)}
                quote=note(decision['exclude'])
                need(len(quote)>=8 and any(quote in text and data['materials'][k]['kind'] in allowed.get(decision.get('authority'),())
                                            for k,text in packet['sources'].items()),
                     'Исключение не подтверждено цитатой из соответствующего источника.')
    need(not {'stamp','independent','durationMs'}&answer.keys(),'Отметки проверки выставляет только клиент.')
    if phase=='blind':
        for risk in answer.get('risks',[]):
            quote=risk.get('basis','')
            need(len(quote.strip())>=8 and any(quote in src for src in packet['sources'].values()),
                 'У риска нет дословного основания в исходных материалах.')
    answer.update(stamp=_transition(data,phase)['stamp'],independent=True,
                  durationMs=round((time.monotonic()-started)*1000))
    return _transition(dict(data,answer=answer),phase,sources=stamps,readings=readings,conflicts=conflicts)


def mark(log,state):
    """Before the first product action, anchor the accepted independent plan in this run."""
    if state is None or 'unavailable' in state:
        return
    need(log['mode']=='full' and state.get('rounds') and state['rounds'][-1]['stage']=='plan'
         and state['rounds'][-1]['ready'] and state.get('seal')==digest([state['scope'],state['rounds']])
         and not any(e['kind']=='action' for e in log['events']),'Сначала завершите сверку плана.')
    j.record(log,'scope','Независимая сверка до прогона.',origin='kit',effect='supervisorPlan',
             evidence=j.risk_id(state['seal']))


def metrics(state,facts):
    turns=state['rounds']
    findings=[r for t in turns for r in t.get('findings',[])]
    resolved={fid:r for t in turns for fid,r in t.get('resolved',{}).items()}.values()
    plans=[t for t in turns if t['stage']=='plan']
    first=next((t for t in turns if t['stage']=='result'),None)
    last=turns[-1] if turns else {}
    pairs={tuple(pair) for t in turns for pair in t.get('pairs',[])}
    # A repeat is an explicit link for statistics only. Never merge evidence or approvals.
    rows=md.rows(facts,'checks')
    originals={c.get('id') for c in rows if not c.get('repeatOf')}
    aliases={c['id']:c['repeatOf'] for c in rows if c.get('id') and isinstance(c.get('repeatOf'),str)
             and c['repeatOf'] in originals}
    distinct={(aliases.get(cid,cid),p) for cid,p in pairs}
    themes={(aliases.get(r.get('case'),r.get('case')),*(' '.join(r[k].casefold().split()) for k in ('scenario','check')))
            for r in findings}
    added={i for r in resolved for i in r.get('cases',[])}
    bugs={b['id'] for b in md.rows(facts,'issues') if b.get('id') and b.get('confirmed',True)
          and ({b.get('criterion')}|set(b.get('relatedChecks',{}))) & added}
    stats=dict(rounds=len(turns),calls=len(turns),rejected=0,checkpoints=sum(t['stage']=='checkpoint' for t in turns),
               pending=last.get('pendingCount',0),conflicts=sum(len(t.get('conflicts',[])) for t in turns),
               scenarios=len({cid for cid,_ in distinct}),uniquePairs=len(distinct),repeats=len(pairs)-len(distinct),
               themes=len(themes),observations=len(pairs),withdrawn=sum('withdraw' in r for r in resolved),
               findings=len(findings),optional=sum(r['level']=='optional' for r in findings),
               blocked=sum('blocked' in r for r in resolved),
               dismissed=sum('exclude' in r for r in resolved),addressed=sum('cases' in r for r in resolved),
               checked=len(added & {r.get('id') for r in md.rows(facts,'checks')}),
               linkedBugs=len(bugs))
    if first:
        stats['newAfterReview']=len(bugs-set(first['issues']))
    if plans:
        stats.update(initial=plans[0]['count'],**plans[0].get('baseline',{}))
        if plans[-1]['ready']:
            stats['approved']=plans[-1]['count']
    if 'waitMs' in state:
        stats['waitMs']=milliseconds(state['waitMs'])
    if all('durationMs' in r for r in turns):
        stats['durationMs']=sum(t['durationMs'] for t in turns)
    return stats


def leave_open(report,coverage):
    if report is not None and report['recap']['decision'].startswith('Задача принята.'):
        report['recap']['decision']='Приёмка остаётся открытой. Аудит не завершён.'
    if coverage is not None and coverage.get('verdict')=='ok':
        coverage.update(verdict='other',gaps=coverage['gaps']+['Независимая проверка не завершена.'])


def record_review(trace,turns,stats):
    for t in turns:
        for row in t.get('findings',[]):
            j.record(trace,'scope',' · '.join([t['stage'],*[row[k] for k in
                     ('id','level','case','platform','scenario','basis','impact','check') if k in row]]),
                     effect='supervisorFinding',origin='kit')
        for fid,row in t.get('resolved',{}).items():
            j.record(trace,'gap' if 'blocked' in row else 'scope',' · '.join([fid,*row.get('cases',[]),
                     ('Отозвано. '+row['basis']) if 'withdraw' in row else row.get('basis') or row.get('exclude') or row['blocked']]),
                     effect='supervisorResolution',origin='kit')
    j.record(trace,'scope',qa.inline(stats),effect='supervisorStats',origin='kit')


def enforce(data,report,trace,coverage=None):
    """Same decision at preflight and submission. The private record stays out of the report."""
    mode=mode_of(data)
    state=data.get('supervision')
    facts=facts_of(data)
    if trace is not None:
        need(not any(e.get('effect') in ('supervisorStats','supervisorFinding','supervisorResolution',
                     'supervisorRisk','supervisorUnavailable') for e in trace['events']),
             'Служебные записи контроля формирует клиент.')
    if mode=='bug' and state is None and not facts.get('reviewRisk'):
        return None
    need(isinstance(state,dict) and state,'Нет независимой сверки. Выполните qa.py supervisor или укажите недоступность.')
    if 'unavailable' in state:
        need(set(state)<={'unavailable','partial','failedMs','waitMs'},'Сверьте незавершённую сессию контроля.')
        reason=note(state['unavailable'])
        partial=state_of(dict(data,supervision=state.get('partial',{})))
        need(all(t.get('run') in (None,(data.get('journal') or {}).get('run')) for t in partial['rounds']),
             'Сводка относится к другому прогону.')
        stats=metrics(partial,facts)
        stats['partial']=1
        if 'failedMs' in state:
            stats.update(rejected=1,calls=stats['rounds']+1,failedMs=milliseconds(state['failedMs']))
        if 'waitMs' in state:
            stats['waitMs']=milliseconds(state['waitMs'])
        if trace is not None:
            record_review(trace,partial['rounds'],stats)
            j.record(trace,'gap',reason,effect='supervisorUnavailable',origin='kit')
            trace['complete']=False
            j.finish(trace,'0'*32)
        leave_open(report,coverage)
        return dict(available=False,reason=reason,**stats)
    state=state_of(data)
    turns=state['rounds']
    need(turns and turns[-1]['stage']=='result' and turns[-1]['input']==result_id(data),
         'Нет сверки текущей матрицы, карточек и журнала. Повторите result.')
    outstanding=pending(state,data)
    if outstanding:
        labels=[fid+' ('+r['case']+'/'+r['platform']+')' for fid,r in outstanding.items()]
        raise qa.Problem('Открыты замечания супервайзера — '+', '.join(labels[:8])+'. Сверьте факты и повторите result.')
    if mode=='full':
        approved=plan_ready(data,state)
        covered={c.get('id') for c in md.rows(facts,'checks') if c.get('cells')}
        if any(not covered.issuperset(ids) for ids in approved['links'].values() if isinstance(ids,list)):
            leave_open(report,coverage)
        if trace is not None:
            prior=turns[:next(i for i,t in enumerate(turns) if t['stage'] in ('checkpoint','result'))]
            mark_id=j.risk_id(digest([state['scope'],prior]))
            first=next((i for i,e in enumerate(trace['events']) if e['kind']=='action'),len(trace['events']))
            need(any(e.get('effect')=='supervisorPlan' and e.get('evidence')==mark_id and e['origin']=='kit'
                     for e in trace['events'][:first]),'В журнале нет сверки исходного плана до действий.')
    stats=metrics(data['supervision'],facts)
    if stats['blocked']:
        leave_open(report,coverage)
        if trace is not None:
            trace['complete']=False
    if trace is not None:
        for row in turns[0].get('risks',[]):
            links=approved['links'][row['id']]
            label=', '.join(links) if isinstance(links,list) else links
            j.record(trace,'scope',' · '.join((row['id'],row['scenario'],row['basis'],label)),
                     effect='supervisorRisk',origin='kit')
        record_review(trace,turns,stats)
        j.finish(trace,'0'*32)
    return dict(available=True,**stats)


def stats_from(log):
    for event in reversed(log['events']):
        if event.get('origin')=='kit' and event.get('effect')=='supervisorStats':
            values=json.loads(event['text'])
            need(isinstance(values,dict) and all(type(v) is int and v>=0 for v in values.values()),'Сверьте статистику.')
            return values
    return None


class Review:
    """One task, one worker, one in-memory authority for the order and outcome of all turns."""

    def __init__(self,*,timeout=600):
        self._session=isolated.Session(timeout)
        self._worker=ThreadPoolExecutor(max_workers=1,thread_name_prefix='qa-review')
        self._lock=threading.Lock()
        self._closed=False
        self._state=self._materials=self._run=None
        self._seen={}
        self._wait_ns=self._failed_ms=None

    def __enter__(self):
        return self

    def __exit__(self,exc_type,*_):
        self.close(cancel=exc_type is not None)

    def close(self,*,cancel=False):
        with self._lock:
            if self._closed:
                return
            self._closed=True
        if cancel:
            self._session.abort()
        try:
            self._worker.shutdown(wait=True,cancel_futures=cancel)
        finally:
            self._session.close()
            self._state=self._materials=None
            self._seen.clear()

    def submit(self,data,phase):
        """Freeze the input before returning control to the tester."""
        with self._lock:
            need(not self._closed and not self._session.cancelled.is_set(),'Сессия контроля закрыта.')
            need(isinstance(data,dict) and phase in ('blind','plan','checkpoint','result'),
                 'Нужны объект данных и этап контроля.')
            need('answer' not in data and 'supervision' not in data,'Состоянием управляет текущая сессия.')
            return self._worker.submit(self._step,deepcopy(data),phase)

    def wait(self,job):
        """Only count time the coordinator actually spends waiting on a submitted job."""
        start=time.monotonic_ns()
        try:
            result=job.result()
        finally:
            self._wait_ns=(self._wait_ns or 0)+(time.monotonic_ns()-start)
        state=dict(result['supervision'],waitMs=round(self._wait_ns/1_000_000))
        return dict(result,supervision=state)

    def stage(self,data,phase):
        return self.wait(self.submit(data,phase))

    def unavailable(self,reason):
        """Call before leaving the context if the worker really became unavailable."""
        state=dict(unavailable=note(reason))
        if self._state:
            state['partial']=deepcopy(self._state)
        if self._failed_ms is not None:
            state['failedMs']=self._failed_ms
        if self._wait_ns is not None:
            state['waitMs']=round(self._wait_ns/1_000_000)
        return state

    def _step(self,data,phase):
        need(not self._session.cancelled.is_set(),'Сессия контроля прервана.')
        if self._state is not None:
            data['supervision']=self._state
            data.setdefault('materials',self._materials)
        run=(data.get('journal') or {}).get('run')
        need(not self._run or self._run==run,'Нельзя менять прогон в сессии контроля.')
        changes={}
        if phase=='checkpoint':
            # Accept either a batch or the growing matrix, never send the same completed cells twice.
            facts=facts_of(data)
            checks=[]
            for row in md.rows(facts,'checks'):
                cells={}
                for platform,cell in row.get('cells',{}).items():
                    pair=(j.identifier(row['id']),platform)
                    need(pair not in changes,'Повтор ячейки в группе.')
                    _,proof=observation(data,dict(case=pair[0],platform=platform))
                    change=digest([project(row,'name actions role precondition'),proof])
                    changes[pair]=change
                    if self._seen.get(pair)!=change:
                        cells[platform]=cell
                if cells:
                    checks.append(dict(row,cells=cells))
            if changes and not checks:
                review_packet(data,phase)
                state=state_of(data)
                return response(data,state)
            facts['checks']=checks
        started=None
        def ask(*args,**kwargs):
            nonlocal started
            started=time.monotonic()
            return self._session.ask(*args,**kwargs)
        try:
            result=_stage(data,phase,ask)
            need(not self._session.cancelled.is_set(),'Сверка была отменена.')
        except Exception:
            # A failed or invalid reply may have changed model context. Never resume out of sync.
            if started is not None:
                self._failed_ms=round((time.monotonic()-started)*1000)
            self._session.abort()
            raise
        self._run=run or self._run
        self._materials=data['materials']
        self._state=deepcopy(result['supervision'])
        self._seen.update(changes)
        return result


def stream(source,output):
    """One JSON line per request. The caller can work as the child evaluates the previous line."""
    with Review() as review:
        for line in source:
            request=json.loads(line)
            need(isinstance(request,dict),'Нужен объект команды контроля.')
            if request=={'phase':'close'}:
                return
            need(set(request)=={'phase','data'},'Нужны phase и data.')
            try:
                # The subprocess cannot measure the wait of the calling tester.
                result=review.submit(request['data'],request['phase']).result()
            except qa.Problem:
                state=review.unavailable('Сверка прервана. Последний этап не подтверждён.')
                output.write(qa.inline(dict(ready=False,supervision=state))+'\n')
                output.flush()
                raise
            output.write(qa.inline(result)+'\n')
            output.flush()


def main(args):
    parser=argparse.ArgumentParser(description='Сверка в одной изолированной сессии Codex')
    parser.add_argument('phase',choices=('stream','result','stats'))
    phase=parser.parse_args(args).phase
    if phase=='stream':
        return stream(sys.stdin.buffer,sys.stdout)
    data=json.loads(sys.stdin.buffer.read().decode('utf-8-sig'))
    if phase=='stats':
        result=stats_from(data.get('journal',data))
    else:
        need(mode_of(data)!='full','Для полной приёмки используйте supervisor stream с этапа blind.')
        with Review() as review:
            result=review.stage(data,'result')
    print(qa.inline(result))
