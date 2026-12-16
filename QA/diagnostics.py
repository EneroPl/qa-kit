"""Short, local diagnostics. No browser, tracker, emulator or product is started."""
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys


def checkout_state(base):
    state = {'exists': base.is_dir(), 'nodeModules': (base / 'node_modules').is_dir(),
             'vitest': (base / 'node_modules/vitest/vitest.mjs').is_file()}
    if (base / '.git').exists() and shutil.which('git'):
        def git(*args):
            return subprocess.check_output(
                ['git', '--no-optional-locks', *args], cwd=base, text=True, timeout=6,
                stderr=subprocess.DEVNULL, encoding='utf8', errors='replace').strip()
        try:
            state['sha'] = git('rev-parse', 'HEAD')
            state['branch'] = git('branch', '--show-current') or 'detached HEAD'
            state['changedFiles'] = len(git('status', '--porcelain', '--untracked-files=normal').splitlines())
        except (OSError, subprocess.SubprocessError):
            state['git'] = 'не удалось определить состояние'
    elif (base / 'qa-revision.txt').is_file():
        sha = (base / 'qa-revision.txt').read_text('utf8').strip()
        if re.fullmatch('[a-fA-F0-9]{7,64}', sha):
            state['sha'] = sha
    return state


def android_tools(sdk=None):
    home = Path.home()
    roots = [sdk] if sdk else [
        os.getenv('ANDROID_HOME'), os.getenv('ANDROID_SDK_ROOT'),
        Path(os.environ['LOCALAPPDATA']) / 'Android/Sdk' if os.getenv('LOCALAPPDATA') else None,
        home / 'Android/Sdk', home / 'Library/Android/sdk',
        Path('D:/Android/Sdk') if os.name == 'nt' else None]
    def installed(folder, exe):
        filename = exe + ('.exe' if os.name == 'nt' else '')
        return bool((not sdk and shutil.which(exe)) or
                    any((Path(p)/folder/filename).is_file() for p in roots if p))
    return {'adb': installed('platform-tools', 'adb'), 'emulator': installed('emulator', 'emulator'),
            'java': bool(shutil.which('java')), 'device': 'не проверялось'}


def local_ports(raw):
    """Probe only the local development ports specifically requested."""
    ports = raw.split(',')
    if len(ports) > 8 or not all(p.isdecimal() and 0 < int(p) <= 65535 for p in ports):
        raise ValueError('Укажите до восьми портов локального стенда через запятую')
    result = {}
    for p in dict.fromkeys(ports):
        try:
            with socket.create_connection(('127.0.0.1', int(p)), timeout=0.4):
                result[p] = 'есть соединение'
        except OSError:
            result[p] = 'нет соединения'
    return result


def doctor(checkout, platforms, off, sdk=None, ports=None):
    tools = {name: bool(shutil.which(name)) for name in ['git', 'node']}
    modules = {name: importlib.util.find_spec(name) is not None for name in ['lxml', 'PIL', 'numpy']}
    result = {'python': sys.version.split()[0], 'modules': modules, 'tools': tools,
              'frontend': checkout_state(Path(checkout).resolve()),
              'platforms': list(platforms) if platforms else 'auto',
              'planfix': 'отключён' if off else 'доступ не проверялся'}
    backend = Path(checkout).resolve().parent / 'backend'
    if backend.is_dir():
        result['backend'] = checkout_state(backend)
    if not platforms or set(platforms) & {'a14', 'a16'}:
        result['android'] = android_tools(sdk)
    if ports:
        result['localhost'] = local_ports(ports)
    return result


def summary(path):
    """Keep raw diagnostics in their file. Return bounded counts and failure locations."""
    if path.suffix.lower() != '.json':
        patterns = {'error': r'\b(?:errors?|failed|fail|fatal|exception)\b|ошибк|падени',
                    'warning': r'\bwarn(?:ing)?\b|предупрежден'}
        hits = {key: {'count': 0, 'firstLines': []} for key in patterns}
        with path.open(encoding='utf8', errors='replace') as log:
            n = 0
            for n, line in enumerate(log, 1):
                for key, pattern in patterns.items():
                    if re.search(pattern, line, re.I):
                        hits[key]['count'] += 1
                        if len(hits[key]['firstLines']) < 5:
                            hits[key]['firstLines'].append(n)
        return {'lines': n, 'markers': hits}
    doc = json.loads(path.read_text('utf-8-sig'))
    return test_summary(doc)


def test_summary(doc):
    if not isinstance(doc, dict) or 'testResults' not in doc:
        raise ValueError('Для JSON нужна сводка Vitest с testResults')
    failures = []
    for suite in doc['testResults']:
        items = suite.get('assertionResults', [])
        failed = [i for i, case in enumerate(items) if case.get('status') == 'failed']
        if failed or suite.get('status') == 'failed':
            failures.append({'file': Path(suite['name']).name, 'failed': len(failed),
                             'firstIndexes': failed[:5]})
    return {'total': doc['numTotalTests'], 'passed': doc['numPassedTests'],
            'failed': doc['numFailedTests'], 'skipped': doc.get('numPendingTests', 0) + doc.get('numTodoTests', 0),
            'failedSuites': len(failures), 'firstFailures': failures[:5]}

