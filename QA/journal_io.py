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


def list_runs(client,report):
    response=client.request('GET',address(report))
    runs=response.get('runs')
    need(isinstance(runs,list),'Нет списка прогонов.')
    for row in runs:
        need(isinstance(row,dict) and row.keys()=={'run','mode','started','ended','complete'} and
             j.matches(j.RUN,row['run']) and row['mode'] in j.MODES and type(row['complete']) is bool
             and j.timestamp(row['ended'])>=j.timestamp(row['started']),'Проверьте сводку прогонов.')
    return runs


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
    for name,label in [('list','Список прогонов'),('investigate','Сверить события выбранного сценария'),
                       ('review','Сохранить отдельный разбор из stdin'),('html','Выдать автономный HTML по запросу')]:
        command=actions.add_parser(name,help=label)
        command.add_argument('report')
        if name!='list':
            command.add_argument('run')
        if name in ('investigate','html'):
            command.add_argument('--case',required=name=='investigate')
            command.add_argument('--platform',choices=qa.PLATFORMS)
        if name=='review':
            command.add_argument('--approve',action='store_true')
    a=parser.parse_args(args)
    if a.action in ('start','append'):
        params=hub.read_input(sys.stdin.buffer,False)[0]
        events=params.pop('events',[])
        if a.action=='start':
            need(params.keys()<={'sources','task','base','plan'},'Проверьте входные данные журнала.')
            doc=j.start(a.mode,**params)
        else:
            need(params.keys()=={'journal'},'Ожидается текущий журнал и новые события.')
            doc=j.validate(params['journal'])
        for event in events:
            j.record(doc,**event)
        print(qa.inline(j.validate(doc)))
        return
    client=hub.Client()
    if a.action=='list':
        print(qa.inline({'runs':list_runs(client,a.report)}))
        return
    if a.action=='review':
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
        if a.action=='html':
            text=render(doc,reviews,filtered=bool(a.case or a.platform))
            result=dict(path=qa.handoff_file(text,None,prefix='QA-Journal-'+a.run,extension='.html'))
        else:
            checks=analyze(doc)
            result=dict(journal=doc,checks=checks,reviews=reviews)
            if not checks:
                result['notice']='Для выбранного сценария нет записей. Причина пока неизвестна.'
    print(qa.inline(result))
