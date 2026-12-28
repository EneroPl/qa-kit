"""Coverage, task and iOS handoffs, emergency Markdown. Reports travel as JSON."""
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


def ios_assignment(data,platforms,*,partial=False,verified=False):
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
        lines.extend(['По текущим наблюдениям Android нет отдельных заданий для iOS.'
                      if verified else 'В переданном списке нет заданий. Полнота списка не проверена.',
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


def ios_from_report(facts,report,options,*,title=None):
    """Use only Android cells actually checked now, even on a merged report."""
    from diagnostics import host_os
    need(isinstance(options,dict) and options.keys()<={'host','ios','checked','limitations'},
         'Для iOS используйте те же факты проверки. Отдельный список багов не нужен.')
    host=options.get('host','local')
    ios=options.get('ios','none')
    checked=options.get('checked',[])
    need(host in ('local','macos','other','unknown') and ios in ('none','partial','complete')
         and isinstance(checked,list) and all(isinstance(key,str) for key in checked)
         and (not checked or ios=='partial'),'Проверьте охват iOS.')
    fresh={(row.get('id',f'C-{i+1:02d}'),p) for i,row in enumerate(facts['checks'])
           for p in row['cells'] if p in qa.ANDROID}
    fresh={pair for pair,cell in logical_cells(report) if pair in fresh and cell['status'] not in ('na','skip')}
    if not fresh or ios=='complete' or host=='macos' or (host=='local' and host_os()=='macOS'):
        return None
    links=failure_links(report)
    active={(key,pair[1]) for pair,ids in links.items() if pair in fresh for key in ids}
    need(set(checked)<={key for key,p in active},'Сверьте уже проверенные на iOS баги.')
    rows_by_id={bug['id']:bug for bug in report['issues']}
    jobs=[]
    for key,p in sorted(active):
        if key in checked:
            continue
        issue=rows_by_id[key]
        variants=issue.get('variants',{})
        values=dict(issue)
        for device in ('all','app','android'):
            values.update(variants.get(device,{}))
        # Only the steps can come from a portable iOS variant. The observation stays Android's.
        steps=variants.get('ios',{}).get('steps') or values.get('steps')
        if isinstance(steps,str):
            steps=[s.strip() for s in steps.splitlines() if s.strip()]
        need(steps and values.get('actual') and values.get('expected'),
             key+' — для передачи на iOS уточните шаги, ожидание и факт на Android.')
        jobs.append(dict(id=key,platform=p,status='fail',title=issue['title'],steps=steps,
                         expected=values['expected'],actual=values['actual'],reproduced=values.get('reproduced')))
    data=dict(task=report.get('task'),title=report.get('title') or facts.get('title') or title or 'Проверка приложения',
              bugs=jobs,limitations=options.get('limitations'))
    text,count=ios_assignment(data,{p for _,p in fresh},partial=ios=='partial',verified=True)
    need(count==len({key for key,p in active}-set(checked)),'Не все баги Android попали в задание для iOS.')
    warning=('На iOS проверена только часть сценариев.' if ios=='partial' else
             'Тестирование прошло без проверки приложения на iOS.')
    return text,dict(needed=True,warning=warning,count=count)


def has_text(value):
    return isinstance(value,str) and bool(value.strip())


SERVER_METHODS={'api':'API','integration':'Интеграционный тест','service':'Сервис','job':'Фоновая задача'}
CLIENT_METHODS={'ui','e2e','manual'}
REOPEN={'Повторяется','Частично исправлен','Повторно открыт'}


def direct(p,cell):
    method=cell.get('method')
    return method in SERVER_METHODS if p=='backend' else not method or method in CLIENT_METHODS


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


def logical_cells(report):
    """Return the original client keys, including Android 17 before wire translation."""
    for check in report['checks']:
        for p,cell in check['cells'].items():
            if p=='android' and 'a17' not in check['cells'] and cell.get('detail','').startswith('Android 17 · '):
                p='a17'
            yield (check['id'],p),cell


def related_checks(bug):
    links=bug.get('relatedChecks',{})
    need(isinstance(links,dict) and len(links)<=300,'Проверьте relatedChecks у бага.')
    for key,clients in links.items():
        need(isinstance(key,str) and re.fullmatch(KEY,key) and key!=bug.get('criterion')
             and isinstance(clients,list) and clients and all(isinstance(p,str) and p in qa.PLATFORMS for p in clients)
             and len(clients)==len(set(clients)),'Для связанных проверок укажите другой ID и точные платформы без повторов.')
    return links


def failure_links(report,*,strict=True):
    """Validate each failed cell, not merely the presence of a bug somewhere in the report."""
    cells=dict(logical_cells(report))
    failed={pair:set() for pair,cell in cells.items() if cell['status']=='fail' and direct(pair[1],cell)}
    latest={}
    for row in report.get('retests',[]):
        p=row['platform']
        if p=='android' and row.get('note','').startswith('Android 17 · '):
            p='a17'
        latest.setdefault((row['bug'],p),{})[row.get('systemIndex')]=row['status']
    for bug in report['issues']:
        if bug.get('confirmed') is False:
            continue
        primary=bug.get('criterion')
        extra=related_checks(bug)
        key=bug['id']
        need(not extra or primary,key+' — укажите основной criterion.')
        for case,clients in extra.items():
            for p in clients:
                need(not strict or (case,p) in failed,f'{key} — проверьте связь с {case}/{p}. Нужен действующий fail.')
        for (case,p),ids in failed.items():
            if case!=primary and p not in extra.get(case,[]):
                continue
            # Different devices of the same family can disagree. An old fixed card
            # is not evidence of a current failure, nor is an untested variant.
            statuses=latest.get((key,p),{})
            if statuses:
                matches=bool(set(statuses.values()) & REOPEN)
            elif p=='android':
                matches=any(s['platform']=='android' and (history.client_for(s)=='android' or
                            (case,history.client_for(s)) not in cells) for s in bug['systems'])
            else:
                matches=any(history.client_for(s)==p for s in bug['systems'])
            if matches and not bug.get('fixedDuringDevelopment'):
                ids.add(key)
            elif strict and case!=primary:
                raise qa.Problem(f'{key} — нет подтверждения на {case}/{p}. Сверьте systems и ретест.')
    missing=[case+'/'+p for (case,p),ids in failed.items() if not ids]
    need(not strict or not missing,'Без карточки подтверждённого бага остались '+', '.join(missing)+
         '. Сверьте criterion, relatedChecks и конфигурации воспроизведения. Публикация остановлена.')
    return failed


def failure_summary(report):
    return {case+'/'+p:sorted(ids) for (case,p),ids in failure_links(report).items()}


# Keep the independent inventory outside checks. A matrix can be complete for a bad plan.
RISK_GROUPS={'roles':'роли','flows':'связанные сценарии','context':'контекст операции','recovery':'восстановление'}
BOUNDARY={'context':'binding','recovery':'rollback'}
INTAKE={'roleSources','inventory','links','access','aliases','separate','displays'}


def audit_text(value):
    import journal
    need(has_text(value) and len(value)<=250 and '\n' not in value and '\r' not in value,
         'Для риска нужны короткое основание и источник без личных данных (до 250 символов).')
    return journal.safe(value.strip())


def test_findings(suites):
    """Account for every failed test, including errors before collection and incomplete runs."""
    need(isinstance(suites,list),'Передайте список сводок автотестов.')
    seen=set()
    for suite in suites:
        need(isinstance(suite,dict) and isinstance(suite.get('summary'),dict),
             'Для запуска нужны id и summary.')
        key=suite.get('id')
        need(isinstance(key,str) and re.fullmatch(KEY,key) and key not in seen,'Проверьте ID запусков.')
        seen.add(key)
        summary=suite['summary']
        numbers=('failed','failedSuites','suiteErrors','skipped','total','passed','executed',
                 'missingNames','unexpectedNames')
        need(all(type(summary.get(n,0)) is int and summary.get(n,0)>=0 for n in numbers),
             'Нужны фактические счётчики автотестов.')
        failed=summary.get('failed',0)
        clean=(summary.get('complete') is True and summary.get('exitCode')==0 and
               summary.get('total',0)>0 and summary.get('passed')==summary.get('total')==summary.get('executed')
               and not any(summary.get(n) for n in ('failed','failedSuites','skipped','firstFailures',
                                                      'missingNames','unexpectedNames')))
        failures=rows(summary,'firstFailures')
        need(all(type(f.get('failed')) is int and f['failed']>=0 for f in failures),
             'Проверьте сведения о падениях автотестов.')
        failed=max(failed,sum(f['failed'] for f in failures))
        errors=max(summary.get('suiteErrors',0),sum(f['failed']==0 for f in failures))
        missing=bool(summary.get('skipped') or summary.get('missingNames') or summary.get('unexpectedNames'))
        minimum=0 if clean and not errors else max(1,max(summary.get('failedSuites',0),failed+errors)+int(missing))
        entries=rows(suite,'findings')
        need(len(entries)>=minimum and (minimum or not entries),
             key+' — разберите каждый сбой или пробел запуска. Нужны findings, минимум '+str(minimum)+'.')
        need(len({audit_text(e.get('name')) for e in entries})==len(entries),
             key+' — различайте падения по имени теста и индексу.')
        for n,entry in enumerate(entries,1):
            yield key+'.'+str(n),entry


def source_audit(audit,plan,actors,assess,issues):
    """Compare the independent input index, the environment and the effective scenario list."""
    import diagnostics as diag
    inputs=audit.get('inventory',{})
    links=audit.get('links',{})
    access=audit.get('access',{})
    aliases=audit.get('aliases',{})
    need(all(isinstance(x,dict) for x in (inputs,links,access,aliases)),
         'Сверьте inventory, links, access и aliases.')
    kinds=set()
    refs=set()
    environments=set()
    signals=set()
    assignments=[]
    linked_task=False
    need(isinstance(audit.get('separate',{}),dict),'Укажите решения по пересечениям по именам ролей.')
    covered=set()
    for source,src in inputs.items():
        need(isinstance(source,str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,39}',source)
             and isinstance(src,dict) and isinstance(src.get('kind'),str)
             and src['kind'] in diag.SOURCE_KINDS,'Проверьте ID и тип источника.')
        kind=src['kind']
        kinds.add(kind)
        if 'open' in src or 'exclude' in src:
            need(set(src)<={'kind','open','exclude','authority'} and
                 ('exclude' not in src or kind in ('docs','design')),
                 'Нельзя исключить постановку или проверку окружения.')
            assess('source',diag.SOURCE_KINDS[kind],dict(source=source,**{k:v for k,v in src.items() if k!='kind'}))
            continue
        count=src.get('count')
        hints=src.get('hints',{})
        methods=src.get('methods',{})
        need(set(src)<={'kind','count','hints','stamp','methods','displays'} and type(count) is int and 0<count<=10000
             and isinstance(methods,dict) and all(isinstance(v,list) and all(m in diag.INPUT_CUES for m in v)
                                                   for v in methods.values())
             and isinstance(src.get('stamp'),str) and re.fullmatch('[a-f0-9]{16}',src['stamp'])
             and isinstance(hints,dict) and all(isinstance(k,str) and re.fullmatch(r'[1-9][0-9]{0,3}|10000',k)
             and int(k)<=count for k in hints),'Пересоберите индекс материалов через source-scan.')
        if kind=='environment':
            environments.add(source)
        for n in range(1,count+1):
            ref=source+'.'+str(n)
            refs.add(ref)
            names=hints.get(str(n),[])
            need(isinstance(names,list) and all(isinstance(name,str) and name in diag.ROLE_CUES for name in names),
                 'Сверьте роли из source-scan.')
            signals.update(names)
            if ref not in links:
                issues.append(ref+' — нет решения по пункту источника')
                continue
            value=links[ref]
            if isinstance(value,dict):
                need(set(value)<={'open','exclude','authority'},'Укажите ID сценариев либо причину по '+ref+'.')
                assess('source',ref,dict(value,source=source))
                continue
            cases=[value] if isinstance(value,str) else value
            need(isinstance(cases,list) and cases and all(isinstance(c,str) and re.fullmatch(KEY,c) for c in cases)
                 and len(set(cases))==len(cases),'Проверьте сценарии по '+ref+'.')
            linked_task |= kind=='task'
            if str(n) in methods:
                paths=set()
                for case in cases:
                    cfg=plan.get(case,{}).get('input',{})
                    if isinstance(cfg,dict):
                        paths.add(cfg.get('via'))
                        paths.update(cfg.get('omit',{}))
                for via in methods[str(n)]:
                    if via not in paths:
                        issues.append(ref+' — сверьте способ ввода '+via+' с планом')
            if names:
                assignments.append((ref,names,cases))
            for case in cases:
                assess('source',ref,dict(case=case,source=source))
                covered.add(case)
    for kind,label in diag.SOURCE_KINDS.items():
        if kind not in kinds:
            issues.append('не рассмотрен источник — '+label)
    if set(links)-refs:
        issues.append('есть связи с отсутствующими пунктами, сверьте источники')
    if not linked_task:
        issues.append('основная задача не связана ни с одним сценарием')
    for case,spec in plan.items():
        if not isinstance(spec.get('source'),str) or 'count' not in inputs.get(spec.get('source'),{}):
            issues.append(case+' — источник отсутствует в перечне')
    if set(audit.get('roleSources',{}))-set(inputs):
        issues.append('у роли нет исходного материала')
    roles=audit.get('roles',{})
    resolved={name:name for name in actors}
    for name in sorted(signals-actors):
        alias=aliases.get(name)
        if alias is None:
            issues.append('разберите упоминание в материалах — '+name)
        elif isinstance(alias,dict) and set(alias)=={'role','basis'}:
            need(isinstance(alias['role'],str) and audit_text(alias['basis']),
                 'Подтвердите соответствие названий роли.')
            if alias['role'] not in actors:
                issues.append(name+' — соответствующая роль отсутствует в материалах')
            else:
                resolved[name]=alias['role']
        else:
            need(isinstance(alias,dict) and set(alias)<={'source','exclude','authority','open'},
                 'Проверьте основание для упоминания '+name+'.')
            assess('source',name,alias)
    if set(aliases)-(signals-actors):
        issues.append('сверьте лишние уточнения по ролям')
    for ref,names,cases in assignments:
        active={resolved[name] for name in names if name in resolved
                and 'case' in roles.get(resolved[name],{})}
        if active and not any(plan.get(case,{}).get('role') in active for case in cases):
            issues.append(ref+' — упомянутая роль не проверяется в связанных сценариях')
    for role in sorted(set(access)-actors):
        issues.append('роль окружения отсутствует в исходном списке — '+audit_text(role))
    for role in sorted(actors):
        decision=roles.get(role,{})
        proof=access.get(role)
        if 'exclude' in decision and not proof:
            continue
        if not proof:
            issues.append(role+' — не проверены права в окружении')
            continue
        need(isinstance(proof,dict) and set(proof)=={'state','source','evidence'}
             and proof['state'] in ('own','delegated','allowed','denied','unavailable','unknown')
             and isinstance(proof['source'],str) and audit_text(proof['evidence']),
             'Для роли укажите состояние доступа, источник и подтверждение.')
        if 'exclude' in decision and decision.get('authority') in ('user','requirement'):
            continue
        if proof['source'] not in environments:
            issues.append(role+' — нет подтверждения из окружения')
        if proof['state'] in ('unavailable','unknown'):
            issues.append(role+' — нет доступа к проверке или неизвестны права')
        if resolved.get('Делегирование')==role and proof['state'] not in ('delegated','denied'):
            issues.append(role+' — сверьте право действовать от чужого имени')
        if 'case' not in decision:
            continue
        if decision['case'] not in covered:
            issues.append(role+' — основной сценарий роли не связан с материалами')
        if proof['state']=='delegated':
            # Separately testing a delegate and a context switch misses their interaction.
            groups=[{v['case'] for v in audit.get(key,{}).values() if 'case' in v}
                    for key in ('flows','context')]
            required=[g for g in groups if g]
            if required and not any(c in covered and plan.get(c,{}).get('role')==role
                                    for c in set.intersection(*required)):
                exception=audit.get('separate',{}).get(role)
                if exception is None:
                    issues.append(role+' — нет совместной проверки делегирования и связанных условий')
                else:
                    need(isinstance(exception,dict) and set(exception)<={'source','exclude','authority','open'},
                         'Обоснуйте раздельную проверку для '+role+'.')
                    assess('source',role,exception)


def display_text(text):
    """Only typography-neutral whitespace changes are safe without an explicit semantic observation."""
    return ' '.join(text.split()) if isinstance(text,str) else ''


def display_result(spec,cell,platform,outputs,expected,issues,conflicts):
    key=spec['id']+'/'+platform
    final=cell is not None
    if final:
        if not isinstance(cell,dict) or cell.get('display')!=spec['display'] or cell.get('status') not in ('pass','fail'):
            issues.append(key+' — не подтверждены параметр, режим и значение в клиенте')
            cell={}
        elif not cell.get('method') or not direct(platform,cell) or platform=='backend':
            # A component reproduction can identify a discrepancy but never satisfy acceptance.
            issues.append(key+' — нет прямой проверки отображения в клиенте')
    effects=rows(spec,'effects')
    for name in outputs:
        found=[e for e in effects if e.get('id')==name and isinstance(e.get('platforms',[]),list)
               and platform in e.get('platforms',[platform])]
        if len(found)!=1 or found[0].get('phase') not in ('transition','final') or not has_text(found[0].get('expected')):
            issues.append(key+' — нужен отдельный признак '+name)
            continue
        want=display_text(audit_text(found[0]['expected']))
        if expected.setdefault(name,want)!=want:
            issues.append(key+' — противоречивые ожидания '+name)
        if final and not display_text(cell.get(name)):
            issues.append(key+' — нет наблюдения '+name)
        elif final and cell.get('status')=='pass' and display_text(cell[name])!=want:
            issues.append(key+' — pass расходится с '+name)
            conflicts.append(key+'/'+name)


def display_audit(audit,plan,current,selected,issues,records,final,conflicts):
    """Match independent source signals to joint observations, not a union of unrelated passes."""
    import diagnostics as diag
    links=audit.get('links',{})
    pending={}
    for source,src in audit.get('inventory',{}).items():
        signals=src.get('displays',{})
        need(isinstance(signals,dict),'Сверьте сигналы отображения.')
        for index,signal in signals.items():
            need(isinstance(index,str) and re.fullmatch(r'[1-9]\d{0,4}',index) and int(index)<=src.get('count',0)
                 and isinstance(signal,dict) and 'outputs' in signal and set(signal)<={'outputs','units','values','flags'}
                 and all(isinstance(s,list) and all(isinstance(v,str) for v in s) for s in signal.values())
                 and set(signal['outputs'])<=set(diag.DISPLAY_CUES) and set(signal.get('units',[]))<=set(diag.PERIODS),
                 'Повторите source-scan для зависимых элементов.')
            ref=source+'.'+index
            if not isinstance(links.get(ref),dict):
                pending[ref]=signal
    covered=set()
    matched=set()
    def names(values):
        return (isinstance(values,list) and values and all(isinstance(x,str) and re.fullmatch(KEY,x)
                for x in values) and len(set(values))==len(values))
    for rule in rows(audit,'displays'):
        refs=rule.get('refs')
        need(names(refs) and set(refs)<=links.keys(),'Привяжите отображения к пунктам audit.links.')
        source=audit_text(', '.join(refs))
        if 'exclude' in rule or 'open' in rule:
            excluded='exclude' in rule
            need((set(rule)=={'refs','exclude','authority'} and rule['authority'] in ('user','requirement','evidence'))
                 or set(rule)=={'refs','open'},'Обоснуйте исключение зависимого элемента.')
            reason=audit_text(rule.get('exclude',rule.get('open')))
            if not excluded:
                issues.append(source+' — '+reason)
            records.append(dict(group='display',source=source,name=rule.get('authority','Уточнение'),
                                state='excluded' if excluded else 'open',basis=reason))
            covered.update((ref,None) for ref in refs)
            continue
        need(set(rule)=={'refs','target','variant','values','outputs','basis'},
             'Для зависимых элементов нужны refs, target, variant, values, outputs, basis.')
        target=audit_text(rule['target'])
        variant=audit_text(rule['variant'])
        values=rule['values']
        outputs=rule['outputs']
        need(re.fullmatch(KEY,target) and re.fullmatch(KEY,variant) and names(outputs)
             and not set(outputs)&{'main','status','display','method','detail','probe','binding','rollback'}
             and isinstance(values,list) and 2<=len(values)<=50
             and all(audit_text(x)==x for x in values) and len(set(values))==len(values),
             'Укажите разные значения для контроля и изменения, уникальные ID отображений.')
        label=target+'/'+variant
        start=len(issues)
        for ref in refs:
            signal=pending.get(ref,{})
            covered.add((ref,variant))
            for field,choices in [('outputs',outputs),('values',values)]:
                for item in sorted(set(signal.get(field,[]))-set(choices)):
                    issues.append(ref+' — в '+label+' пропущено '+item)
        # Each combination must exist for the same actor and client, with all dependent outputs.
        groups={}
        for case,spec in plan.items():
            choice=spec.get('display')
            if not isinstance(choice,dict) or (choice.get('target'),choice.get('variant'))!=(target,variant):
                continue
            if not all(isinstance(links[r],(str,list)) and case in ([links[r]] if isinstance(links[r],str) else links[r]) for r in refs):
                continue
            value=choice.get('value')
            need(set(choice)=={'target','variant','value'} and isinstance(value,str),'Проверьте display '+case)
            if value not in values:
                continue
            matched.add(case)
            cfg=spec.get('input')
            if cfg is not None and (not isinstance(cfg,dict) or cfg.get('target')!=target or cfg.get('want')!=value):
                issues.append(case+' — display расходится с планом ввода')
            if not has_text(spec.get('precondition')):
                issues.append(case+' — укажите исходное состояние отображения')
            for p in spec.get('platforms',selected):
                if p in spec.get('na',{}):
                    continue
                group=(audit_text(spec.get('role')),p,display_text(spec.get('precondition')))
                expected=groups.setdefault(group,{}).setdefault(value,{})
                cell=(current.get(case,{}).get('cells',{}).get(p) or {}) if final else None
                display_result(spec,cell,p,outputs,expected,issues,conflicts)
        if not groups:
            issues.append(source+' — нет совместной проверки '+label)
        for (role,p,_),group in groups.items():
            missing=[v for v in values if v not in group]
            if missing:
                issues.append(label+'/'+p+' — нет сочетания для '+str(role)+' и '+', '.join(missing))
            for name in outputs:
                texts=[v[name] for v in group.values() if name in v]
                if len(texts)!=len(set(texts)):
                    issues.append(label+'/'+p+' — одинаковое ожидание '+name+' для разных значений')
        records.append(dict(group='display',source=source,name=label,basis=audit_text(rule['basis']),
                            state='open' if len(issues)>start else 'checked' if final else 'planned'))
    for ref,signal in pending.items():
        if (ref,None) in covered:
            continue
        for unit in signal.get('units') or ['']:
            if not any(r==ref and (not unit or variant==unit) for r,variant in covered):
                issues.append(ref+' — сверьте зависимые элементы '+unit+' '+', '.join(signal['outputs']))
    for case,spec in plan.items():
        if 'display' in spec and case not in matched:
            issues.append(case+' — отображение вне сверенных сочетаний')


def intake_stamp(audit,plan):
    """Bind the reviewed source mapping and baseline. Later discoveries may be appended."""
    import hashlib
    import json
    data={k:v for k,v in audit.items() if k in INTAKE or k in RISK_GROUPS}
    data['plan']=[{k:row[k] for k in ('id','source','role','precondition','expected','effects','platforms',
                                        'risk','input','display','na','basis','actions') if row.get(k)} for row in plan]
    digest=hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    return str(len(plan))+'-'+digest[:24]


def reviewed(audit,plan):
    marker=audit.get('review')
    if not isinstance(marker,str) or not re.fullmatch('[1-9][0-9]{0,2}-[a-f0-9]{24}',marker):
        return False
    size=int(marker.split('-')[0])
    return size<=len(plan) and marker==intake_stamp(audit,plan[:size])


def plan_audit(facts,platforms=None,*,final=False):
    """No network or files. Return actionable gaps separately from confirmed product failures."""
    mode=facts.get('mode','full')
    full=mode=='full'
    audit=facts.get('audit')
    issues=[]
    records=[]
    displays=[]
    conflicts=[]
    if audit is None:
        return dict(ready=not full,gaps=['нет аудита плана'] if full else [],records=[])
    need(isinstance(audit,dict) and set(audit)<=set(RISK_GROUPS)|INTAKE|{'review','history','prior','suites','noTests'},
         'Проверьте разделы audit.')
    plan=history.keyed(rows(facts,'plan'),'плана')
    current=history.keyed(rows(facts,'checks'),'проверок') if final else {}
    allowed=platforms or list(qa.PLATFORMS)
    selected=facts.get('platforms') or allowed
    need(set(selected)<=set(allowed),'Сверьте платформы аудита.')
    if full:
        if not plan:
            issues.append('нет плана')
        for case,spec in plan.items():
            targets=spec.get('platforms',facts.get('platforms') or platforms or [])
            need(isinstance(targets,list) and len(set(targets))==len(targets) and set(targets)<=set(selected),
                 'Проверьте список клиентов '+case)
            excluded=spec.get('na',{})
            need(isinstance(excluded,dict) and set(excluded)<=set(targets)
                 and all(has_text(reason) for reason in excluded.values()),'Обоснуйте неприменимость '+case)
            if not targets or not has_text(spec.get('expected')):
                issues.append(case+' — нет клиента или ожидания')
            if not has_text(spec.get('role')) or not has_text(spec.get('source')):
                issues.append(case+' — укажите роль и источник')
        for p in sorted(set(facts.get('platforms') or platforms or [])):
            if not any(p in spec.get('platforms',selected) for spec in plan.values()):
                issues.append(p+' вне плана')
    else:
        need(not set(audit)&(set(RISK_GROUPS)|INTAKE|{'review','prior','history'}),
             'Не расширяйте охват точечной проверки или регресса. Передайте только сигналы автотестов.')

    def assess(group,name,item,identity=None):
        name=audit_text(name)
        need(isinstance(item,dict) and set(item)<={'name','source','case','role','open','exclude','basis','authority'}
             and sum(k in item for k in ('case','open','exclude'))==1,
             name+' — укажите ровно одно решение case, open или exclude.')
        source=audit_text(item.get('source'))
        label={**RISK_GROUPS,'source':'источник','test':'автотест','prior':'прежний риск'}[group]+' · '+name
        record=dict(group=group,name=name,source=source,state='open')
        if identity:
            record['id']=identity
        records.append(record)
        if 'exclude' in item:
            need(item.get('authority') in ('user','requirement','evidence'),
                 name+' — для исключения укажите authority и проверяемое основание.')
            record.update(state='excluded',basis=audit_text(item['exclude']))
            record['source']=item['authority']+' · '+source
            return
        if 'open' in item:
            record['basis']=audit_text(item['open'])
            issues.append(label+' — '+record['basis'])
            return
        case=item['case']
        need(isinstance(case,str) and re.fullmatch(KEY,case),'Проверьте ID проверки риска.')
        record['case']=case
        if group in ('prior','test'):
            record['basis']=audit_text(item.get('basis'))
        spec=plan.get(case) if full else current.get(case)
        if not spec:
            issues.append(label+' — нет '+case+' в охвате')
            return
        role=name if group=='roles' else item.get('role')
        if group in ('flows','context','recovery') and (not has_text(role) or not has_text(spec.get('precondition'))):
            issues.append(label+' — нужны роль и исходное состояние')
            return
        if role and role!=spec.get('role'):
            issues.append(label+' — другая роль в '+case)
            return
        targets=spec.get('platforms',facts.get('platforms') or platforms or []) if full else list(spec.get('cells',{}))
        targets=[p for p in targets if p not in spec.get('na',{})]
        if not targets:
            issues.append(label+' — нет применимого клиента')
            return
        if group in BOUNDARY:
            effect=BOUNDARY[group]
            found=[e for e in rows(spec,'effects') if e.get('id')==effect]
            if (len(found)!=1 or found[0].get('phase')!='transition' or not has_text(found[0].get('expected'))
                    or not isinstance(found[0].get('platforms',targets),list)
                    or not set(targets)<=set(found[0].get('platforms',targets)) or spec.get('phase','final')!='final'):
                issues.append(case+' — укажите переход '+effect+' и итог main')
                return
        if not final:
            record['state']='planned'
            return
        check=current.get(case,{})
        for p in targets:
            cell=check.get('cells',{}).get(p,{})
            if (not isinstance(cell,dict) or cell.get('status') not in ('pass','fail') or
                    not direct(p,cell) or not has_text(cell.get('detail')) or
                    any(spec.get(k) and spec[k]!=check.get(k) for k in ('role','precondition'))):
                issues.append(case+'/'+p+' — нет прямой проверки риска')
                return
            if group in BOUNDARY and cell['status']=='pass':
                first=cell.get(BOUNDARY[group])
                if not has_text(first) or first.strip()==cell['detail'].strip():
                    issues.append(case+'/'+p+' — нет отдельного наблюдения '+BOUNDARY[group])
                    return
        record['state']='checked'

    if full:
        # Transcribe actors when reading the sources, before deciding what to run.
        # Keep this inventory independent of both the role dispositions and the test plan.
        references=audit.get('roleSources',{})
        need(isinstance(references,dict),'Проверьте список участников по источникам.')
        actors=set()
        for source,names in references.items():
            need(isinstance(source,str) and re.fullmatch(KEY,source) and
                 isinstance(names,list) and names,'Укажите ID источника и список ролей.')
            for name in names:
                actors.add(audit_text(name))
        if not actors:
            issues.append('нет списка ролей из исходных материалов')
        for group,label in RISK_GROUPS.items():
            items=audit.get(group,{})
            need(isinstance(items,dict),'Нужен список по именам для '+label+'.')
            if not items:
                issues.append('не разобраны '+label)
            for name,item in items.items():
                assess(group,name,item)
        roles=set(audit.get('roles',{}))
        source_audit(audit,plan,actors,assess,issues)
        display_audit(audit,plan,current,selected,displays,records,final,conflicts)
        issues.extend(displays)
        if final and not reviewed(audit,rows(facts,'plan')):
            issues.append('нет актуальной сверки материалов и исходного плана через plan-audit')
        issues.extend('нет решения по роли из источника — '+role for role in sorted(actors-roles))
        issues.extend('роль не сверена с источниками — '+role for role in sorted(roles-actors))
        for role in sorted({s.get('role') for s in plan.values() if has_text(s.get('role'))}):
            if not any(r['group']=='roles' and r['name']==role and 'case' in r for r in records):
                issues.append('роль вне аудита — '+role)
        both={r['case'] for r in records if r['group']=='context' and 'case' in r}
        need(not any(r.get('case') in both for r in records if r['group']=='recovery'),
             'Проверяйте сохранение и восстановление после отказа отдельными сценариями.')
        previous=audit.get('history')
        decisions=audit.get('prior',{})
        need(isinstance(decisions,dict),'Проверьте решения по прежним рискам.')
        if not previous:
            issues.append('не проверена история задачи')
        elif isinstance(previous,dict) and 'unavailable' in previous:
            issues.append('история недоступна — '+audit_text(previous['unavailable']))
        else:
            import journal_io
            journal_io.verify_risks(previous,facts)
            for prior in previous['open']:
                key=prior['id']
                resolution=decisions.get(key,dict(source=key,open='не сопоставлен с новым планом'))
                assess('prior',prior['name'],resolution,key)
            need(set(decisions)<={r['id'] for r in previous['open']},'Неизвестный ID прежнего риска.')
        if not previous or 'unavailable' in previous:
            need(not decisions,'Для разбора прежних рисков нужен исходный список.')
    if not final:
        issues.extend(input_audit(facts,platforms,final=False)['gaps'])
    if final:
        suites=audit.get('suites',[])
        if 'noTests' in audit:
            need(not suites and isinstance(audit['noTests'],dict) and 'case' not in audit['noTests'],
                 'Объясните отсутствие автотестов отдельно от прогонов.')
            assess('test','Автотесты',audit['noTests'])
        elif full and not suites:
            issues.append('нет итогов автотестов или основания исключения')
        for key,item in test_findings(suites):
            assess('test',item.get('name'),item)
            records[-1]['run']=key
    gaps=list(dict.fromkeys(issues))
    return dict(ready=not gaps,gaps=gaps,records=records,displayGaps=displays,displayConflicts=conflicts)


INPUT_FLOWS={
    'effect':('input','final'),
    'local':('input','blur','close','read','reload'),
    'remote':('input','blur','close','request','response','read','reload'),
}


def input_plan(facts):
    """Use the advance plan, or the check itself for a focused run without a task plan."""
    return {c['id']:c for c in (rows(facts,'plan') or rows(facts,'checks')) if c.get('id')}


def input_audit(facts,platforms=None,*,final=True):
    """Compare the intended field and path with observations, including masked failures."""
    specs=input_plan(facts)
    current={c.get('id'):c for c in rows(facts,'checks')} if final else {}
    gaps=[]
    records=[]
    controls={}
    def gap(name,reason,category='actions'):
        gaps.append(name+' — '+reason)
        records.append(dict(group='input',name=name,source='Проверка ввода',state='open',basis=reason,category=category))
    for key,spec in specs.items():
        check=current.get(key,{})
        config=spec.get('input')
        if config is None:
            if check.get('input') or any(isinstance(c,dict) and 'probe' in c for c in check.get('cells',{}).values()):
                gap(key,'нет исходного плана действия')
            continue
        need(isinstance(config,dict) and set(config)<={'target','via','flow','want','kind','methods','skip','expect','basis','omit'},
             key+' — проверьте input.')
        target=audit_text(config.get('target'))
        via=audit_text(config.get('via'))
        flow=config.get('flow')
        want=audit_text(config.get('want'))
        methods=config.get('methods',[])
        need(isinstance(flow,str) and flow in INPUT_FLOWS and isinstance(methods,list)
             and all(isinstance(m,str) and re.fullmatch(KEY,m) for m in [via,*methods]),
             key+' — сверьте flow и способы взаимодействия.')
        required=set(methods)
        if config.get('kind')=='stepper':
            required.update(('typing','arrows'))
        omit=config.get('omit',{})
        need(isinstance(omit,dict) and via not in omit,key+' — нельзя исключить собственный способ.')
        for method,reason in omit.items():
            need(isinstance(method,str) and re.fullmatch(KEY,method) and isinstance(reason,dict)
                 and set(reason)=={'exclude','authority'} and reason['authority'] in ('user','requirement','evidence'),
                 key+' — объясните исключение способа ввода.')
            records.append(dict(group='input',name=key+' '+method,source=reason['authority'],state='excluded',
                                basis=audit_text(reason['exclude'])))
        skip=config.get('skip',{})
        expected=config.get('expect',{})
        stages=INPUT_FLOWS[flow]
        need(isinstance(skip,dict) and set(skip)<=set(stages)&{'blur','close'} and
             isinstance(expected,dict) and set(expected)<=set(stages)-set(skip)-{'read','response','reload','final'},
             key+' — нельзя подменить или исключить конечное чтение.')
        if expected:
            records.append(dict(group='input',name=key,source='Преобразование значения',state='planned',
                                basis=audit_text(config.get('basis'))))
        for phase,reason in skip.items():
            records.append(dict(group='input',name=key+' '+phase,source='Неприменимо',state='excluded',
                                basis=audit_text(reason)))
        for value in expected.values():
            audit_text(value)
        clients=spec.get('platforms') or facts.get('platforms') or platforms or list(check.get('cells',{}))
        for p in clients:
            if p in spec.get('na',{}):
                continue
            name=key+'/'+p
            group=(target,p,spec.get('role'),spec.get('precondition'),flow,want)
            pair=controls.setdefault(group,dict(required=set(),paths=set(),before=set(),omit=set()))
            pair['required'].update(required)
            pair['paths'].add(via)
            pair['omit'].update(omit)
            if not final:
                continue
            cell=check.get('cells',{}).get(p,{})
            if (not isinstance(cell,dict) or cell.get('status') not in ('pass','fail') or
                    not cell.get('method') or not direct(p,cell)):
                gap(name,'нет прямого результата','evidence')
                continue
            steps=check.get('actions',[])
            steps=[steps] if isinstance(steps,str) else steps
            if (not isinstance(steps,list) or not steps or not all(has_text(step) for step in steps)
                    or (flow!='effect' and cell['status']=='pass' and len(steps)<2)):
                gap(name,'не описаны действие и итоговая проверка','evidence')
                continue
            probe=cell.get('probe')
            if not isinstance(probe,dict) or probe.get('target')!=target or probe.get('via')!=via:
                gap(name,'не подтверждены элемент и способ действия')
                continue
            seen=probe.get('stages')
            need(set(probe)=={'target','via','stages'} and isinstance(seen,dict) and
                 set(seen)<={'before',*stages}-set(skip),name+' — проверьте состав наблюдений.')
            for value in seen.values():
                audit_text(value)
            if 'before' in seen:
                pair['before'].add(seen['before'])
            missing=[s for s in ('before',*stages) if s not in skip and s not in seen]
            wrong=[s for s in stages if s in seen and seen[s]!=expected.get(s,'ok' if s=='response' else want)]
            if (wrong or missing) and cell['status']=='pass':
                details=[]
                if missing:
                    details.append('нет наблюдений '+', '.join(missing))
                if wrong:
                    details.append('pass противоречит наблюдению '+', '.join(wrong))
                gap(name,' · '.join(details),'transitions')
            elif flow!='effect' and seen.get('before')==want and cell['status']=='pass':
                gap(name,'исходное значение уже совпадает с ожидаемым')
            else:
                records.append(dict(group='input',name=name,source=target,state='checked',case=key,
                                    client=p,via=via,basis=via+' · '+flow+' · '+', '.join(seen)))
    for (target,p,*_),pair in controls.items():
        missing=pair['required']-pair['paths']-pair['omit']
        if facts.get('mode','full')=='full' and missing:
            gap(target+'/'+p,'нет способа '+', '.join(sorted(missing)))
        if len(pair['paths'])>1 and len(pair['before'])>1:
            gap(target+'/'+p,'разные исходные значения для сравнения')
    return dict(gaps=gaps,records=records)

def analog_audit(facts,checks=None):
    """Track the feature-local impact of observed defects independently of the initial plan."""
    import diagnostics
    reviews=facts.get('analogs',{})
    need(isinstance(reviews,dict),'Для analogs нужен объект по ID багов.')
    if checks is None:
        checks=matrix([dict(c,id=c.get('id',f'C-{i+1:02d}')) for i,c in enumerate(rows(facts,'checks'))])
    gaps=[]
    records=[]
    mode=facts.get('mode','full')
    bugs=rows(facts,'issues')
    def add(issue_id,site,source,state,basis,**details):
        label=issue_id+' · '+site
        records.append(dict(group='analog',name=label,source=source,state=state,basis=basis,**details))
        if state=='open':
            gaps.append('Аналоги '+label+' — '+basis)

    if mode!='supplement':
        for key in sorted(set(reviews)-{b.get('id',f'B-{i+1:02d}') for i,b in enumerate(bugs)}):
            need(isinstance(key,str) and re.fullmatch(KEY,key),'Проверьте ID в analogs.')
            add(key,'привязка',key,'open','нет соответствующего бага')

    specs=input_plan(facts)
    def measured(check,client,target,via,role):
        cell=check.get('cells',{}).get(client,{})
        config=specs.get(check.get('id'),{}).get('input',{})
        return (config.get('target')==target and config.get('via')==via and
                (not role or role==check.get('role')) and has_text(check.get('expected')) and
                isinstance(cell,dict) and cell.get('status') in ('pass','fail') and
                direct(client,cell) and has_text(cell.get('detail')))

    for i,issue in enumerate(bugs):
        bug=issue.get('id',f'B-{i+1:02d}')
        primary=issue.get('criterion')
        original=checks.get(primary,{})
        clients={p for p,c in original.get('cells',{}).items()
                 if isinstance(c,dict) and c.get('status')=='fail' and direct(p,c)}
        retests={r['platform'] for r in rows(facts,'retests') if r.get('bug')==bug and r.get('status') in REOPEN}
        clients.update(retests)
        # Imported cards outside the requested retest are not a reason to expand it.
        if issue.get('confirmed') is False or (mode!='full' and not clients and bug not in reviews):
            continue
        if bug not in reviews:
            add(bug,'поиск',bug,'open','нет сверки общей логики')
            continue
        review=reviews[bug]
        need(isinstance(review,dict),bug+' — проверьте analogs.')
        source=audit_text(review.get('source'))
        if 'open' in review:
            need(set(review)=={'source','open'},'Не удаляйте найденные поля. Укажите open для каждого.')
            add(bug,'поиск',source,'open',audit_text(review['open']))
            continue
        need(set(review)<={'source','scan','component','handler','save','extra','only','via','limit',
                           'controlVia','noControl','targets'},bug+' — проверьте поля analogs.')
        sites={}
        if 'scan' in review:
            scan=review['scan']
            diagnostics.verify_scan(scan)
            component=scan['component']
            sites={k:v for k,v in scan['sites'].items() if k!=scan['seed']}
            need('component' not in review,'Название компонента уже есть в scan.')
        else:
            component=audit_text(review.get('component'))
        mechanism=' · '.join([component,audit_text(review.get('handler')),audit_text(review.get('save'))])
        add(bug,'механизм',source,'checked',mechanism)
        if 'limit' in review:
            add(bug,'границы поиска',source,'open',audit_text(review['limit']))
        extra=review.get('extra',{})
        need(isinstance(extra,dict) and len(extra)<=300,'Проверьте дополнительные места использования.')
        for key,value in extra.items():
            need(isinstance(key,str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,23}',key),
                 'Для дополнительных аналогов используйте короткие ID.')
            sites[key]=audit_text(value)
        targets=review.get('targets',{})
        need(isinstance(targets,dict) and set(targets)<=set(sites),'Сверьте targets со списком привязок.')
        if not sites:
            if specs.get(primary,{}).get('input',{}).get('kind')=='stepper' and 'scan' not in review:
                add(bug,'поиск',source,'open','для числового поля сверьте инвентарь привязок')
                continue
            if 'only' in review and 'limit' not in review:
                add(bug,'границы поиска',source,'excluded',audit_text(review['only']))
            elif 'limit' not in review:
                add(bug,'поиск',source,'open','нужны границы поиска и основание отсутствия аналогов')
            continue
        need('only' not in review,'Для каждого найденного поля нужно отдельное решение.')
        via=audit_text(review.get('via'))
        if 'scan' in review and mode=='full':
            target=scan['sites'][scan['seed']]
            first=specs.get(primary,{}).get('input',{})
            if first.get('target')!=target or first.get('via')!=via:
                add(bug,'исходное поле',source,'open','исходный сценарий расходится с привязкой или способом')
            for p in original.get('cells',{}):
                if not set(scan['paths'].get(scan['seed'],[]))-set(first.get('omit',{}))<={
                        spec['input']['via'] for key,spec in specs.items() if
                        (spec.get('input') or {}).get('target')==target and p in checks.get(key,{}).get('cells',{})}:
                    add(bug,'исходное поле',source,'open','сверьте способы ввода на '+p)
        methods={'case':via}
        if 'controlVia' in review:
            control=audit_text(review['controlVia'])
            need(control.casefold()!=via.casefold() and 'noControl' not in review,
                 'Контроль должен использовать другой способ действия.')
            methods['controlCase']=control
        if not clients:
            # An issue fixed during development still requires checking its siblings.
            saved=history.systems(issue,facts.get('configurations',{}))['systems']
            clients={history.client_for(s) for s in saved}
        used={primary}
        identities={specs.get(primary,{}).get('input',{}).get('target')}
        for key,label in sites.items():
            site=key+' '+audit_text(label)
            item=targets.get(key,{'open':'нет решения по найденному аналогу'})
            need(isinstance(item,dict),'Проверьте решение по аналогу '+key)
            if 'exclude' in item:
                need(set(item)=={'authority','exclude'} and item['authority'] in ('user','requirement','evidence'),
                     'Обоснуйте исключение аналога '+key)
                add(bug,site,source,'excluded',item['authority']+' · '+audit_text(item['exclude']))
                continue
            if 'open' in item:
                need(set(item)=={'open'},'Отделите открытый риск от результата проверки.')
                add(bug,site,source,'open',audit_text(item['open']))
                continue
            need(set(item)<=set(methods)|{'target'},'Проверьте методы проверки '+key)
            target=label if key not in extra and label!='dynamic' else audit_text(item.get('target'))
            need(target not in identities,'Различайте конкретные элементы с общей привязкой.')
            identities.add(target)
            need(item.get('target',target)==target,'Цель расходится с привязкой '+key)
            base=specs.get(item.get('case'),{}).get('input',{})
            paths=set(review.get('scan',{}).get('paths',{}).get(key,[]))-set(base.get('omit',{}))
            if paths-set(methods.values()):
                add(bug,site,source,'open','пропущен способ '+', '.join(sorted(paths-set(methods.values()))))
            elif 'controlVia' not in review:
                if 'noControl' in review:
                    add(bug,site,source,'excluded',audit_text(review['noControl']))
                else:
                    add(bug,site,source,'open','нет независимого контроля или основания его отсутствия')
            for field,method in methods.items():
                case=item.get(field)
                if not case:
                    add(bug,site,source,'open','нет проверки · '+method)
                    continue
                need(isinstance(case,str) and re.fullmatch(KEY,case) and case not in used,
                     'Для каждого аналога и способа нужен отдельный ID проверки.')
                used.add(case)
                check=checks.get(case,{})
                for client in sorted(clients):
                    if mode=='supplement' and client not in check.get('cells',{}):
                        continue  # The merged report verifies historical cells separately.
                    title=site+' · '+method+' · '+client
                    config=specs.get(case,{}).get('input',{})
                    if (not measured(check,client,target,method,original.get('role')) or
                            any(base.get(k)!=config.get(k) for k in ('want','flow'))):
                        add(bug,title,source,'open','нет результата тем же способом до конечного состояния',case=case)
                    else:
                        add(bug,title,source,'checked',check['cells'][client]['status'],case=case,
                            bug=bug,primary=primary,client=client)
    return dict(gaps=gaps,records=records)


def final_review(facts,platforms,checks,plan_gaps,analog,inputs):
    """Return only outstanding questions. No second matrix or additional user questionnaire."""
    raw={c.get('id'):c for c in rows(facts,'checks')}
    pending={'scope':[],'basis':list(plan_gaps),'actions':list(analog['gaps']),'evidence':[],'transitions':[]}
    missing=[]
    for spec in rows(facts,'plan'):
        case=spec['id']
        for p in spec.get('platforms',facts.get('platforms') or platforms or []):
            key=case+'/'+p
            cell=checks.get(case,{}).get('cells',{}).get(p,{})
            status=cell.get('status')
            if p in spec.get('na',{}) and status=='na':
                continue
            if status not in ('pass','fail'):
                pending['scope'].append(key)
            elif not direct(p,cell) or not has_text(cell.get('detail')):
                pending['evidence'].append(key)
            if not has_text(spec.get('expected')):
                pending['basis'].append(key)
            if status!='pass':
                continue
            observed=raw.get(case,{}).get('cells',{}).get(p,{})
            for effect in rows(spec,'effects'):
                if effect.get('phase')!='transition' or p not in effect.get('platforms',[p]):
                    continue
                name=effect.get('id')
                need(isinstance(name,str) and re.fullmatch(KEY,name),'Сверьте ID перехода.')
                first=observed.get(name) if isinstance(observed,dict) else None
                if not has_text(first) or first.strip()==cell.get('detail','').strip():
                    pending['transitions'].append(key+'/'+name)
                    missing.append(key+' — нет отдельного наблюдения '+name)
    for rec in inputs['records']:
        if rec['state']=='open':
            pending[rec.get('category','actions')].append(rec['name'])
    # Full reasons are already in gaps. Keep the final checklist compact.
    return {k:len(set(v)) for k,v in pending.items() if v},missing


def coverage(facts,platforms=None):
    """Compare an independently chosen scope with this run. No Markdown or I/O."""
    checks=matrix(rows(facts,'checks'))
    result,issues,entries=evaluate(facts,platforms,checks)
    cards=[dict(bug,**info,id=key) for bug,(key,info) in zip(rows(facts,'issues'),issues.items())]
    links=failure_links(dict(checks=list(checks.values()),issues=cards,retests=entries),strict=False)
    missing=[case+'/'+p for (case,p),ids in links.items() if not ids]
    if missing:
        result['unlinkedFailures']=missing
    return result


def evaluate(facts,platforms,checks,*,retained=(),sources=()):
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
    selected=list((sorted(explicit) if isinstance(explicit,dict) else explicit) or platforms or [])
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
            mismatch=True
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
                if not direct(p,cell):
                    gaps.append(f'{key}/{p} '+('укажите способ серверной проверки' if p=='backend'
                                                else 'нет проверки в целевом клиенте'))
                    continue
                if p=='backend':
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
    for p in sorted(set(selected)|set(platforms or ())):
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
    # Supplements reuse the previous scope. Never erase a declared audit gap on merge.
    reuse=sources and 'audit' not in facts and not any(
        any(marker in (s.get('decision') or s.get('recap',{}).get('decision',''))
            for marker in ('Аудит не завершён.','Открытые риски — ')) for s in sources)
    audit={'gaps':[]} if reuse else plan_audit(facts,platforms,final=True)
    analog=analog_audit(facts,checks)
    inputs=input_audit(facts,platforms)
    review,missing=final_review(facts,platforms,checks,audit['gaps'],analog,inputs)
    audit['gaps'].extend(missing)
    audit['gaps'].extend(analog['gaps'])
    audit['gaps'].extend(inputs['gaps'])
    gaps.extend(audit['gaps'])
    verdict='fix' if counts['failed'] else 'other' if gaps else 'ok'
    return dict(verdict=verdict,**counts,gaps=gaps,auditGaps=audit['gaps'],selfReview=review,
                displayGaps=audit.get('displayGaps',[]),displayConflicts=audit.get('displayConflicts',[]),
                analogGaps=analog['gaps'],inputGaps=inputs['gaps']),issues,entries


def verify_fix(item):
    status=history.clean(item.get('status'))
    need(status in qa.STATUSES,'Сверьте статус ретеста.')
    if 'unstable' in item:
        need(type(item['unstable']) is bool,'Проверьте признак нестабильности.')
    if item.get('unstable') or 'attempts' in item or 'occurrences' in item:
        n,hits=item.get('attempts'),item.get('occurrences')
        need(type(n) is int and type(hits) is int and 0<=hits<=n and n>0,
             'Укажите число валидных попыток attempts и проявлений occurrences.')
        need(status not in REOPEN or hits>0,'При воспроизведении число проявлений должно быть положительным.')
        if status=='Исправлен':
            need(not hits and (not item.get('unstable') or n>1),
                 'Нельзя подтвердить исправление при повторении или недостатке попыток.')
    if status=='Исправлен':
        need(item.get('conditionMet') is True and item.get('expectedMet') is True
             and has_text(item.get('build')) and has_text(item.get('note')),
             'Для исправления подтвердите исходное условие и ожидаемый результат на указанной сборке.')
    return status


def adjacent_targets(adjacent,selected,issues,latest):
    """A nearby check may only reuse a measured original bug configuration."""
    pairs={}
    for key,check in adjacent.items():
        link=check['adjacentTo']
        need(isinstance(link,dict) and link.keys()<={'bug','systemIndex','reason'} and
             link.get('bug') in selected and has_text(link.get('reason')) and len(link['reason'])<=300 and
             has_text(check.get('expected')) and check['cells'],
             key+' — укажите исходный баг, риск изменения, ожидание и клиент смежной проверки.')
        bug=link['bug']
        index=link.get('systemIndex')
        need('systemIndex' not in link or type(index) is int and index>=0,'Проверьте индекс системы '+key+'.')
        for p,cell in check['cells'].items():
            matches=[i for i,row in latest[bug].items() if type(i) is int and row['platform']==p
                     and (index is None or i==index)]
            need(len(matches)==1,f'{key}/{p} — нужна одна исходная конфигурация выбранного бага.')
            i=matches[0]
            need(has_text(cell.get('detail')) and cell['status']!='na',
                 f'{key}/{p} — укажите наблюдение или ограничение.')
            target=latest[bug][i]
            source=issues[bug]['systems'][i]
            if cell['status'] in ('pass','fail'):
                need(direct(p,cell) and target['status']!='Заблокирован',
                     f'{key}/{p} — не подтверждён прогон на исходной конфигурации.')
                history.confirmed_system(source,target['system'],p,required=True)
            pairs[key,p]=target['system'] or source
    return pairs


def check_adjacent_issue(key,bug,systems,checks,nearby):
    """Match every linked failure and every reported device, including shared platform names."""
    primary=bug['criterion']
    links=related_checks(bug)
    need(all(case in checks and 'adjacentTo' in checks[case] for case in links),
         key+' — смежный дефект не меняет исходный критерий.')
    required={(case,p) for case,clients in links.items() for p in clients}
    matched=set()
    for system in systems:
        p=history.client_for(system)
        found=False
        for case in (primary,*links):
            pair=case,p
            if (case!=primary and pair not in required) or pair not in nearby or checks[case]['cells'][p]['status']!='fail':
                continue
            try:
                history.confirmed_system(nearby[pair],system,p,required=True)
            except qa.Problem:
                continue
            matched.add(pair)
            found=True
        need(found,key+' — нет смежного провала на этой системе.')
    need(any(case==primary for case,_ in matched) and required<=matched,
         key+' — сверьте исходные системы и связи смежных провалов.')


def check_targets(facts,checks,issues,latest,scope):
    """Check the final outcome of each selected pair before summarizing shared cells."""
    mode=facts.get('mode')
    adjacent={k:c for k,c in checks.items() if 'adjacentTo' in c}
    need(not adjacent or (mode in ('bug','quick') and facts.get('selectedBugs') and facts.get('retests')),
         'Для смежных проверок укажите selectedBugs и результаты исходного ретеста.')
    if mode not in ('bug','quick'):
        return
    bugs=rows(facts,'issues')
    if not bugs:
        need(not facts.get('selectedBugs'),'Не хватает выбранных багов.')
        return
    if mode=='quick' and not facts.get('retests') and 'selectedBugs' not in facts:
        return  # Quick first check, with newly discovered issues.
    selected=facts.get('selectedBugs',list(issues))
    need(isinstance(selected,list) and selected and all(isinstance(k,str) for k in selected)
         and len(set(selected))==len(selected) and set(selected)<=set(issues)
         and (mode!='bug' or len(selected)==1),'Сверьте выбранные ID и режим ретеста.')
    nearby=adjacent_targets(adjacent,selected,issues,latest)
    pairs={}
    comparisons=set()
    for bug,(key,info) in zip(bugs,issues.items()):
        criterion=bug.get('criterion')
        if key not in selected:
            need(criterion in adjacent and not latest[key] and not bug.get('extraPlatforms')
                 and not bug.get('foundDuringDevelopment'),
                 key+' — новый баг требует отдельного смежного сценария без записи в retests.')
            check_adjacent_issue(key,bug,info['systems'],checks,nearby)
            continue
        need(criterion not in adjacent,'Исходный критерий нельзя заменить смежной проверкой.')
        need(criterion in checks,'Укажите проверку исходного бага '+key)
        source=bug.get('sourceCheck')
        if source:
            need(source.get('id')==criterion,'Связанный критерий другого бага.')
            if any(c['status'] in ('pass','fail') for c in checks[criterion]['cells'].values()):
                for field in ('role','precondition','expected'):
                    if source.get(field):
                        need(source[field]==checks[criterion].get(field),
                             f'{criterion} — сверьте исходное условие {field}.')
        targets=history.retest_targets(bug,info,scope)
        need(targets,'Уточните платформу для '+key+' или укажите дополнительную проверку.')
        expected={t.get('systemIndex',t['platform']):t['platform'] for t in targets}
        actual=latest[key]
        need(expected=={i:r['platform'] for i,r in actual.items()},
             'Сверьте исходные конфигурации, ограничения и результаты '+key+'.')
        for row in actual.values():
            if 'systemIndex' not in row and row['status']=='Не проверен':
                comparisons.add((criterion,row['platform']))
            pairs.setdefault((criterion,row['platform']),[]).append(row['status'])
    need(set(pairs)|set(nearby)=={(k,p) for k,c in checks.items() for p in c['cells']},
         'Матрица выходит за выбранные пары бага и клиента или не содержит их.')
    for (key,p),statuses in pairs.items():
        cell=checks[key]['cells'][p]
        states=set(statuses)
        if states & REOPEN:
            allowed={'fail'}
        elif states=={'Исправлен'}:
            allowed={'pass'}
        elif 'Исправлен' in states:
            allowed={'partial'}
        elif states=={'Заблокирован'}:
            allowed={'blocked'}
        else:
            allowed={'unknown','skip','partial'}
            if (key,p) in comparisons and states=={'Не проверен'}:
                allowed.add('pass')
        need(cell['status'] in allowed and has_text(cell.get('detail')) and
             (cell['status'] not in ('pass','fail') or direct(p,cell)),
             f'{key}/{p} — результат расходится с наблюдениями ретеста или нет прямой проверки.')


def assess_issues(facts,checks,scope,verified,retained=()):
    """Bind observations to immutable, per-issue configurations in input order."""
    issues={}
    latest={}
    entries=[]
    bugs=rows(facts,'issues')
    focused=facts.get('mode')=='bug' or facts.get('mode')=='quick' and (
        facts.get('retests') or 'selectedBugs' in facts)
    for i,bug in enumerate(bugs):
        key=bug.get('id',f'B-{i+1:02d}')
        need(isinstance(key,str) and re.fullmatch(KEY,key) and key not in issues,'Сверьте ID багов.')
        need(not (bug.get('technical') or bug.get('incidental')),
             key+' — вынесите техническое или попутное замечание в context, за пределы issues.')
        need(bug.get('criterion') is None or isinstance(bug['criterion'],str),'Сверьте criterion '+key)
        need('fixedDuringDevelopment' not in bug,'Статус исправления вычисляется по результатам ретеста.')
        info=history.systems(bug,facts.get('configurations',{}),None if focused else scope)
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
    unstable={key for key,bug in zip(issues,bugs) if bug.get('unstable') is True}
    failed_series=set()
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
            if row.get('unstable'):
                unstable.add(key)
            need(entry['status']!='Исправлен' or key not in unstable or row.get('unstable') is True,
                 'Для нестабильного бага нужны счётчики текущей серии.')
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
        if id(row) not in retained:
            original=info['systems'][i] if i is not None else None
            fixed=entry['status']=='Исправлен'
            actual=history.confirmed_system(original,row.get('system'),p,
                required=fixed and (focused or row.get('system') is not None))
            series=(key,i,p,entry.get('build'))
            if entry['status'] in REOPEN:
                failed_series.add(series)
            if fixed and row.get('unstable'):
                need(series not in failed_series,'Баг повторялся на этой конфигурации и сборке.')
        else:
            actual=history.system(row['system']) if 'system' in row else None
        evidence={k:row[k] for k in ('attempts','occurrences','unstable') if k in row}
        if id(row) in retained and evidence:
            verify_fix(dict(evidence,status='Не проверен'))
        if 'attempts' in evidence:
            rate=f"Проявления — {row['occurrences']} из {row['attempts']}."
            entry['note']=' '.join(filter(None,[entry.get('note'),rate]))
        if actual:
            evidence['system']=actual
        if evidence:
            info.setdefault('retestEvidence',[]).append(dict(
                index=sum(r['bug']==key for r in entries),**evidence))
        latest[key][i if i is not None else p]=dict(entry,system=actual)
        entries.append(entry)

    check_targets(facts,checks,issues,latest,scope)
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


def project_plan(facts,checks,platforms,review):
    """Carry every obligation through the bot's public checks schema, even without a run."""
    by_id={c['id']:c for c in checks}
    ordered=[]
    for spec in rows(facts,'plan'):
        key=spec['id']
        clients=spec.get('platforms',facts.get('platforms') or platforms or [])
        c=by_id.pop(key,dict(id=key,name=history.clean(spec.get('name') or key),cells={}))
        ordered.append(c)
        invalid=[]
        for k in ('role','precondition','expected','risk'):
            if key+' '+k in review['gaps']:
                invalid.append(k+' — '+(c.get(k) or 'нет подтверждения'))
            if k!='risk' and spec.get(k):
                c[k]=history.clean(spec[k])
        if not has_text(spec.get('expected')):
            c.pop('expected',None)
            invalid.append('ожидание не определено')
        for p in clients:
            cell=c['cells'].setdefault(p,dict(status='unknown',detail='Нет наблюдения по плану.'))
            why=invalid.copy()
            if cell['status']=='na' and not spec.get('na',{}).get(p):
                why.append('исключение не обосновано в плане')
            elif cell['status']=='na' and cell.get('detail'):
                basis=history.clean(spec['na'][p])
                if basis not in cell['detail']:
                    cell['detail']=basis+' · '+cell['detail']
            if cell['status'] in ('pass','fail') and not direct(p,cell):
                why.append('только диагностика')
            if not cell.get('detail'):
                why.append('нет наблюдения')
            if why:
                c['cells'][p]=dict(status='unknown',detail=' · '.join(why+[cell.get('detail','')]).strip(' ·'))
        for p in set(c['cells'])-set(clients):
            c['cells'][p]=dict(status='unknown',detail='Вне плана. '+c['cells'][p].get('detail',''))
    for c in by_id.values():
        for p,cell in c['cells'].items():
            c['cells'][p]=dict(status='unknown',detail='Вне плана. '+cell.get('detail',''))
        ordered.append(c)
    need(len(ordered)<=300,'Слишком много проверок с учётом плана.')
    checks[:]=ordered


def decision(facts,review,checks):
    """Only a complete acceptance run may produce a task-level decision."""
    mode=facts.get('mode','full' if 'plan' in facts or 'verdict' in facts else 'quick')
    labels={'quick':'Быстрая проверка','bug':'Проверка бага','regression':'Регресс'}
    # Keep binding names, paths through the implementation and technical notes out of the public report.
    analog=set(review['analogGaps']+review['inputGaps']+review.get('displayGaps',[]))
    def public(gaps):
        visible=[gap for gap in gaps if gap not in analog]
        if analog:
            visible.append('Остались непроверенные риски в связанных сценариях')
        return visible
    claimed=facts.get('verdict')
    if mode=='full':
        verdict=review['verdict']
        failed=[f'{c["id"]}/{p}' for c in checks for p,v in sorted(c['cells'].items()) if v['status']=='fail']
        reasons=failed+public(review['gaps'])
        need(claimed is None or claimed==verdict,
             f'Вердикт расходится с проверкой ({verdict}). Сверьте coverage. '+', '.join(reasons[:6]))
        title={'ok':'Задача принята.','fix':'Нужна доработка.','other':'Приёмка остаётся открытой.'}[verdict]
        if verdict=='ok':
            return title+f' Пройдено {review["passed"]} из {review["required"]} обязательных проверок.'
        count=sum(len(c['cells']) for c in checks)
        summary=title+' '+' · '.join(reasons[:6])
        if review['auditGaps']:
            summary+=' Аудит не завершён.'
        if facts.get('plan') and not facts.get('_legacyPlan') and not any(
                gap.endswith(' вне плана') for gap in review['gaps']):
            summary+=f' Матрица плана — {count}, исключений — {review["na"]}.'
        return summary
    need(claimed is None,'Для частичного прогона не указывайте вердикт всей задачи.')
    cells=[cell for c in checks for cell in c['cells'].values()]
    passed=sum(c['status']=='pass' and has_text(c.get('detail')) for c in cells)
    failed=sum(c['status']=='fail' and has_text(c.get('detail')) for c in cells)
    pending=[c['id']+'/'+p for c in checks for p,v in c['cells'].items()
             if v['status'] in ('unknown','partial','blocked','skip','note')]
    gaps=' Без завершённой проверки — '+', '.join(pending)+'.' if pending else ''
    if mode in ('bug','quick') and any(r.get('status')=='Не проверен' for r in facts.get('retests',[])):
        gaps+=' Есть неподтверждённые исходные условия.'
    if review['auditGaps']:
        gaps+=' Открытые риски — '+' · '.join(public(review['auditGaps'])[:3])+'.'
    return (labels[mode]+f'. Пройдено {passed}, с ошибкой {failed}, остальные {len(cells)-passed-failed}.'+gaps+' '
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


def private_values(report):
    private={report.get(k) for k in ('branch','frontend','backend')}
    for issue in report['issues']:
        for system in issue.get('systems',[]):
            private.add(system.get('branch'))
    return {v.casefold() for v in private if isinstance(v,str) and len(v)>=4 and not v.isdecimal()}


def release_cases(report,facts,sources):
    """Build additional JSON for /test_cases without rendering or persisting Markdown."""
    private=private_values(report)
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


def needs_handoff(facts):
    """A quick first check and a quick set of bug retests use the same mode."""
    mode=facts.get('mode','full' if facts.get('plan') else None)
    if facts.get('handoff') is False or not facts.get('checks'):
        return False
    return mode in ('full','supplement') or (
        mode=='quick' and 'selectedBugs' not in facts and not facts.get('retests'))


def task_assignment(facts,report,*,title=None):
    """A tester-facing checklist from the validated, possibly merged matrix only."""
    failure_links(report)
    options=facts.get('handoff',{})
    need(isinstance(options,dict),'Проверьте поля памятки.')
    private=private_values(report)
    private.update(v.casefold() for issue in report['issues'] for s in issue['systems']
                   for v in (s.get('environment'),s.get('backendEnvironment'),s.get('build'),s.get('appVersion'))
                   if v and len(v)>=4 and not v.isdecimal())
    missing=set()

    def clean(value):
        raw=case_text(value,8000)
        if not raw or any(key in raw.casefold() for key in private):
            return ''
        if re.search(r'(?i)\b(?:api[_-]?key|secret|planfixauth)\s*[:=]|'
                     r'(?:^|\s)(?:[\\/]{2}|/(?:tmp|var|opt)/)',raw):
            return ''
        # Prevent links, HTML and list syntax supplied as user content.
        return re.sub(r'([\\*\x60_\[\]<>|~])',r'\\\1',raw)

    def required(value,key):
        text=clean(value)
        if not text:
            missing.add(key)
        return text or 'Нужно уточнить.'

    def lines_for_steps(raw,key):
        steps=[clean(s) for s in case_steps(raw)]
        if not steps or not all(steps):
            missing.add(key)
            return []
        return steps

    task=report.get('task')
    # Only a confirmed link to the main task can supply the tracker origin.
    link=options.get('planfixUrl')
    origin=''
    if link:
        if task and isinstance(link,str) and re.fullmatch(
                r'https://yourgoods\.planfix\.ru/task/'+task+r'/?(?:[?#][^\s]*)?',link):
            origin=link.split('/task/')[0]+'/task/'
        else:
            missing.add('planfixUrl')

    def number(value):
        if not value:
            return ''
        return f'[№{value}]({origin}{value})' if origin else '№'+value

    name=clean(report.get('title') or facts.get('title') or title)
    if not name:
        missing.add('title')
    header=' · '.join(filter(None,(number(task),name))) or 'Проверка задачи'
    lines=['# '+header,'']
    if facts.get('mode')=='supplement':
        lines+=['Памятка объединяет прежние проверки и дополнение. Ранее проверенные пункты могли не повторяться.','']
    for field,label in [('change','Что изменилось'),('risk','Основной риск')]:
        if options.get(field):
            lines+=['**'+label+'** — '+required(options[field],field),'']

    block=report.get('testCases',{})
    saved={row['id']:row for row in block.get('cases',[])}
    checks={row['id']:row for row in report['checks']}
    order=options.get('ids',facts.get('caseIds',list(saved)))
    if not isinstance(order,list) or not all(isinstance(k,str) and k in checks for k in order):
        missing.add('ids')
        order=list(saved)
    # Include the new scenario even if five older cases were already curated.
    supplement=facts.get('mode')=='supplement'
    added={row['id'] for row in facts['checks']} if supplement else set()
    cases=[]
    gaps=[]
    seen=set()
    incomplete={'blocked','unknown','skip','partial','note'}
    for key in dict.fromkeys([*order,*saved,*checks]):
        row=checks[key]
        label=clean(row.get('name')) or clean(key) or 'Сценарий'
        cells=row['cells']
        for p,cell in cells.items():
            if cell['status'] not in incomplete:
                continue
            detail=options.get('gaps',{}).get(key,{}).get(p)
            reason=clean(detail or cell.get('detail'))
            if not reason:
                missing.add(key)
            gaps.append(f'- [ ] **{label} · {qa.PLATFORMS[p]}** — '+(reason or 'Уточните условия проверки.')+
                        ' Ожидается — '+required(row.get('expected'),key))
        clients=[qa.PLATFORMS[p] for p,v in cells.items() if v['status'] in ('pass','fail','partial')]
        if not clients or (len(cases)>=5 and key not in added):
            continue
        original=saved.get(key,{})
        steps=lines_for_steps(row.get('actions') or original.get('steps'),key)
        expected=required(row.get('expected') or original.get('expected'),key)
        conditions=[required(row[k],key) for k in ('role','precondition') if row.get(k)]
        if not steps:
            gaps.append(f'- [ ] **{label} · {", ".join(clients)}** — уточните шаги. Ожидается — '+expected)
            continue
        signature=tuple(s.casefold() for s in [*clients,*conditions,*steps,expected])
        if signature in seen:
            continue
        seen.add(signature)
        cases.append((key,label,clients,conditions,steps,expected))

    if cases:
        first='пунктов 1 и 2' if len(cases)>1 else 'пункта 1'
        lines+=['**Если времени мало**, начните с '+first+'. Остальные пункты остаются открытыми.','']
    lines+=['Отмечайте выполненные проверки. Отклонение или причину блокировки запишите рядом с пунктом.','']
    prep=options.get('preparation') or facts.get('casePreparation') or block.get('preparation')
    if prep:
        lines+=['## Подготовка','',required(prep,'preparation'),'']
    if cases:
        lines+=['## Основные проверки по важности','']
    for n,(key,label,clients,conditions,steps,expected) in enumerate(cases,1):
        if n==6:
            lines+=['## Дополнительные сценарии','']
        lines+=[f'- [ ] **{n}. {label} · {", ".join(clients)}**  ']
        if conditions:
            lines+=['  Условия — '+' · '.join(conditions)+'  ']
        lines+=['  '+' → '.join(steps)+'  ','  **Ожидается** — '+expected]
        exception=options.get('exceptions',{}).get(key)
        if exception:
            lines[-1]+='  '
            lines+=['  Допустимо — '+required(exception,key)]
        lines+=['']
    if gaps:
        lines+=['## Что осталось проверить','',*gaps,'']
    if not cases and not gaps:
        lines+=['Нет подтверждённых сценариев для самостоятельной проверки.','']

    originals={b['issueId']:b for b in block.get('bugs',[])}
    lines+=['## Найденные баги','']
    if not report['issues']:
        lines+=['Часть условий осталась без результата. Сверьте открытые проверки выше.' if gaps else
                'В проверенных условиях подтверждённых багов нет.','']
    for issue in report['issues']:
        key=issue['id']
        source=originals.get(key)
        if source is None:
            # Never substitute later observations for a missing source on a supplement.
            missing.add(key)
            source={} if supplement else issue
            if re.fullmatch(r'(?i)(исправлен[ао]?|не повторяется|не воспроизводится|пройдено|pass|fixed)[.!]?',
                            source.get('actual','')):
                source=dict(source,actual='')
        badge=clean(key) or 'Баг'
        if issue.get('planfixId') and issue['planfixId']!=task:
            badge+=' · '+number(issue['planfixId'])
        lines+=['### '+badge+' · '+required(issue['title'],key),'']
        criterion=issue.get('criterion')
        if criterion in checks:
            lines+=['Связанная проверка — '+required(checks[criterion]['name'],key)+'.','']
        for other,clients in issue.get('relatedChecks',{}).items():
            lines+=['Также проявляется — '+required(checks[other]['name'],key)+' ('+
                    ', '.join(qa.PLATFORMS[p] for p in clients)+').','']
        systems=[device_label(s,clean) for s in issue['systems']]
        lines+=['**Где наблюдался** — '+' / '.join(dict.fromkeys(systems)),'']
        steps=lines_for_steps(source.get('steps'),key)
        if not steps:
            lines+=['Шаги нужно уточнить.']
        groups={}
        for step in steps:
            label,sep,rest=step.partition(' — ')
            if sep and label in _CASE_LABELS.values():
                groups.setdefault(label,[]).append(rest)
            else:
                groups.setdefault('',[]).append(step)
        for label,group in groups.items():
            if label:
                lines+=['',f'**Вариант для клиента · {label}**','']
            lines+=[f'{n}. {step}' for n,step in enumerate(group,1)]
        lines+=['','**Ожидалось** — '+required(source.get('expected'),key)+'  ',
                '**Наблюдалось** — '+required(source.get('actual'),key),'']
        if issue.get('reproduced'):
            lines+=['Условия воспроизведения — '+required(issue['reproduced'],key),'']
        evidence={r['index']:r for r in issue.get('retestEvidence',[])}
        previous={}
        for n,r in enumerate(row for row in report['retests'] if row['bug']==key):
            idx=r.get('systemIndex')
            device=systems[idx] if idx is not None else qa.PLATFORMS[r['platform']]
            status=r['status']
            sample=evidence.get(n,{})
            if 'attempts' in sample:
                status+=f" (проявлений {sample['occurrences']} из {sample['attempts']})"
            previous[idx,r['platform']]=device+' — '+status
        if previous:
            lines+=['**Последняя повторная проверка** — '+' / '.join(previous.values()),'']
        if issue.get('fixedDuringDevelopment'):
            lines+=['Исправление подтверждено в ходе разработки.','']
        lines+=['- [ ] Проверено. Результат и число проявлений из всех попыток — __________','']
    if options.get('cleanup'):
        lines+=['## После проверки','',required(options['cleanup'],'cleanup'),'']
    result=dict(cases=len(cases),bugs=len(report['issues']),gaps=len(gaps))
    if missing:
        result['missing']=sorted(missing)
    return '\n'.join(lines),result


def device_label(system,clean):
    """Keep observed device characteristics, excluding software builds and hosts."""
    kind={'phone':'телефон','tablet':'планшет','server':'сервер'}
    labels={'android':'Приложение Android','ios':'Приложение iOS'}
    p=system['platform']
    parts=[labels.get(p,qa.PLATFORMS.get(p,'Клиент не уточнён')),kind.get(system['deviceType']),
           clean(system.get('model'))]
    for name in ('os','browser'):
        value=clean(system.get(name))
        version=clean(system.get(name+'Version'))
        if value or name=='os' and p in labels:
            parts.append(' '.join(filter(None,(value or qa.PLATFORMS[p],version))))
    if system.get('viewport'):
        size=system['viewport']
        parts.append(f"{size['width']}×{size['height']} CSS px")
    return ', '.join(filter(None,parts))


def publication(payload,platforms=None,*,retained=(),sources=(),review_out=None):
    """Same checks for preflight and final send. Older history is never a new observation."""
    data=report(payload,platforms,retained=retained,sources=sources,review_out=review_out)
    facts=payload.get('facts',payload)
    if facts.get('mode')=='regression':
        need(facts.get('plan'),'Для регресса передайте исходный план.')
        planned={item['id']:item for item in facts['plan']}
        for check in facts['checks']:
            spec=planned.get(check['id'])
            need(spec and (not spec.get('name') or check['name']==spec['name']) and
                 set(check['cells'])<=set(spec.get('platforms',facts.get('platforms') or platforms or [])),
                 'Регресс выходит за состав или названия исходного плана.')
    checks=matrix(rows(facts,'checks')) if facts.get('retests') else {}
    projected={r['id']:r['cells'] for r in data['checks']}
    if checks and facts.get('mode') in ('bug','quick'):
        need(set(checks)==set(projected) and all(len(c['cells'])==len(projected[key])
             for key,c in checks.items()),'Сверьте план с выбранными парами ретеста.')
    cards={b['id']:b for b in data['issues']}
    latest={}
    for raw,obs in zip(rows(facts,'retests'),data['retests']):
        if id(raw) in retained:
            continue
        key,p=raw['bug'],raw['platform']
        card=cards[key]
        index=obs.get('systemIndex')
        if obs['status']=='Исправлен':
            need(raw.get('system'),'Для исправления укажите измеренную систему в retests[].system.')
            history.confirmed_system(card['systems'][index],raw.get('system'),p,required=True)
        latest[key,p,index]=obs['status']
        if obs['status']=='Исправлен' or obs['status'] in REOPEN:
            cells=projected.get(card.get('criterion'),{})
            wire='android' if p=='a17' and p not in cells else p
            need(cells.get(wire,{}).get('status') in ('pass','fail','partial'),
                 'В итоговой матрице нет прямого наблюдения для '+key+'.')
    grouped={}
    for (key,p,_),status in latest.items():
        criterion=cards[key].get('criterion')
        need(criterion in checks,'Нет проверки для наблюдения '+key)
        grouped.setdefault((criterion,p),set()).add(status)
    for (key,p),statuses in grouped.items():
        cell=checks[key]['cells'].get(p,{})
        state=cell.get('status')
        need(has_text(cell.get('detail')) and
             (not statuses & REOPEN or state=='fail') and
             ('Заблокирован' not in statuses or state!='pass') and
             ('Исправлен' not in statuses or state in ('pass','partial') or
              state=='fail' and bool(statuses & REOPEN)) and
             (state not in ('pass','fail') or direct(p,cell)),
             f'Противоречие наблюдений и матрицы {key}/{p}.')
    return data


def report(payload,platforms=None,*,retained=(),sources=(),review_out=None):
    """Convert explicitly supplied facts to the bot schema, without writing a document."""
    facts=payload.get('facts',payload)
    need(isinstance(facts,dict),'Нужны факты проверки.')
    need('materials' not in payload and 'materials' not in facts,
         'Исходные материалы передавайте только в локальную сверку plan-audit.')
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
        checks.append(dict(check,id=c['id'],cells=c['cells'].copy()))
    scoped=facts if 'mode' in facts or 'plan' in facts or 'verdict' in facts else dict(facts,mode='quick')
    review,issues,result['retests']=evaluate(scoped,platforms,checked,retained=retained,sources=sources)
    need(not review['displayConflicts'],'Статус pass противоречит отображению. Сверьте ожидание и факт для '+
         ', '.join(review['displayConflicts'][:5])+'. Подтверждённое нарушение требует fail и карточки.')
    if review_out is not None:
        review_out.update(review)
    passed={c['id']+'/'+p for c in checks for p,cell in c['cells'].items() if cell['status']=='pass'}
    invalid=[gap for gap in review['inputGaps']+review['displayGaps'] if gap.partition(' — ')[0] in passed]
    need(not invalid,'Нельзя публиковать неподтверждённый pass. Сверьте coverage. '+' · '.join(invalid[:3]))
    for raw_row,entry in zip(facts.get('retests',[]),result['retests']):
        if id(raw_row) not in retained and entry['status']=='Исправлен':
            need('systemIndex' in entry,'Другой клиент не подтверждает исправление '+entry['bug']+'.')
    if facts.get('plan'):
        project_plan(facts,checks,platforms,review)
        for check in checks:
            for p,raw_cell in checked.get(check['id'],{}).get('cells',{}).items():
                if raw_cell['status']=='fail' and direct(p,raw_cell):
                    need(check['cells'][p]['status']=='fail',
                         f"{check['id']}/{p} — провал потерян при сверке с планом. Проверьте условия и наблюдение.")
    else:
        for check in checks:
            for p,cell in check['cells'].items():
                if cell['status'] in ('pass','fail'):
                    need(direct(p,cell) and has_text(cell.get('detail')),
                         'Для результата нужна прямая проверка с наблюдением '+check['id']+'/'+p)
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
    # A gap in today's plan cannot justify a new issue or erase an earlier report.
    undefined={row['id'] for row in rows(facts,'plan') if not has_text(row.get('expected'))}
    previous={(item['id'],item.get('criterion')) for doc in sources for item in doc['items']
              if item.get('kind')=='bug'}
    imported={row['bug'] for row in facts.get('retests',[]) if id(row) in retained}
    for group,prefix in [('issues','B'),('questions','Q')]:
        output=result[group]=[]
        for i,src in enumerate(rows(facts,group)):
            need(not src.get('media'),'Укажите вложения QA Bot в attachments.')
            key=identity(src,prefix,i)
            if group=='issues':
                need(src.get('confirmed') is not False,'Неподтверждённое наблюдение нельзя публиковать как баг.')
                item=fields(src,('title','summary','criterion','priority','severity',*DETAILS))
                focused=(facts.get('mode')=='bug' or facts.get('mode')=='quick' and facts.get('retests')) and (
                    'selectedBugs' not in facts or key in facts['selectedBugs'])
                criterion=item.get('criterion')
                need(focused or criterion not in undefined or (key,criterion) in previous or key in imported,
                     f'{key} — для {criterion} не определено ожидание. Отделите подтверждённое '
                     'нарушение от открытого вопроса и сверьте план.')
                if not focused and related_checks(src):
                    item['relatedChecks']={k:list(v) for k,v in src['relatedChecks'].items()}
                if src.get('unstable') is True or any(x.get('unstable') for x in issues[key].get('retestEvidence',[])):
                    item['unstable']=True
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
                need(d in DEVICES|{'mobile','backend'},'Сверьте устройство варианта.')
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
    failure_links(result)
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
        for case,clients in item.get('relatedChecks',{}).items():
            add('Также проявляется',case+' · '+', '.join(qa.PLATFORMS[p] for p in clients))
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
