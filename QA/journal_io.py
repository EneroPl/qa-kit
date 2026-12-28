"""Separate QA Bot journal transport, narrow investigations and explicit offline export."""
import argparse
from datetime import datetime, timezone
from html import escape
import json
import re
import secrets
import sys

import hub
import journal as j
import mdreport as md
import qa
from qa import need


def address(report,run=None,*,reviews=False,case=None,platform=None):
    path=hub.report_path(report)+'/journals'
    if run is None:
        return path
    need(j.matches(j.RUN,run),'Проверьте ID прогона.')
    path+='/'+run+('/reviews' if reviews else '')
    query=[]
    if case is not None:
        query.append('case='+j.identifier(case))
    if platform is not None:
        need(platform in qa.PLATFORMS,'Проверьте платформу выборки.')
        query.append('platform='+platform)
    return path+('?'+'&'.join(query) if query else '')


SUMMARY={'run','mode','started','ended','complete'}
TASK_SUMMARY=SUMMARY|{'report','rid','tag','cases'}


def check_summary(row):
    need(isinstance(row,dict) and SUMMARY<=row.keys() and j.matches(j.RUN,row['run'])
         and row['mode'] in j.MODES and type(row['complete']) is bool
         and j.timestamp(row['ended'])>=j.timestamp(row['started']),'Проверьте сводку прогонов.')


def list_runs(client,report):
    response=client.request('GET',address(report))
    runs=response.get('runs')
    need(isinstance(runs,list),'Нет списка прогонов.')
    for row in runs:
        check_summary(row)
        need(row.keys()==SUMMARY,'Неожиданные поля списка прогонов.')
    return runs


def task_runs(client,task):
    """Read every author-scoped page before selecting a run. Never use the global feed."""
    need(j.matches(hub.NUMBER,task),'Укажите номер основной задачи.')
    path='/api/tasks/'+task+'/journals'
    cursor=None
    seen=set()
    runs={}
    reports={}
    error='Не удалось проверить полный список журналов задачи. Повторите поиск.'
    while True:
        try:
            page=client.request('GET',path+('?cursor='+cursor if cursor else ''))
        except hub.HTTPError as exc:
            if exc.status==404 and not cursor:
                raise qa.Problem('Поиск журналов по задаче недоступен в QA Bot. Если известен отчёт, используйте journal list.') from None
            if cursor and exc.status in (400,404,409,422):
                raise qa.Problem(error) from None
            raise
        need(isinstance(page,dict) and page.keys()=={'task','runs','next'} and
             page['task']==task and isinstance(page['runs'],list),error)
        for row in page['runs']:
            check_summary(row)
            need(TASK_SUMMARY<=row.keys()<=TASK_SUMMARY|{'base'} and j.matches(j.REPORT,row['report'])
                 and j.matches(hub.NUMBER,row['rid']) and j.safe(row['tag'])
                 and ('base' not in row or j.matches(j.REPORT,row['base']) and row['base']!=row['report'])
                 and isinstance(row['cases'],list) and len(row['cases'])<=3000,error)
            key=(row['report'],row['run'])
            release=(row['rid'],row['tag'])
            need(key not in runs and reports.setdefault(row['report'],release)==release,error)
            ids=set()
            for case in row['cases']:
                need(isinstance(case,dict) and case.keys()=={'id','platforms'} and
                     j.identifier(case['id']) not in ids,error)
                ids.add(case['id'])
                platforms=case['platforms']
                need(isinstance(platforms,list) and all(isinstance(p,str) and p in qa.PLATFORMS for p in platforms)
                     and len(platforms)==len(set(platforms)),error)
            runs[key]=row
        cursor=page['next']
        if cursor is None:
            return list(runs.values())
        need(page['runs'] and j.matches(hub.CURSOR,cursor) and cursor not in seen,error)
        seen.add(cursor)


def verify_report(doc,task,row):
    need(isinstance(doc,dict) and doc.get('id')==row['report'] and str(doc.get('task'))==task and
         str(doc.get('rid'))==row['rid'] and doc.get('tag')==row['tag'] and
         not doc.get('sample') and doc.get('source')!='planfix','Отчёт не совпадает с задачей или релизом.')


def describe(client,task,runs):
    """Expose only labels from this run's scope. A merged report may include older checks."""
    wanted={}
    for row in runs:
        wanted.setdefault(row['report'],set()).update(c['id'] for c in row['cases'])
    result={}
    for row in runs:
        report=row['report']
        if report in result or not wanted[report]:
            continue
        doc=hub.document(client,report,'report.json')
        verify_report(doc,task,row)
        names={}
        for check in md.rows(doc,'checks'):
            key=check.get('id')
            if key in wanted[report]:
                need(key not in names,'Повторяется ID сценария в отчёте.')
                try:
                    names[key]=j.safe(check.get('name'))
                except qa.Problem:
                    names[key]=None
        result[report]=names
    return result


def find(client,task,*,release=None,mode=None,case=None,platform=None,report=None,run=None,names=False):
    """Select on exact constraints only. Free-form symptoms stay in the conversation."""
    if case is not None:
        j.identifier(case)
    if release is not None:
        j.safe(release)
    need((report is None or j.matches(j.REPORT,report)) and (run is None or report and j.matches(j.RUN,run))
         and (mode is None or mode in j.MODES) and (platform is None or platform in qa.PLATFORMS),
         'Проверьте параметры поиска журнала.')
    rows=task_runs(client,task)
    matches=[]
    for row in rows:
        if (release and release not in (row['rid'],row['tag']) or mode and mode!=row['mode'] or
                report and report!=row['report'] or run and run!=row['run']):
            continue
        cases=[c for c in row['cases'] if (not case or c['id']==case)
               and (not platform or platform in c['platforms'])]
        if cases or not (case or platform):
            matches.append(dict(row,cases=cases))
    result=dict(task=task,total=len(rows),runs=matches,selected=None)
    if names and matches:
        result['names']=describe(client,task,matches)
    if len(matches)==1:
        row=matches[0]
        result['selected']=dict(report=row['report'],run=row['run'])
    elif matches:
        result['notice']='Несколько прогонов. Сверьте условия, этап и релиз. Не выбирайте автоматически самый новый.'
    elif rows:
        result['notice']='Нет точного совпадения. Сверьте охват без фильтров. Сценарий мог отсутствовать в плане.'
    else:
        result['notice']='Для этой задачи нет доступных журналов. По этому ответу нельзя установить причину.'
    return result


def verify_selection(doc,task,row,platform):
    need(doc.get('task',task)==task and all(doc[k]==row[k] for k in SUMMARY|{'report'})
         and doc.get('base')==row.get('base'),'Журнал не совпадает с выбранным прогоном задачи.')
    cases={}
    for e in doc['events']:
        if 'case' in e:
            clients=cases.setdefault(e['case'],set())
            if 'platform' in e:
                clients.add(e['platform'])
    # Common events can survive a platform filter. Compare only platform-specific pairs then.
    expected={c['id']:set(c['platforms']) for c in row['cases']}
    if platform:
        cases={k:v for k,v in cases.items() if v}
        expected={k:{platform} for k in expected}
    need(cases==expected,'Сценарии журнала не совпадают с выбранной частью прогона.')


def verify_risks(snapshot,facts):
    task=str(facts.get('task',''))
    release=str(facts.get('release',''))
    need(isinstance(snapshot,dict) and set(snapshot)=={'task','release','branch','runs','open'}
         and j.matches(md.TASK,task) and j.matches(r'[A-Za-z0-9][A-Za-z0-9_.+-]{0,99}',release)
         and snapshot['task']==task and snapshot['release']==release
         and isinstance(snapshot['branch'],str) and snapshot['branch']==(facts.get('branch') or '') and type(snapshot['runs']) is int
         and snapshot['runs']>=0,'Сверьте историю задачи, релиза и ветки.')
    seen=set()
    for row in md.rows(snapshot,'open'):
        need(snapshot['runs'] and set(row)=={'id','name'} and j.identifier(row['id']) not in seen
             and md.audit_text(row['name']),'Повтор или неизвестный риск.')
        seen.add(row['id'])


def risk_name(text):
    # Never echo raw logs, URLs or private fields from historical reports.
    try:
        return j.safe(' '.join(text.split()))[:230]
    except qa.Problem:
        return 'Проверьте закрытые данные по исходному ID в журнале.'


def risks(client,task,release,branch=''):
    """Only signals, never statuses. No cross-task, cross-release or cross-branch matches."""
    need(j.matches(r'[A-Za-z0-9][A-Za-z0-9_.+-]{0,99}',release),'Укажите номер или точный тег релиза.')
    selected=find(client,task,release=release)['runs']
    need(len({(r['rid'],r['tag']) for r in selected})<=1,'Неоднозначный релиз. Укажите точный ID.')
    pending={}
    reports={}
    count=0
    for row in sorted(selected,key=lambda r:(r['ended'],r['started'],r['report'],r['run'])):
        report=row['report']
        if report not in reports:
            raw=hub.document(client,report,'report.json')
            verify_report(raw,task,row)
            need(isinstance(raw.get('branch') or '',str) and isinstance(raw.get('context') or '',str),
                 'Нельзя разобрать сведения из прошлого отчёта.')
            reports[report]=dict(branch=raw.get('branch') or '',context=raw.get('context') or '',
                checks={c['id']:c.get('name') or c['id'] for c in md.rows(raw,'checks')})
        meta=reports[report]
        if branch and meta['branch'] and meta['branch']!=branch:
            continue
        doc=read(client,report,row['run'])
        verify_selection(doc,task,row,None)
        count+=1
        def remember(key,label):
            pending[j.risk_id(task,row['rid'],meta['branch'],key)]=risk_name(label)
        if bool(branch)!=bool(meta['branch']):
            remember(report,'Не удалось подтвердить ветку прежней проверки. Сверьте применимость.')
        for e in doc['events']:
            if e['origin']=='kit' and e.get('effect') in ('riskOpen','riskDone'):
                key=j.identifier(e.get('evidence'))
                if e['effect']=='riskOpen':
                    pending.setdefault(key,risk_name(e['text']))
                else:
                    pending.pop(key,None)
            elif e['kind']=='decision' and e.get('status') not in ('na','pass','Исправлен'):
                case=e['case']
                label=meta['checks'].get(case,case)
                platform=e.get('platform','')
                remember((case,label,platform,e.get('bug'),e.get('systemIndex')),
                         f"{case}/{platform} · {label} · {e.get('status')}")
            elif e['kind']=='gap' and e.get('effect')!='auditGap':
                remember((e.get('case'),e.get('platform'),e['text']),e['text'])
        # Older clients could mention failed suites only in the report context.
        if tuple(map(int,doc['skill'].split('.')))<(3,0,5):
            for sentence in re.split(r'(?<=[.!?])\s+|\n+',meta['context']):
                if re.search(r'тест|vitest|jest',sentence,re.I) and re.search(
                        r'не прош|падени|упал|failed|сбо[йя]|не проверял',sentence,re.I):
                    remember(sentence,'Сигнал из старого отчёта · '+sentence)
    result=dict(task=task,release=release,branch=branch,runs=count,
                open=[dict(id=k,name=v) for k,v in sorted(pending.items())])
    verify_risks(result,result)
    return result


def check_risks(client,facts):
    snapshot=(facts.get('audit') or {}).get('history')
    if snapshot and 'unavailable' not in snapshot:
        verify_risks(snapshot,facts)
        current=risks(client,snapshot['task'],snapshot['release'],snapshot['branch'])
        need(snapshot==current,'История задачи изменилась. Обновите journal risks и сверьте план до отправки.')


def investigate(client,a):
    row=None
    need((a.report is None)==(a.run is None),'Для известного прогона нужны оба ID отчёта и прогона.')
    if a.task is not None:
        result=find(client,a.task,release=a.release,mode=a.mode,report=a.report,run=a.run,
                    case=a.case,platform=a.platform)
        if not result['selected']:
            return result
        row=result['runs'][0]
        report,run=row['report'],row['run']
        verify_report(client.request('GET',hub.report_path(report)),a.task,row)
    else:
        need(a.report and a.run and a.release is None and a.mode is None,
             'Укажите --task с номером основной задачи или пару ID отчёта и прогона.')
        report,run=a.report,a.run
    filt=dict(case=a.case,platform=a.platform)
    doc=read(client,report,run,**filt)
    if row is not None:
        verify_selection(doc,a.task,row,a.platform)
    if a.scope:
        import supervisor
        result=dict(report=report,run=run,mode=doc['mode'],complete=doc['complete'],sources=doc['sources'],
                    scope=[e for e in doc['events'] if e['kind'] in ('scope','plan','setup','change','gap')])
        stats=supervisor.stats_from(doc)
        if stats is not None:
            result['supervisor']=stats
        return result
    checks=analyze(doc)
    reviews=read(client,report,run,reviews=True,**filt)
    result=dict(journal=doc,checks=checks,reviews=reviews)
    if not checks:
        result['notice']='Для выбранного сценария нет записей. Причина пока неизвестна.'
    return result


def read(client,report,run,*,case=None,platform=None,reviews=False):
    path=address(report,run,case=case,platform=platform,reviews=reviews)
    response=client.request('GET',path)
    if reviews:
        need(isinstance(response,dict) and isinstance(response.get('reviews'),list),'Нет списка разборов.')
        rows=[j.validate_review(row) for row in response['reviews']]
    else:
        doc=j.validate(response,final=True)
        need(doc['report']==report and doc['run']==run,'Получен журнал другого отчёта или прогона.')
        rows=doc['events']
    for key,value in [('case',case),('platform',platform)]:
        need(value is None or all(row.get(key,value)==value for row in rows),
             'Сервис вернул данные вне выбранной части журнала.')
    return rows if reviews else doc


def equivalent(left,right):
    """Only the times of the client's final receipt and computed decision may differ."""
    def projection(doc):
        events=[{k:v for k,v in e.items() if k!='at'} if e['origin']=='kit' and
                e['kind'] in ('decision','delivery') else e for e in doc['events']]
        return {**doc,'ended':None,'events':events}
    return projection(left)==projection(right)


def store(client,report,run,body,*,review=False):
    key=body['id'] if review else run
    expected={'id':key} if review else {'run':run,'report':report}
    path=address(report,run,reviews=True) if review else address(report)
    try:
        ack=client.request('POST',path,hub.packed(body),key=key)
        if not isinstance(ack,dict) or any(ack.get(k)!=v for k,v in expected.items()):
            raise hub.Uncertain('Нет точной квитанции.')
    except (hub.Uncertain,hub.HTTPError) as error:
        conflict=isinstance(error,hub.HTTPError)
        if conflict and error.status!=409:
            raise
        # A missing receipt is never permission to retry a POST.
        try:
            if review:
                rows=read(client,report,run,reviews=True,case=body['case'],platform=body['platform'])
                found=body in rows
            else:
                found=equivalent(read(client,report,run),body)
        except (ValueError,OSError,AttributeError,TypeError,KeyError):
            found=False
        if not found:
            if conflict:
                raise
            raise hub.Uncertain('Сохранение не подтверждено. Сверьте запись чтением без повтора POST.') from None
    return expected


def deliver(client,trace,result):
    outcome=dict(run=trace['run'],saved=False,complete=trace['complete'])
    if result.get('saved') is not True:
        return dict(outcome,reason='Пока нет подтверждённого отчёта. Журнал не отправлен.')
    try:
        doc=j.finish(trace,result['id'])
        store(client,doc['report'],doc['run'],doc)
        outcome['saved']=True
    except hub.HTTPError as exc:
        outcome.update(status=exc.status,reason='Сервис не принял журнал. Не повторяйте отправку отчёта.')
    except hub.Uncertain:
        outcome.update(saved=None,reason='Сохранение журнала не подтверждено. Проверьте список прогонов.')
    except (ValueError,OSError,AttributeError,TypeError,KeyError,IndexError):
        outcome.update(reason='Не удалось сохранить журнал. Основной отчёт уже сохранён.')
    return outcome


def analyze(doc):
    """Report gaps independent of the later bug's time of introduction."""
    groups={}
    for e in doc['events']:
        if 'case' in e:
            groups.setdefault(j.unit(e),[]).append(e)
    result=[]
    for (case,p,bug,idx),events in groups.items():
        decision=next((e.get('status') for e in reversed(events) if e['kind']=='decision'),None)
        facts=dict(case=case,platform=p,decision=decision,
                   evidence=[e['evidence'] for e in events if 'evidence' in e],
                   recordedGaps=[e['text'] for e in events if e['kind']=='gap'],
                   failed=[e['effect'] for e in events if e['kind']=='observe' and e.get('status')=='fail'],
                   open=[] if decision=='na' else j.assess(events))
        if bug is not None:
            facts['bug']=bug
        if idx is not None:
            facts['systemIndex']=idx
        result.append(facts)
    return result


NAMES=dict(scope='Охват',plan='План',change='Изменение',setup='Подготовка',action='Действие',
           observe='Наблюдение',gap='Пробел',decision='Решение',cleanup='Очистка',delivery='Отчёт')
ORIGINS=dict(manual='Исполнитель',driver='Драйвер',test='Автотест',user='Пользователь',
             summary='Сводка',kit='QA Kit')
STATES={'pass':'Пройдено','fail':'Ошибка','partial':'Частично','unknown':'Нет данных','na':'Неприменимо',
        'skip':'Пропущено','blocked':'Блокировка','note':'Заметка'}
MODES=dict(full='Приёмка',quick='Быстрая проверка',bug='Ретест бага',
           supplement='Допроверка',regression='Регресс')


def render(doc,reviews=(),*,filtered=False):
    """No scripts, embedded raw JSON, external resources or automatic browser opening."""
    j.validate(doc,final=True)
    def when(value):
        if value is None:
            return 'Без времени'
        return datetime.fromtimestamp(value/1000,timezone.utc).strftime('%H:%M:%S')
    def lines(items):
        return ' · '.join(escape(str(x)) for x in items if x is not None and x!='')
    events=[]
    for e in doc['events']:
        state=e.get('status')
        kind=e['kind']
        mood=('bad' if state in ('fail','Повторяется','Повторно открыт') else
              'gap' if kind=='gap' or state in ('unknown','blocked','partial','skip') else
              'ok' if state in ('pass','Исправлен') else '')
        tags=lines([e.get('case'),qa.PLATFORMS.get(e.get('platform')),e.get('bug'),
                    'Система '+str(e['systemIndex']) if 'systemIndex' in e else None,
                    'Попытка '+str(e['attempt']) if 'attempt' in e else None,e.get('effect'),
                    {'transition':'В момент действия','final':'Итоговое состояние'}.get(e.get('phase')),
                    e.get('source'),e.get('evidence'),ORIGINS[e['origin']]])
        system=lines(f'{k} — {v}' for k,v in e.get('system',{}).items())
        events.append(f'<li class="{mood}"><time>{when(e.get("at"))}</time><div>'
                      f'<b>{NAMES[kind]}</b> <strong>{escape(STATES.get(state,state or ""))}</strong>'
                      f'<p>{escape(e["text"])}</p><small>{tags}</small>'
                      +('<small>'+system+'</small>' if system else '')+'</div></li>')
    sources=''.join('<p>'+lines([s['id'],s['label'],s.get('revision')])+'</p>' for s in doc['sources'])
    details=[]
    for item in reviews:
        j.validate_review(item)
        rows=''.join(f'<dt>{label}</dt><dd>{escape(item[key])}</dd>' for key,label in
                     [('finding','Вывод'),('evidence','Доказательства'),('cause','Причина'),
                      ('prevention','Что изменить'),('verification','Как проверить')])
        details.append('<article><h3>'+lines([item['case'],qa.PLATFORMS[item['platform']]])+
                       '</h3><dl>'+rows+'</dl></article>')
    units=analyze(doc)
    gaps=sum(1 for e in doc['events'] if e['kind']=='gap')
    date=datetime.fromtimestamp(doc['started']/1000,timezone.utc).strftime('%d.%m.%Y')
    values=dict(HEADING='Задача №'+doc['task'] if doc.get('task') else 'Журнал проверки',
                MODE=MODES[doc['mode']],DATE=date,SKILL=escape(doc['skill']),
                REPORT=doc['report'],RUN=doc['run'],EVENTS=''.join(events),
                SCOPE='Выборка' if filtered else 'Весь журнал',COUNT=str(len(units)),
                GAPS=str(gaps),COMPLETE='Полный журнал' if doc['complete'] else 'Неполный журнал',
                SOURCES=sources or '<p>Источники не зафиксированы.</p>',
                REVIEWS=''.join(details) or '<p>Сохранённых выводов по этой выборке пока нет.</p>')
    template=(qa.ROOT/'templates/journal.html').read_text('utf8')
    return re.sub(r'\{\{([A-Z]+)\}\}',lambda m:values[m[1]],template)


def main(args):
    parser=argparse.ArgumentParser(description='QA Journal · события прогона и разбор пропусков')
    actions=parser.add_subparsers(dest='action',required=True)
    begin=actions.add_parser('start',help='Начать журнал в памяти с планом из stdin')
    begin.add_argument('mode',choices=j.MODES)
    actions.add_parser('append',help='Добавить текущие события в объект из stdin')
    search=actions.add_parser('find',help='Найти свои прогоны по номеру основной задачи')
    prior=actions.add_parser('risks',help='Собрать открытые риски перед полной приёмкой')
    prior.add_argument('task')
    prior.add_argument('--release',required=True)
    prior.add_argument('--branch',default='')
    search.add_argument('task')
    search.add_argument('--report',help='Ограничить поиск одним отчётом этой задачи')
    search.add_argument('--names',action='store_true',help='Добавить названия только найденных сценариев')
    search.add_argument('--case')
    investigation=actions.add_parser('investigate',help='Сверить события выбранного сценария или охват')
    investigation.add_argument('report',nargs='?')
    investigation.add_argument('run',nargs='?')
    investigation.add_argument('--task',help='Номер основной задачи для поиска и сверки прогона')
    target=investigation.add_mutually_exclusive_group(required=True)
    target.add_argument('--case')
    target.add_argument('--scope',action='store_true',help='Сверить план и пробелы без подробностей других проверок')
    for command in (search,investigation):
        command.add_argument('--platform',choices=qa.PLATFORMS)
        command.add_argument('--release',help='Точный тег или номер релиза')
        command.add_argument('--mode',choices=j.MODES)
    for name,label in [('list','Список прогонов'),
                       ('review','Сохранить отдельный разбор из stdin'),('html','Выдать автономный HTML по запросу')]:
        command=actions.add_parser(name,help=label)
        command.add_argument('report')
        if name!='list':
            command.add_argument('run')
        if name=='html':
            command.add_argument('--case')
            command.add_argument('--platform',choices=qa.PLATFORMS)
        if name=='review':
            command.add_argument('--approve',action='store_true')
    a=parser.parse_args(args)
    if a.action in ('start','append'):
        params=hub.read_input(sys.stdin.buffer,False)[0]
        events=params.pop('events',[])
        if a.action=='start':
            need(params.keys()<={'sources','task','base','plan','audit','supervision'},'Проверьте входные данные журнала.')
            doc=j.start(a.mode,**params)
        else:
            need('journal' in params and params.keys()<={'journal','plan','audit','analogs'}
                 and isinstance(params.get('analogs',{}),dict),'Ожидается текущий журнал и новые события.')
            doc=j.validate(params['journal'])
            if 'audit' in params:
                j.mark_audit(doc,params['audit'])
            for bug,review in params.get('analogs',{}).items():
                j.mark_analogs(doc,bug,review)
            j.add_plan(doc,params.get('plan',[]))
        for event in events:
            j.record(doc,**event)
        print(qa.inline(j.validate(doc)))
        return
    client=hub.Client()
    if a.action=='list':
        print(qa.inline({'runs':list_runs(client,a.report)}))
        return
    if a.action=='risks':
        result=risks(client,a.task,a.release,a.branch)
    elif a.action=='find':
        result=find(client,a.task,case=a.case,platform=a.platform,release=a.release,mode=a.mode,
                    report=a.report,names=a.names)
    elif a.action=='investigate':
        result=investigate(client,a)
    elif a.action=='review':
        need(a.approve,'Сохранение разбора требует отдельного поручения.')
        review=hub.read_input(sys.stdin.buffer,False)[0]
        review.setdefault('id',secrets.token_hex(8))
        j.validate_review(review)
        read(client,a.report,a.run,case=review['case'],platform=review['platform'])
        result=store(client,a.report,a.run,review,review=True)
    else:
        filt=dict(case=a.case,platform=a.platform)
        doc=read(client,a.report,a.run,**filt)
        reviews=read(client,a.report,a.run,reviews=True,**filt)
        text=render(doc,reviews,filtered=bool(a.case or a.platform))
        result=dict(path=qa.handoff_file(text,None,prefix='QA-Journal-'+a.run,extension='.html'))
    print(qa.inline(result))
