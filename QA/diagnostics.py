"""Short, local diagnostics. No browser, tracker, emulator or product is started."""
from collections import Counter
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys

from qa import ANDROID


def checkout_state(base):
    state = {'exists': base.is_dir(), 'nodeModules': (base / 'node_modules').is_dir(),
             'vitest': (base / 'node_modules/vitest/vitest.mjs').is_file()}
    if (base / '.git').exists() and shutil.which('git'):
        def git(*args):
            return subprocess.check_output(
                ['git', '--no-optional-locks', *args], cwd=base, text=True, timeout=6,
                stderr=subprocess.DEVNULL, encoding='utf8', errors='replace').strip()
        try:
            lines=git('status','--porcelain=v2','--branch','--untracked-files=normal').splitlines()
            for line in lines:
                if line.startswith('# branch.oid ') and '(initial)' not in line:
                    state['sha']=line.split()[-1]
                if line.startswith('# branch.head '):
                    state['branch']=line.split()[-1]
            state['changedFiles']=sum(not line.startswith('# ') for line in lines)
        except (OSError, subprocess.SubprocessError):
            state['git'] = 'не удалось определить состояние'
    elif (base / 'qa-revision.txt').is_file():
        sha = (base / 'qa-revision.txt').read_text('utf8').strip()
        if re.fullmatch('[a-fA-F0-9]{7,64}', sha):
            state['sha'] = sha
    state['dependencies']={}
    for name in ('package.json','package-lock.json','pnpm-lock.yaml','yarn.lock','bun.lock','poetry.lock','uv.lock'):
        path=base/name
        if path.is_file() and not path.is_symlink():
            state['dependencies'][name]=hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    return state


def android_tool(sdk,folder,exe):
    home = Path.home()
    roots = [sdk] if sdk else [
        os.getenv('ANDROID_HOME'), os.getenv('ANDROID_SDK_ROOT'),
        Path(os.environ['LOCALAPPDATA']) / 'Android/Sdk' if os.getenv('LOCALAPPDATA') else None,
        home / 'Android/Sdk', home / 'Library/Android/sdk',
        Path('D:/Android/Sdk') if os.name == 'nt' else None]
    filename = exe + ('.exe' if os.name == 'nt' else '')
    paths = (Path(p)/folder/filename for p in roots if p)
    return (not sdk and shutil.which(exe)) or next((str(p) for p in paths if p.is_file()),None)


def android_tools(sdk=None):
    return {'adb': bool(android_tool(sdk,'platform-tools','adb')),
            'emulator': bool(android_tool(sdk,'emulator','emulator')),
            'java': bool(shutil.which('java')), 'device': 'не проверялось'}


def device_candidates(platforms,sdk=None):
    """Count possible targets from host listings only. Never return names or serials."""
    def listing(tool,*args):
        if not tool:
            return None
        try:
            return subprocess.check_output([tool,*args],stderr=subprocess.DEVNULL,timeout=8,
                                           text=True,encoding='utf8',errors='replace').splitlines()
        except (OSError,subprocess.SubprocessError):
            return None

    scope=set(platforms or [])
    result={}
    if 'mobile' in scope or scope & ANDROID:
        lines=listing(android_tool(sdk,'platform-tools','adb'),'devices','-l')
        result['android']=None if lines is None else sum(
            1 for line in lines if re.match(r'^\S+\s+device(?:\s|$)',line)
            and not re.search(r'^emulator-|\b(?:model|product|device):(?:sdk_|generic|emulator|vbox|goldfish|ranchu)',line,re.I)
            and not re.match(r'^(?:127\.[\d.]+|localhost|\[?::1\]?):\d+\s',line,re.I))
    if scope & {'mobile','ios'}:
        lines=listing(shutil.which('idevice_id'),'-l')
        if lines is not None:
            result['ios']=sum(1 for line in lines if re.fullmatch(r'[\da-fA-F-]{20,48}',line.strip()))
        elif sys.platform=='darwin':
            lines=listing(shutil.which('xcrun'),'xctrace','list','devices')
            count=None
            for line in lines or []:
                if line.strip()=='== Devices ==':
                    count=0
                elif count is not None and line.startswith('=='):
                    break
                elif count is not None and re.search(
                        r'\(\d+(?:\.\d+){1,2}\)\s+\((?:[\da-fA-F]{40}|[\da-fA-F]{8}-[\da-fA-F]{16})\)\s*$',line):
                    count+=1
            result['ios']=count
        else:
            result['ios']=None
    return result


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


def host_os():
    return {'darwin':'macOS','win32':'Windows','linux':'Linux'}.get(sys.platform,'unknown')


def doctor(checkout, platforms, *, sdk=None, ports=None, backend=None, devices=False):
    tools = {name: bool(shutil.which(name)) for name in ['git', 'node']}
    result = {'python': sys.version.split()[0], 'tools': tools, 'hostOS':host_os(),
              'platforms': list(platforms) if platforms else 'auto',
              'planfix': 'отключён'}
    if checkout is not None:
        result['frontend'] = checkout_state(Path(checkout).resolve())
    if backend is not None:
        result['backend'] = checkout_state(Path(backend).resolve())
    if tools['node'] and (checkout or backend):
        try:
            version=subprocess.check_output(['node','--version'],timeout=4,stderr=subprocess.DEVNULL,
                                            text=True).strip()
            if re.fullmatch(r'v\d+\.\d+\.\d+',version):
                result['nodeVersion']=version
        except (OSError,subprocess.SubprocessError):
            pass
    if sdk or platforms and set(platforms) & ANDROID:
        result['android'] = android_tools(sdk)
    if devices:
        result['deviceCandidates']=device_candidates(platforms,sdk)
    if ports:
        result['localhost'] = local_ports(ports)
    return result


def summary(path=None, *, exit_code=None, expected=None):
    """Keep raw diagnostics in their file. Return bounded counts and failure locations."""
    raw=None if path else sys.stdin.buffer.read().decode('utf-8-sig',errors='replace')
    is_json=path.suffix.lower()=='.json' if path else raw.lstrip().startswith('{')
    if not is_json:
        patterns = {'error': r'\b(?:errors?|failed|fail|fatal|exception)\b|ошибк|падени',
                    'warning': r'\bwarn(?:ing)?\b|предупрежден'}
        hits = {key: {'count': 0, 'firstLines': []} for key in patterns}
        with (path.open(encoding='utf8', errors='replace') if path else io.StringIO(raw)) as log:
            n = 0
            for n, line in enumerate(log, 1):
                line=re.sub(r'(?<![\d.])0\s+(?:errors?|failed|failures?|warnings?)\b','',line,flags=re.I)
                for key, pattern in patterns.items():
                    if re.search(pattern, line, re.I):
                        hits[key]['count'] += 1
                        if len(hits[key]['firstLines']) < 5:
                            hits[key]['firstLines'].append(n)
        return {'lines':n,'markers':hits,'exitCode':exit_code,'complete':False}
    doc=json.loads(path.read_text('utf-8-sig') if path else raw)
    return test_summary(doc,exit_code=exit_code,expected=expected)


def test_summary(doc, *, exit_code=None,expected=None):
    if not isinstance(doc, dict) or 'testResults' not in doc:
        raise ValueError('Для JSON нужна сводка Vitest или Jest с testResults')
    failures = []
    names=doc.get('expectedNames')
    if names is not None:
        if not isinstance(names,list) or not all(isinstance(n,str) and n.strip() for n in names):
            raise ValueError('Для expectedNames нужен список полных имён тестов.')
        if expected is None:
            expected=len(names)
    actual=Counter()
    confirmed=executed=0
    incomplete=False
    for suite in doc['testResults']:
        items = suite.get('assertionResults', [])
        if names is not None:
            for case in items:
                if case.get('status') in ('passed','failed') and isinstance(case.get('fullName'),str):
                    actual[case['fullName']]+=1
        confirmed+=sum(case.get('status')=='passed' for case in items)
        executed+=sum(case.get('status') in ('passed','failed') for case in items)
        incomplete |= suite.get('status')!='passed' or any(case.get('status')!='passed' for case in items)
        failed = [i for i, case in enumerate(items) if case.get('status') == 'failed']
        if failed or suite.get('status') == 'failed':
            reason='test' if failed else 'before-tests' if not items else 'suite'
            failures.append({'file': Path(suite.get('name','')).name, 'failed': len(failed),'stage':reason,
                             'firstIndexes': failed[:5]})
    skipped=doc.get('numPendingTests',0)+doc.get('numTodoTests',0)
    failed_suites=max(len(failures),doc.get('numFailedTestSuites',0))
    complete=(exit_code==0 and not incomplete and doc.get('success') is True
              and not (failed_suites or doc['numFailedTests'] or skipped or doc.get('numPendingTestSuites'))
              and doc.get('numTotalTestSuites')==doc.get('numPassedTestSuites')
              and confirmed==doc['numTotalTests']==doc['numPassedTests'] and confirmed>0
              and expected==confirmed)
    comparison={}
    if names is not None:
        wanted=Counter(names)
        comparison=dict(missingNames=sum((wanted-actual).values()),unexpectedNames=sum((actual-wanted).values()))
        complete=complete and actual==wanted
    return {**comparison,'total': doc['numTotalTests'], 'passed': doc['numPassedTests'],'executed':executed,
            'failed': doc['numFailedTests'], 'skipped': skipped, 'expected':expected,
            'failedSuites':failed_suites,'firstFailures':failures[:5],'exitCode':exit_code,'complete':complete}
