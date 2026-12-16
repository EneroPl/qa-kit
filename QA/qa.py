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
    summary = commands.add_parser('summary',help='Прочитать существующий лог без копирования')
    summary.add_argument('--file',type=Path,required=True)
    a = parser.parse_args(args)
    import diagnostics
    if a.command=='summary':
        print(inline(diagnostics.summary(a.file)))
    else:
        print(inline(diagnostics.doctor(a.checkout,platform_scope(a.platforms),sdk=a.sdk,ports=a.ports)))


if __name__=='__main__':
    sys.modules['qa']=sys.modules[__name__]
    try:
        main()
    except Problem as error:
        sys.exit('QA: '+str(error))
    except (OSError,ValueError,KeyError,TypeError,AttributeError,IndexError,subprocess.SubprocessError):
        sys.exit('QA: проверьте параметры, входные данные и доступность сервиса.')
