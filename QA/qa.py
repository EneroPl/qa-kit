"""QA Kit. Product observations never go to a local registry."""
import sys
sys.dont_write_bytecode = True

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parent
ANDROID_VERSIONS = {'a14':'14','a16':'16','a17':'17'}
CLIENTS = {'pc':'ПК','mobile':'Мобильный веб',
           **{key:'Android '+v for key,v in ANDROID_VERSIONS.items()}}
PLATFORMS = {**CLIENTS,'backend':'Бэкенд','ios':'iOS','android':'Android'}
STATUSES = ['Исправлен','Повторяется','Частично исправлен','Повторно открыт','Не проверен','Заблокирован']
ANDROID = {*ANDROID_VERSIONS,'android'}


class Problem(ValueError):
    """Only messages intentionally safe to show to the user."""


def need(ok, message):
    if not ok:
        raise Problem(message)


def inline(value):
    return json.dumps(value,ensure_ascii=False,separators=(',',':'))


def platform_scope(value):
    if not value or value=='auto':
        return None
    keys = list(CLIENTS) if value=='all' else value.split(',')
    need(len(keys)==len(set(keys)) and set(keys)<=PLATFORMS.keys(),'Проверьте список платформ')
    return keys


def handoff_file(text,task,*,prefix='iOS-Check',extension='.md'):
    """Deliver one standalone task. Never overwrite a prior file or write a draft."""
    raw=text.encode('utf8')
    need(task is None or re.fullmatch('[1-9][0-9]{0,9}',str(task)),'Проверьте номер задачи.')
    label=prefix+('-'+str(task) if task is not None else '')
    for name in (label,label+'-'+hashlib.sha256(raw).hexdigest()[:12]):
        path=ROOT/(name+extension)
        if path.is_symlink():
            continue
        try:
            dest=open(path,'xb',opener=lambda p,f:os.open(p,f,0o600))
        except FileExistsError:
            if not path.is_file() or path.stat().st_size!=len(raw) or path.read_bytes()!=raw:
                continue
        else:
            try:
                with dest:
                    dest.write(raw)
            except BaseException:
                path.unlink(missing_ok=True)
                raise
        return str(path)
    raise Problem('Не удалось выдать документ без перезаписи чужого файла.')


def prepare_handoffs(facts,report,*,title=None,task=True,ios=True):
    """Render both from the same validated snapshot before any report POST or file write."""
    import mdreport
    prepared={}
    if task and mdreport.needs_handoff(facts):
        prepared['handoff']=mdreport.task_assignment(facts,report,title=title)
    options=facts.get('iosHandoff',False if facts.get('handoff') is False else {})
    if ios and options is not False:
        assignment=mdreport.ios_from_report(facts,report,options,title=title)
        if assignment:
            prepared['iosHandoff']=assignment
    return prepared


def handoff_previews(prepared):
    return {key+'Preview':summary for key,(_,summary) in prepared.items()}


def deliver_handoffs(prepared,task):
    result={}
    for name,(text,summary) in prepared.items():
        try:
            prefix='Task-Cases' if name=='handoff' else 'iOS-Check'
            result[name]=dict(summary,path=handoff_file(text,task,prefix=prefix))
        except (OSError,ValueError):
            # An accepted POST must never be retried to recover a local file.
            result[name+'Warning']='Не удалось записать памятку. Сверьте доступ к папке QA. Не повторяйте отправку.'
    return result


def local_report(data,scope,*,review_out=None):
    import journal
    import mdreport
    facts=data.get('facts',data)
    need('continuation' not in data and facts.get('mode')!='supplement',
         'Для допроверки используйте bot preview --handoff.')
    report=mdreport.publication(data,scope,review_out=review_out)
    return report,journal.prepare(data,report)


def ios_handoff(args):
    import diagnostics
    import mdreport
    platforms=platform_scope(args.platforms)
    need(platforms,'Укажите фактический охват проверки.')
    mac=args.host=='macos' or (args.host=='local' and diagnostics.host_os()=='macOS')
    if mac or args.ios=='complete' or not ANDROID.intersection(platforms):
        return {'needed':False}
    payload=json.loads(sys.stdin.buffer.read().decode('utf-8-sig'))
    if 'facts' in payload or 'checks' in payload:
        facts=payload.get('facts',payload)
        need('bugs' not in payload and 'bugs' not in facts,'Передайте только исходные факты без отдельного bugs.')
        report,_=local_report(payload,None)
        opts=facts.get('iosHandoff',{})
        if opts is False:
            return {'needed':False}
        active={p for c in facts['checks'] for p in c['cells'] if p in ANDROID}
        need(active<=set(platforms),'Не исключайте проверенные версии Android из задания.')
        need(isinstance(opts,dict),'Проверьте параметры задания на iOS.')
        opts=opts.copy()
        if args.host:
            opts['host']=args.host
        if args.ios:
            opts['ios']=args.ios
        job=mdreport.ios_from_report(facts,report,opts)
        if not job:
            return {'needed':False}
        text,summary=job
        return dict(summary,path=handoff_file(text,report.get('task')))
    if args.host is None and diagnostics.host_os()=='macOS':
        return {'needed':False}
    warning=('На iOS проверена только часть сценариев.' if args.ios=='partial' else
             'Тестирование прошло без проверки приложения на iOS.')
    text,count=mdreport.ios_assignment(payload,platforms,partial=args.ios=='partial')
    path=handoff_file(text,payload.get('task'))
    return dict(needed=True,warning=warning,count=count,path=path)


def main(args=None):
    args = sys.argv[1:] if args is None else args
    if args[:1]==['hub']:
        raise Problem('Доступ к QA Hub отключён. Используйте python qa.py bot --help.')
    if args[:1]==['bot']:
        import hub
        return hub.main(args[1:])
    if args[:1]==['time']:
        import diagnostics
        return diagnostics.timing_cli(args[1:])
    if args[:1]==['journal']:
        import journal_io
        return journal_io.main(args[1:])
    if args[:1]==['supervisor']:
        import supervisor
        return supervisor.main(args[1:])
    parser = argparse.ArgumentParser(description='QA Kit. Команды документов — qa.py bot --help')
    parser.add_argument('--kit-version',action='version',version=(ROOT/'qa-acceptance'/'VERSION').read_text('utf8').strip())
    commands = parser.add_subparsers(dest='command',required=True)
    commands.add_parser('time',help='Хронометраж прогона и параллельных этапов')
    commands.add_parser('journal',help='Журнал прогона и разбор пропусков')
    commands.add_parser('supervisor',help='Независимая сверка плана и результата, статистика')
    ready=commands.add_parser('android-ready',help='Дождаться загрузки выбранного эмулятора и сверить ОС и API')
    ready.add_argument('--emulator',required=True)
    ready.add_argument('--platform',choices=ANDROID_VERSIONS,default='a17')
    ready.add_argument('--timeout',type=int,default=120)
    ready.add_argument('--sdk',type=Path)
    diff=commands.add_parser('fix-diff',help='Локально сверить исправление с SHA проверяемой сборки')
    diff.add_argument('--checkout',type=Path,required=True)
    diff.add_argument('--fix',required=True)
    diff.add_argument('--tested',required=True)
    diff.add_argument('--parent',help='SHA родителя для сравнения при слиянии')
    doctor = commands.add_parser('doctor',help='Диагностика без запуска клиента и записи результатов')
    doctor.add_argument('--platforms',default='auto')
    doctor.add_argument('--no-planfix',action='store_true',help=argparse.SUPPRESS)
    doctor.add_argument('--ports')
    doctor.add_argument('--sdk',type=Path)
    doctor.add_argument('--devices',action='store_true',help='Число возможных устройств для указанных мобильных платформ')
    doctor.add_argument('--checkout',type=Path,help='Только указанный проект')
    doctor.add_argument('--backend-checkout',type=Path)
    doctor.add_argument('--expected-branch')
    doctor.add_argument('--expected-sha')
    doctor.add_argument('--expected-backend-branch')
    doctor.add_argument('--expected-backend-sha')
    commands.add_parser('source-scan',help='Разметить материалы из stdin, роли, ввод и зависимые элементы')
    commands.add_parser('analog-scan',help='Найти связанные поля в переданных через stdin компонентах Vue')
    coverage=commands.add_parser('coverage',help='Сверить план с фактами из stdin без отчёта')
    coverage.add_argument('--platforms',default='auto')
    for command,label in [('plan-audit','Сверить роли, связи и риски до полного прогона'),
                          ('retest-plan','Разделить исходные конфигурации выбранных багов до запуска'),
                          ('task-handoff','Выдать памятку по задаче из фактов без обращения к сервису'),
                          ('preflight','Проверить факты перед отправкой без сети и файлов')]:
        commands.add_parser(command,help=label).add_argument('--platforms',default='auto')
    handoff=commands.add_parser('ios-handoff',help='Выдать задание по багам Android для проверки на iOS')
    handoff.add_argument('--platforms',required=True)
    handoff.add_argument('--host',choices=['local','macos','other','unknown'],
                         help='ОС пользователя. Для локальной сессии определяется автоматически')
    handoff.add_argument('--ios',choices=['none','partial','complete'],
                         help='Фактический охват в приложении iOS')
    summary = commands.add_parser('summary',help='Краткая диагностика лога или JSON от Vitest и Jest')
    source=summary.add_mutually_exclusive_group(required=True)
    source.add_argument('--file',type=Path)
    source.add_argument('--stdin',action='store_true')
    summary.add_argument('--exit-code',type=int)
    summary.add_argument('--expected-tests',type=int)
    a = parser.parse_args(args)
    import diagnostics
    if a.command=='source-scan':
        print(inline(diagnostics.source_scan(json.loads(sys.stdin.buffer.read().decode('utf-8-sig')))))
    elif a.command=='analog-scan':
        print(inline(diagnostics.analog_scan(json.loads(sys.stdin.buffer.read().decode('utf-8-sig')))))
    elif a.command=='android-ready':
        print(inline(diagnostics.android_ready(a.emulator,a.platform,a.timeout,a.sdk)))
    elif a.command=='fix-diff':
        print(inline(diagnostics.fix_diff(a.checkout,a.fix,a.tested,a.parent)))
    elif a.command=='ios-handoff':
        print(inline(ios_handoff(a)))
    elif a.command in ('coverage','plan-audit','retest-plan','preflight','task-handoff'):
        import mdreport
        import history
        data=json.loads(sys.stdin.buffer.read().decode('utf-8-sig'))
        facts=data.get('facts',data)
        scope=platform_scope(a.platforms)
        if a.command=='plan-audit':
            need(facts.get('mode','full')=='full','Аудит плана относится к полной приёмке.')
            result=mdreport.plan_audit(facts,scope)
            if not data.get('materials'):
                result['ready']=False
                result['gaps'].append('Для сверки передайте исходные материалы рядом с facts в materials.')
            else:
                actual=diagnostics.source_scan(data['materials'])
                indexed={key:src for key,src in (facts.get('audit') or {}).get('inventory',{}).items()
                         if 'count' in src}
                if actual!=indexed:
                    result['ready']=False
                    result['gaps'].append('Изменились исходные материалы. Повторите source-scan и сверьте связи.')
            if result['ready']:
                result['review']=mdreport.intake_stamp(facts['audit'],facts['plan'])
            result['reviewed']=len(result.pop('records'))
        elif a.command=='retest-plan':
            if facts.get('kind')=='bug':
                facts={'issues':[facts]}
            result=history.retest_plan(facts,scope)
        elif a.command=='task-handoff':
            need('continuation' not in data and facts.get('mode')!='supplement',
                 'Для дополнения нужна объединённая матрица. Используйте bot preview --handoff.')
            result={'needed':mdreport.needs_handoff(facts)}
            if result['needed']:
                report,_=local_report(data,scope)
                result.update(deliver_handoffs(prepare_handoffs(facts,report,ios=False),report.get('task')))
        elif a.command=='preflight':
            import journal
            import supervisor
            review={}
            report,trace=local_report(data,scope,review_out=review)
            oversight=supervisor.enforce(data,report,trace,review)
            result=dict(decision=report['recap']['decision'],checks=len(report['checks']),
                        issues=len(report['issues']),observations=len(report['retests']),
                        failureLinks=mdreport.failure_summary(report))
            if oversight is not None:
                result['supervisor']=oversight
            if trace:
                result['journalPreview']=journal.summary(trace)
            result.update(handoff_previews(prepare_handoffs(facts,report)))
            if facts.get('plan'):
                result['coverage']=review
            else:
                result.update({k:review[k] for k in ('analogGaps','inputGaps','displayGaps','selfReview')})
        else:
            result=mdreport.coverage(facts,scope)
            if 'supervision' in data:
                import supervisor
                result['supervisor']=supervisor.enforce(data,None,None,result)
        print(inline(result))
    elif a.command=='summary':
        print(inline(diagnostics.summary(a.file,exit_code=a.exit_code,expected=a.expected_tests)))
    else:
        result=diagnostics.doctor(a.checkout,platform_scope(a.platforms),sdk=a.sdk,ports=a.ports,
                                  backend=a.backend_checkout,devices=a.devices)
        print(inline(result))
        for key,label,branch,sha in (
            ('frontend','фронтенда',a.expected_branch,a.expected_sha),
            ('backend','бэкенда',a.expected_backend_branch,a.expected_backend_sha),
        ):
            state=result.get(key,{})
            if branch:
                need(state.get('branch')==branch,'Не подтверждена целевая ветка '+label)
            if sha:
                need(re.fullmatch('[a-fA-F0-9]{7,64}',sha)
                     and state.get('sha','').lower().startswith(sha.lower()),
                     'Не подтверждена целевая ревизия '+label)


if __name__=='__main__':
    sys.modules['qa']=sys.modules[__name__]
    try:
        main()
    except Problem as error:
        sys.exit('QA: '+str(error))
    except (OSError,ValueError,KeyError,TypeError,AttributeError,IndexError,subprocess.SubprocessError):
        sys.exit('QA: проверьте параметры, входные данные и доступность сервиса.')
