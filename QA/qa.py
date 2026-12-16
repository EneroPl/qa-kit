"""QA Kit. Product observations never go to a local registry."""
import sys
sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parent
PLATFORMS = {'pc':'ПК','mobile':'Мобильный веб','a14':'Android 14','a16':'Android 16'}
STATUSES = ['Исправлен','Повторяется','Частично исправлен','Повторно открыт','Не проверен','Заблокирован']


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
    keys = list(PLATFORMS) if value=='all' else value.split(',')
    need(len(keys)==len(set(keys)) and set(keys)<=PLATFORMS.keys(),'Проверьте список платформ')
    return keys


def main(args=None):
    args = sys.argv[1:] if args is None else args
    if args[:1]==['hub']:
        import hub
        return hub.main(args[1:])
    parser = argparse.ArgumentParser(description='QA Kit. Команды документов — qa.py hub --help')
    parser.add_argument('--kit-version',action='version',version=(ROOT/'qa-acceptance'/'VERSION').read_text('utf8').strip())
    commands = parser.add_subparsers(dest='command',required=True)
    doctor = commands.add_parser('doctor',help='Диагностика без запуска клиента и записи результатов')
    doctor.add_argument('--platforms',default='auto')
    doctor.add_argument('--no-planfix',action='store_true',help=argparse.SUPPRESS)
    doctor.add_argument('--ports')
    doctor.add_argument('--sdk',type=Path)
    doctor.add_argument('--checkout',type=Path,help='Только указанный проект')
    doctor.add_argument('--backend-checkout',type=Path)
    doctor.add_argument('--expected-branch')
    doctor.add_argument('--expected-sha')
    coverage=commands.add_parser('coverage',help='Сверить план с фактами из stdin без отчёта')
    coverage.add_argument('--platforms',default='auto')
    summary = commands.add_parser('summary',help='Краткая диагностика лога или Vitest JSON')
    source=summary.add_mutually_exclusive_group(required=True)
    source.add_argument('--file',type=Path)
    source.add_argument('--stdin',action='store_true')
    summary.add_argument('--exit-code',type=int)
    summary.add_argument('--expected-tests',type=int)
    a = parser.parse_args(args)
    import diagnostics
    if a.command=='coverage':
        import mdreport
        data=json.loads(sys.stdin.buffer.read().decode('utf-8-sig'))
        print(inline(mdreport.coverage(data.get('facts',data),platform_scope(a.platforms))))
    elif a.command=='summary':
        print(inline(diagnostics.summary(a.file,exit_code=a.exit_code,expected=a.expected_tests)))
    else:
        result=diagnostics.doctor(a.checkout,platform_scope(a.platforms),sdk=a.sdk,ports=a.ports,
                                  backend=a.backend_checkout)
        front=result.get('frontend',{})
        print(inline(result))
        if a.expected_branch:
            need(front.get('branch')==a.expected_branch,'Не подтверждена целевая ветка фронтенда')
        if a.expected_sha:
            need(re.fullmatch('[a-fA-F0-9]{7,64}',a.expected_sha)
                 and front.get('sha','').lower().startswith(a.expected_sha.lower()),
                 'Не подтверждена целевая ревизия фронтенда')


if __name__=='__main__':
    sys.modules['qa']=sys.modules[__name__]
    try:
        main()
    except Problem as error:
        sys.exit('QA: '+str(error))
    except (OSError,ValueError,KeyError,TypeError,AttributeError,IndexError,subprocess.SubprocessError):
        sys.exit('QA: проверьте параметры, входные данные и доступность сервиса.')
