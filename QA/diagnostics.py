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

from qa import ANDROID, ROOT, inline, need, platform_scope


# Cues for a second reading, never a conclusion about permissions.
SOURCE_KINDS={'task':'постановка','docs':'документация','design':'макеты','environment':'окружение'}
ROLE_CUES={
    'Ассистент':r'ассистент\w*|помощни[кц]\w*|assistants?',
    'Владелец':r'владел(?:ец|ьц\w*|иц\w*)|owners?',
    'Организатор':r'организатор\w*|organi[sz]ers?',
    'Редактор':r'редактор(?:а|у|ом|е|ы|ов|ам|ами|ах)?|editors?',
    'Наблюдатель':r'наблюдател\w*|зрител\w*|viewers?',
    'Читатель':r'читател\w*|readers?',
    'Гость':r'гост(?:ь|я|ем|ю|е|и|ей|ям|ями|ях)|guests?',
    'Администратор':r'админ(?:истратор)?\w*|admins?|administrators?',
    'Руководитель':r'руководител\w*|начальник\w*|босс\w*|managers?',
    'Исполнитель':r'исполнител\w*|assignees?',
    'Участник':r'участни[кц]\w*|participants?|members?',
    'Делегирование':r'чуж\w*|делегир\w*|от имени|за другого|on behalf of|delegates?'
}
ROLE_PATTERNS={key:re.compile(r'\b(?:'+value+r')\b',re.I) for key,value in ROLE_CUES.items()}
INPUT_CUES={
    'typing':r'с клавиатур\w*|ручн\w+ ввод\w*|ввести вручную',
    'arrows':r'стрелк\w*|степпер\w*',
    'paste':r'встав\w* из буфера|ctrl\s*\+\s*v',
    'clear':r'очист\w* пол\w*|стереть знач\w*',
    'linked':r'через связанн\w+ пол\w*'
}


DISPLAY_CUES={
    'hint':r'подсказк\w*|(?:под датой|под полем)[^.!?\n]{0,45}подпись|\b\w*hint\b|tooltip',
    'summary':r'строк[аеу] (?:в форме|повтора|итога)|сводк\w*|резюме|\b\w*summary\b',
    'preview':r'предпросмотр\w*|превью|\b\w*preview\b',
    'counter':r'сч[её]тчик\w*|\b\w*counter\b',
    'total':r'итогов\w+ сумм\w*|к оплате|стоимость|\b\w*total\b',
    'label':r'заголов\w*|\bметк[аиуе]|\b\w*label\b',
}
PERIODS={'year':r'год(?:а|у|ов\w*)?|лет|years?', 'month':r'месяц\w*|months?',
         'week':r'недел\w*|weeks?', 'day':r'д(?:ень|ня|ней)|days?'}
QUANTITY=r'\b(?:интервал\w*|количеств\w*|срок\w*|периодичност\w*|цен[аеуы]|сумм\w*|числ[оа]|лимит\w*|тариф\w*|кол-во|interval|quantity|count|duration|amount|price)\b'


def display_signals(parts,views):
    """Local review cues. Never return source text, paths or expression contents."""
    need(isinstance(views,dict) and all(isinstance(k,str) and re.fullmatch(r'[1-9]\d{0,4}',k)
         and int(k)<=len(parts) and isinstance(v,str) and v.strip() for k,v in views.items()),
         'Привяжите фрагменты views к номерам пунктов source-scan.')
    result={}
    for i,part in enumerate(parts):
        key=str(i+1)
        code=re.sub(r'<!--.*?-->|/\*.*?\*/',' ',views.get(key,''),flags=re.S)
        variable=re.search(r'\bраз\s+в\s+(?:[nнхx]|\{\w+\})\s+',part,re.I)
        if not (variable or re.search(QUANTITY,re.sub(r'\bINTERVAL=\w+', '',part),re.I) or code):
            continue
        # Include adjacent captions from the same requirement, not the entire document.
        context=' '.join(parts[i:i+3]) if variable else part
        if not variable and i+1<len(parts) and re.match(
                r'(?i)(?:под (?:полем|датой)|подсказка|сч[её]тчик|итоговая сумма|предпросмотр|строка в форме)\b',
                parts[i+1]):
            context+=' '+parts[i+1]
        outputs=[name for name,pattern in DISPLAY_CUES.items() if re.search(pattern,context+' '+code,re.I)]
        if 'hint' not in outputs and re.search(r'\bподпис[ьи]\b',context,re.I):
            outputs.append('label')
            outputs=list(dict.fromkeys(outputs))
        flags=[]
        if code:
            calls=re.findall(r"""\b(?:t|translate)\(\s*['"][^'"]+['"]([^)]{0,240})\)""",code)
            if any(not args.strip() or ('date' in args.lower() and not re.search(QUANTITY,args,re.I))
                   for args in calls) or re.search(r'(?:кажды[йеую]|every)\s+\w+\s*\{date\}',code,re.I):
                flags.append('constantOrDateOnly')
            if (re.search(r'withInterval|plural|\{(?:count|interval|quantity)\}',code,re.I)
                    and ('constantOrDateOnly' in flags or len(outputs)>1)):
                flags.append('differentFormats')
        if not (outputs or flags or variable):
            continue
        # In "раз в N лет в день и месяц начала" only years are a frequency.
        units=[name for name,pattern in PERIODS.items()
               if (re.match(r'(?:'+pattern+r')\b',part[variable.end():],re.I) if variable
                   else re.search(r'\b(?:'+pattern+r')\b',part,re.I))]
        signal=dict(outputs=outputs)
        if units:
            signal['units']=units
        if flags:
            signal['flags']=flags
        if match:=re.search(r'\b(?:интервал\w*|значени\w*|количеств\w*)\s*[:—-]?\s*(\d{1,5}(?:(?:,\s*|\s+и\s+)\d{1,5})+)(?!\d|\.\d)',part,re.I):
            signal['values']=list(dict.fromkeys(re.findall(r'\d+',match[1])))
        result[key]=signal
    return result


def source_scan(sources):
    """Number all supplied statements, including those without known words. No raw excerpts in output."""
    need(isinstance(sources,dict) and sources,'Передайте материалы по коротким ID.')
    result={}
    for key,src in sources.items():
        need(isinstance(key,str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,39}',key)
             and isinstance(src,dict) and {'kind','text'}<=set(src)<={'kind','text','views'} and isinstance(src['kind'],str)
             and src['kind'] in SOURCE_KINDS and isinstance(src['text'],str) and src['text'].strip(),
             'Для каждого источника нужны ID, kind и непустой text.')
        # Keep numbered list markers with their text and do not split decimals.
        parts=[]
        for line in src['text'].splitlines():
            line=re.sub(r'^\s*\d+[.)]\s+', '',line.strip())
            parts.extend(s.strip() for s in re.split(r'(?<=[.!?;])\s+',line) if s.strip())
        need(0<len(parts)<=10000,'Проверьте размер выбранного материала.')
        hints={}
        for index,part in enumerate(parts,1):
            matches=[role for role,pattern in ROLE_PATTERNS.items() if pattern.search(part)]
            if matches:
                hints[str(index)]=matches
        views=src.get('views',{})
        displays=display_signals(parts,views) if src['kind']!='environment' or views else {}
        material=[parts,sorted(views.items())] if views else parts
        result[key]=dict(kind=src['kind'],count=len(parts),
                         stamp=hashlib.sha256(inline(material).encode()).hexdigest()[:16])
        if displays:
            result[key]['displays']=displays
        if hints:
            result[key]['hints']=hints
        for index,part in enumerate(parts,1):
            methods=[via for via,pattern in INPUT_CUES.items() if re.search(pattern,part,re.I)]
            if len(methods)>1 or methods and re.search(r'\b(?:пол[ея]|ввод\w*|ввест\w*|числ\w*)\b',part,re.I):
                result[key].setdefault('methods',{})[str(index)]=methods
    return result


BINDING=r'[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*'
SITE=r'[A-Za-z][A-Za-z0-9_-]{0,23}\.[1-9]\d{0,4}'


def scan_stamp(scan):
    raw=json.dumps({k:v for k,v in scan.items() if k!='stamp'},sort_keys=True,separators=(',',':'))
    return hashlib.sha256(raw.encode()).hexdigest()[:20]


def verify_scan(scan):
    need(isinstance(scan,dict) and set(scan)=={'component','seed','sites','stamp','paths','reasons'}
         and isinstance(scan['component'],str) and re.fullmatch(r'[a-z][a-z0-9]{0,60}',scan['component'])
         and isinstance(scan['sites'],dict) and 1<=len(scan['sites'])<=300
         and isinstance(scan['seed'],str) and scan['seed'] in scan['sites']
         and all(isinstance(k,str) and re.fullmatch(SITE,k) and isinstance(v,str)
                 and len(v)<=100 and re.fullmatch(BINDING,v) for k,v in scan['sites'].items())
         and isinstance(scan['paths'],dict) and set(scan['paths'])<=set(scan['sites'])
         and all(v==['typing','arrows'] for v in scan['paths'].values())
         and isinstance(scan['reasons'],dict) and scan['reasons'].keys()==scan['sites'].keys()
         and all(v in ('seed','component','handler','logic') for v in scan['reasons'].values())
         and scan['stamp']==scan_stamp(scan),'Состав привязок изменён. Повторите analog-scan.')


def shared_calls(files,models):
    """Index direct calls on a field. These are review candidates, never proof of a defect."""
    index={model:set() for model in models if model!='dynamic'}
    tails={}
    for model in index:
        tails.setdefault(model.rsplit('.',1)[-1],set()).add(model)
    call=re.compile(r'('+BINDING+r')\s*\(\s*('+BINDING+r')\s*(?=[,)])')
    for text in files.values():
        # Never evaluate a template or script. Ignore literals and comments in the script.
        scripts=re.findall(r'<script\b[^>]*>(.*?)</script\s*>',text,re.I|re.S)
        for script in scripts or [text]:
            script=re.sub(r'''//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`''',
                          ' ',script,flags=re.S)
            for fn,arg in call.findall(script):
                if fn in ('if','for','while','switch','watch','console.log','console.debug'):
                    continue
                candidates={arg} if arg in index else tails.get(arg.rsplit('.',1)[-1],set()) if '.' in arg else set()
                if len(candidates)==1:
                    index[next(iter(candidates))].add(fn)
    return index


def analog_scan(data):
    """Find direct Vue bindings in the supplied feature, never read paths or execute source."""
    from html.parser import HTMLParser
    need(isinstance(data,dict) and set(data)=={'files','file','model'} and isinstance(data['files'],dict)
         and isinstance(data['file'],str) and data['file'] in data['files']
         and isinstance(data['model'],str) and re.fullmatch(BINDING,data['model']),
         'Нужны files с текстами компонентов, file и model исходного поля.')
    found=[]
    class Reader(HTMLParser):
        def handle_starttag(self,tag,attrs):
            component=tag.replace('-','')
            if not re.fullmatch(r'[a-z][a-z0-9]{0,60}',component):
                return
            handlers=set()
            for attr,value in attrs:
                if value and re.fullmatch(r'(?:@|v-on:)(?:change|input|blur|update:model-?value)',attr.split('.')[0]):
                    match=re.match(r'('+BINDING+r')\s*(?:\(|$)',value.strip())
                    if match:
                        handlers.add(match[1])
            stepper=component.endswith('stepper') or component=='input' and dict(attrs).get('type')=='number'
            for attr,value in attrs:
                if attr.split('.')[0] in ('v-model','v-model:modelvalue','v-model:model-value',
                                           ':model-value',':modelvalue','v-bind:model-value','v-bind:modelvalue'):
                    model=(value or '').strip()
                    # An expression still needs review. Never echo its contents.
                    if len(model)>100 or not re.fullmatch(BINDING,model):
                        model='dynamic'
                    found.append((key,component,model,handlers,stepper))
    for key,text in sorted(data['files'].items()):
        need(re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,23}',key) and isinstance(text,str) and text.strip(),
             'Передайте непустые компоненты под короткими ID.')
        reader=Reader()
        reader.feed(text)
        reader.close()
    original=[row for row in found if row[0]==data['file'] and row[2]==data['model'] and row[2]!='dynamic']
    need(len(original)==1,'Исходная привязка отсутствует или неоднозначна. Сверьте область поиска вручную.')
    _,component,model,handlers,_=original[0]
    calls=shared_calls(data['files'],{row[2] for row in found})
    seed_calls=calls[model]
    sites,paths,reasons={},{},{}
    counts=Counter()
    for row in found:
        key,tag,model,callbacks,stepper=row
        reason=('seed' if row is original[0] else 'component' if tag==component else
                'handler' if callbacks & handlers else
                'logic' if (callbacks|calls.get(model,set())) & (handlers|seed_calls) else None)
        if not reason:
            continue
        counts[key]+=1
        site=f'{key}.{counts[key]}'
        sites[site]=model
        reasons[site]=reason
        if stepper:
            paths[site]=['typing','arrows']
        if row is original[0]:
            seed=site
    scan=dict(component=component,seed=seed,sites=sites,paths=paths,reasons=reasons)
    scan['stamp']=scan_stamp(scan)
    verify_scan(scan)
    return scan


def fix_diff(checkout,fix,tested,parent=None):
    """Compare local Git objects only. Ancestry is not evidence of a deployed fix."""
    from qa import Problem
    need((checkout/'.git').exists(),'Нужна локальная копия проекта с историей Git.')
    env=dict(os.environ,GIT_NO_LAZY_FETCH='1',GIT_ALLOW_PROTOCOL='',GIT_TERMINAL_PROMPT='0')
    for name in ('GIT_DIR','GIT_COMMON_DIR','GIT_WORK_TREE','GIT_OBJECT_DIRECTORY','GIT_INDEX_FILE',
                 'GIT_ALTERNATE_OBJECT_DIRECTORIES','GIT_SHALLOW_FILE'):
        env.pop(name,None)

    def read(*args,ancestor=False):
        try:
            result=subprocess.run(['git','--no-optional-locks','--no-replace-objects',*args],
                cwd=checkout,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,timeout=12)
        except (OSError,subprocess.SubprocessError):
            raise Problem('Git недоступен или проверка превысила время. Укажите ограничение.') from None
        if ancestor and result.returncode==1:
            return False
        need(result.returncode==0,'Не удалось сверить локальную историю. Проверьте SHA и полноту копии.')
        return True if ancestor else result.stdout.decode('utf8',errors='replace')

    def commit(sha):
        need(re.fullmatch('[0-9a-fA-F]{7,64}',sha),'Ожидается SHA коммита.')
        actual=read('rev-parse','--verify',sha+'^{commit}').strip()
        need(actual.startswith(sha.lower()),'Неоднозначная ревизия. Передайте полный SHA.')
        return actual

    def changes(base,tip):
        data=read('diff','--no-ext-diff','--no-textconv','--no-renames','--name-only','-z',base,tip,'--')
        return set(filter(None,data.split('\0')))

    fix,tested=commit(fix),commit(tested)
    parents=read('rev-list','--parents','-1',fix).split()[1:]
    need(parents,'Нет родителя исправления в доступной истории. Проверьте границу клона.')
    need(parent or len(parents)==1,'Для слияния явно укажите SHA родителя сравнения через --parent.')
    base=commit(parent) if parent else parents[0]
    need(base in parents,'Указанный коммит не является родителем исправления.')
    paths=changes(base,fix)
    related=read('merge-base','--is-ancestor',fix,tested,ancestor=True)
    shallow=read('rev-parse','--is-shallow-repository').strip()=='true'
    different=paths & changes(fix,tested)
    return dict(fix=fix,parent=base,tested=tested,inHistory=related if related or not shallow else None,
                files=len(paths),different=len(different),
                paths=[dict(path=p,differs=p in different) for p in sorted(paths)[:40]])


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


def android_ready(emulator, platform, timeout, sdk=None):
    """Read only the selected emulator. Do not list, start or change devices."""
    import time
    from qa import ANDROID_VERSIONS, Problem
    apis = {'a14':'34', 'a16':'36', 'a17':'37'}
    need(platform in apis and re.fullmatch(r'emulator-\d{1,5}',emulator)
         and 1<=timeout<=300, 'Проверьте эмулятор, платформу и тайм-аут.')
    adb=android_tool(sdk,'platform-tools','adb')
    need(adb,'ADB недоступен. Проверьте SDK.')
    # A single read-only shell round trip for all three properties.
    cmd=[adb,'-s',emulator,'shell',
         'getprop sys.boot_completed; getprop ro.build.version.release; getprop ro.build.version.sdk']
    deadline=time.monotonic()+timeout
    attempts=0
    reason='нет связи с ADB'
    while (remaining:=deadline-time.monotonic())>0:
        attempts+=1
        try:
            raw=subprocess.check_output(cmd,stderr=subprocess.DEVNULL,timeout=min(remaining,5))
        except subprocess.SubprocessError:
            reason='нет ответа ADB'
        else:
            values=raw.decode('ascii',errors='replace').splitlines()
            reason='загрузка не завершена'
            if len(values)==3 and values[0]=='1':
                need(values[1:]==[ANDROID_VERSIONS[platform],apis[platform]],
                     'Версия Android или API не соответствует выбранной платформе.')
                return dict(booted=True,android=values[1],api=values[2],polls=attempts)
        time.sleep(max(0,min(1,deadline-time.monotonic())))
    raise Problem(f'Эмулятор не готов за {timeout} с, {reason}. Запросов — {attempts}.')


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
    comparison={'namesVerified':False,'basis':'names' if names is not None else
                'count' if expected is not None else 'unverified'}
    if names is not None:
        wanted=Counter(names)
        comparison.update(missingNames=sum((wanted-actual).values()),unexpectedNames=sum((actual-wanted).values()),
                          namesVerified=actual==wanted and bool(wanted))
        complete=complete and actual==wanted
    return {**comparison,'suiteErrors':sum(f['failed']==0 for f in failures),
            'total': doc['numTotalTests'], 'passed': doc['numPassedTests'],'executed':executed,
            'failed': max(doc['numFailedTests'],executed-confirmed), 'skipped': skipped, 'expected':expected,
            'failedSuites':failed_suites,'firstFailures':failures[:5],'exitCode':exit_code,'complete':complete}


# Only local elapsed times and a closed vocabulary. No commands, paths or test data.
MODES = {'full','quick','bug','supplement','regression'}
STAGES = {
    'analysis','design','build','api','data','lint','types','tests','pc','mobile','backend',
    'physical','emulator','ios','boot','login','webview','scenarios','reconnect',
    'verify','cleanup','report','send','user','tool','retry'
}
OUTCOMES = {'done','failed','blocked','skipped','cancelled'}


def timing_summary(rows, elapsed):
    """Intervals are half-open, measured in ms from start. Do not add concurrent spans."""
    stages = {}
    events = Counter()
    spans = []
    for name, begin, end, result in rows:
        stop = elapsed if end is None else end
        duration = stop - begin
        stages[name] = stages.get(name, 0) + duration
        events[begin] += 1
        events[stop] -= 1
        spans.append(dict(stage=name, startMs=begin, endMs=end, durationMs=duration, result=result))
    active = previous = parallel = uncovered = 0
    for instant in sorted(events):
        if active > 1:
            parallel += instant - previous
        elif not active:
            uncovered += instant - previous
        active += events[instant]
        previous = instant
    return dict(durationMs=elapsed, parallelMs=parallel, unattributedMs=uncovered+elapsed-previous,
                stageMs=stages, counts=dict(Counter(s['stage'] for s in spans)),
                outcomes=dict(Counter(s['result'] or 'active' for s in spans)), spans=spans)


def timing(run, actions, platforms=None, *, root=ROOT):
    """One atomic transition per call, also usable by local scenario drivers."""
    from contextlib import closing
    import secrets
    import sqlite3
    import time
    from qa import Problem

    start = run == 'start'
    if start:
        need(len(actions)==1 and actions[0] in MODES, 'Укажите режим проверки.')
    elif run == 'recent':
        need(not actions and not platforms, 'Используйте time recent без параметров.')
    else:
        need(re.fullmatch('[0-9a-f]{16}',run) and actions, 'Нужны ID прогона и действие.')
    clients = platform_scope(platforms) if platforms is not None else None
    folder = root/'.qa-kit'
    path = folder/'timing.sqlite3'
    need(not folder.is_symlink() and not path.is_symlink() and path.resolve().parent.parent==root.resolve(),
         'Недопустимый путь хронометража.')
    if start:
        folder.mkdir(mode=0o700, exist_ok=True)
    elif not path.is_file():
        if run=='recent':
            return []
        raise Problem('Прогон не найден.')
    try:
        with closing(sqlite3.connect(path,timeout=5)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if start:
                db.execute('''CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, version TEXT, mode TEXT, platforms TEXT,
                    started INTEGER, clock INTEGER, elapsed INTEGER, result TEXT)''')
                db.execute('''CREATE TABLE IF NOT EXISTS spans (
                    run TEXT, stage TEXT, main INTEGER, begin INTEGER, end INTEGER, result TEXT)''')
                db.execute('CREATE INDEX IF NOT EXISTS by_run ON spans(run,end)')
                run = secrets.token_hex(8)
                version = (root/'qa-acceptance'/'VERSION').read_text('ascii').strip()
                need(re.fullmatch(r'\d+\.\d+\.\d+',version),'Не определена версия QA Kit.')
                db.execute('INSERT INTO runs VALUES(?,?,?,?,?,?,NULL,NULL)',
                           (run,version,actions[0],','.join(clients or []),
                            time.time_ns()//1_000_000,time.perf_counter_ns()//1_000_000))
                db.execute("INSERT INTO spans VALUES(?, 'analysis',1,0,NULL,NULL)",(run,))
                return {'run':run}
            if run=='recent':
                return [dict(run=i,version=v,mode=m,platforms=p.split(',') if p else [],
                             startedUtcMs=s,durationMs=d,result=r)
                        for i,v,m,p,s,d,r in db.execute('''SELECT id,version,mode,platforms,started,elapsed,result
                                                           FROM runs ORDER BY rowid DESC LIMIT 20''')]
            row = db.execute('SELECT version,mode,platforms,started,clock,elapsed,result FROM runs WHERE id=?',
                             (run,)).fetchone()
            need(row, 'Прогон не найден.')
            version,mode,scope,started,clock,elapsed,outcome = row
            inspect = actions==['show']
            need(not inspect or platforms is None, 'Просмотр не меняет охват.')
            need(inspect or outcome is None, 'Прогон завершён.')
            if elapsed is None:
                elapsed = time.perf_counter_ns()//1_000_000 - clock
                last = db.execute('SELECT max(coalesce(end,begin)) FROM spans WHERE run=?',(run,)).fetchone()[0]
                need(elapsed>=last, 'Системный таймер сброшен. Начните отдельный прогон.')
            if clients:
                scope=','.join(clients)
                db.execute('UPDATE runs SET platforms=? WHERE id=?',(scope,run))
            for index, token in enumerate([] if inspect else actions):
                name, sep, status = token.partition(':')
                if name=='finish':
                    need(status in OUTCOMES and index==len(actions)-1, 'Укажите результат в конце команды.')
                    need(scope or status=='cancelled', 'Укажите охват через --platforms.')
                    if status!='cancelled':
                        need(not db.execute('SELECT 1 FROM spans WHERE run=? AND end IS NULL AND main=0',
                                            (run,)).fetchone(), 'Сначала завершите параллельные этапы.')
                    db.execute('UPDATE spans SET end=?,result=? WHERE run=? AND end IS NULL',(elapsed,status,run))
                    db.execute('UPDATE runs SET elapsed=?,result=? WHERE id=?',(elapsed,status,run))
                    outcome=status
                    break
                if sep:
                    need(name in STAGES and status in OUTCOMES, 'Неизвестный этап или результат.')
                    changed=db.execute('UPDATE spans SET end=?,result=? WHERE run=? AND stage=? AND end IS NULL',
                                       (elapsed,status,run,name))
                    need(changed.rowcount==1,'Этап не открыт.')
                    continue
                main = not name.startswith('+')
                name = name.removeprefix('+')
                need(name in STAGES, 'Неизвестный этап.')
                need(not db.execute('SELECT 1 FROM spans WHERE run=? AND stage=? AND end IS NULL',
                                    (run,name)).fetchone(), 'Этап уже открыт.')
                if main:
                    db.execute("UPDATE spans SET end=?,result='done' WHERE run=? AND main=1 AND end IS NULL",
                               (elapsed,run))
                db.execute('INSERT INTO spans VALUES(?,?,?,?,NULL,NULL)',(run,name,main,elapsed))
            if not inspect and not outcome:
                return {'run':run}
            rows=db.execute('SELECT stage,begin,end,result FROM spans WHERE run=? ORDER BY rowid',(run,))
            summary=timing_summary(rows,elapsed)
            if not inspect:
                del summary['spans']
            return dict(run=run,version=version,mode=mode,platforms=scope.split(',') if scope else [],
                        startedUtcMs=started,endedUtcMs=started+elapsed if outcome else None,
                        result=outcome,**summary)
    except sqlite3.Error:
        raise Problem('Хронометраж недоступен. Состояние других прогонов не меняйте.') from None


def timing_cli(args):
    import argparse
    parser=argparse.ArgumentParser(prog='qa.py time',description='Локальный хронометраж без данных задач.',
        epilog='start full | ID build +tests | ID tests:done pc | ID finish:done --platforms pc | ID show | recent')
    parser.add_argument('run')
    parser.add_argument('actions',nargs='*')
    parser.add_argument('--platforms')
    cut=args.index('--') if '--' in args else len(args)
    a=parser.parse_args(args[:cut])
    if cut==len(args):
        print(inline(timing(a.run,a.actions,a.platforms)))
        return
    # Preserve the child's streams, exit code and working directory. Never record argv.
    need(len(a.actions)==1 and a.actions[0] in STAGES and cut+1<len(args)
         and re.fullmatch('[0-9a-f]{16}',a.run), 'Нужны ID, этап и команда после --.')
    stage=a.actions[0]
    timing(a.run,['+'+stage],a.platforms)
    result='failed'
    try:
        code=subprocess.run(args[cut+1:]).returncode
        result='done' if code==0 else 'failed'
    except KeyboardInterrupt:
        result='cancelled'
        raise
    finally:
        timing(a.run,[stage+':'+result])
    raise SystemExit(code)
