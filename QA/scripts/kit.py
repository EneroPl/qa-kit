"""Standalone Python 3.10+ bootstrap and update tool for EneroPl/qa-kit."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile

RELEASES = 'https://github.com/EneroPl/qa-kit/releases'
LIMIT = 16 * 1024 * 1024
SKILL = 'QA/qa-acceptance/'
SUPERVISOR = 'QA/qa-supervisor/'
PROFILES = (SKILL,SUPERVISOR)
VERSION = SKILL + 'VERSION'
MANUAL = 'QA-шаблон.md'
ARCHIVE = 'QA-kit.zip'
FILES_1_0 = (
    'qa.cmd', 'qa.py', 'build.py', 'compact.py', 'history.py', 'diagnostics.py',
    'requirements.txt', 'README.md', 'examples/content.json', 'examples/desktop.json',
    'templates/full.html', 'templates/bug.html', 'templates/report-tools.html', 'templates/theme.css',
    'templates/v11.css', 'templates/actions.js', 'templates/player.js', 'templates/v11.js',
    'templates/imported.js', 'templates/imported.css', 'templates/regression.html',
    'tests/cli.py', 'tests/template.cjs', 'tests/scope.py', 'tests/kit.py',
    'scripts/sync_skill.py', 'scripts/package_kit.py', 'scripts/kit.py',
)
# Keep previous layouts readable when the release allowlist changes.
FILES_2 = (*FILES_1_0, 'mdreport.py', 'hub.py', 'tests/hub.py')
FILES_3 = (*FILES_2, 'journal.py', 'journal_io.py', 'templates/journal.html', 'tests/journal.py')
FILES = (*FILES_3,'supervisor.py','isolated.py','tests/supervisor.py','qa-supervisor/SKILL.md','qa-supervisor/VERSION')
LAYOUTS = (FILES_1_0, FILES_2, FILES_3, FILES)
# Original distribution (66dc92f). Only these files changed during the migration.
LEGACY = {
    'QA/scripts/package_kit.py': 'd43e38c04a95c65d0494d1c033f6d8c6f2e6568bdaace2fb14999f42199675e3',
    'QA/scripts/sync_skill.py': 'c6130fd2d3b411d2a966426dcd3f036737a76f4b36529b7d0783ddae77afa827',
    'QA/qa.py': 'a3361a51360127a13bf3e8952b586a6b813f29cd4b072cf04f7bd245a0d0f448',
    'QA/README.md': 'cdf15b31ba1fe483db7eed0140b55285cf046974604e5b1dc7a16b32c9a5702e',
    SKILL + 'SKILL.md': '7907a65b2c932cdf74d912742d9d76c1847a44db3bd258d38a0f7a36fe207f85',
    MANUAL: '35433edf339575a2ce89e73376ba2d9725215e420bf449db2ffc18918ce1d798',
}
LEGACY['QA/' + MANUAL] = LEGACY[MANUAL]
# Users who unpacked the ZIP manually have no installation state. Accept only
# known original bytes when migrating their files to managed updates.
UNPACKED_1_0 = {
    MANUAL: '81428d7bb852eb2a0bdb904ad2d671156115dd850581b16049bc89e00a7eecc8',
    'QA/compact.py': '48524e59ee4e802aeb68a72e00e7a693e275c384046217000ab51e496a2d04e1',
    'QA/templates/actions.js': 'a6718b52e3bb81d4a354904d2ff154a74e29bc316ec2f2a12e22b1203a7a1f16',
    'QA/templates/player.js': 'ff30fc11ae3d1633e2ebcd5bdd972220fe56ecc9a671233057531d90d60d3af9',
    'QA/templates/v11.css': '364da69c395c68e5cba212d7f2d299c4b96bb3163f4e7da868b02ce7dc265779',
    'QA/templates/v11.js': 'acbeb72082553c072407c1bf64a70622b4a3b1fbf33095aeb3cec0b18cf81afc',
    'QA/tests/cli.py': '2b891179196b6b28b0d3544d6e529da80d61a172aec89daaf7d226405c106964',
    'QA/tests/template.cjs': 'bee9b10db1f33241e675341bd1ef7f8e6738f7bcdafedc803fc972888d1158c1',
    'QA/qa-acceptance/references/reporting.md': '38126665e2b4cfa88aa6e24bb859d14af1af7af01bbae7e35434fd49ce8109b6',
    'QA/qa-acceptance/VERSION': '59854984853104df5c353e2f681a15fc7924742f9a2e468c29af248dce45ce03',
    'QA/scripts/kit.py': 'd77e6bd353451af2104be1449327dceba57d5723af0936184ad0e3726233ee21',
}
UNPACKED_1_0['QA/' + MANUAL] = UNPACKED_1_0[MANUAL]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def version(text):
    if not re.fullmatch(r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)', text):
        raise ValueError('Ожидается версия X.Y.Z')
    return tuple(map(int, text.split('.')))


def unpack(data):
    """Never unpack arbitrary paths. A new file layout requires a new bootstrap."""
    if len(data) > LIMIT:
        raise ValueError('Слишком большой архив')
    with ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries) > 200 or sum(x.file_size for x in entries) > LIMIT:
            raise ValueError('Слишком большой комплект')
        names = set(archive.namelist())
        required = {MANUAL, 'QA/' + MANUAL, SKILL + 'SKILL.md', VERSION}
        refs = {n for n in names if re.fullmatch(SKILL + r'references/[a-z0-9-]+\.md', n)}
        supported = any(names == required | refs | {'QA/' + name for name in layout} for layout in LAYOUTS)
        if len(entries) != len(names) or not refs or not supported:
            raise ValueError('Неизвестный состав архива. Проверьте версию установщика.')
        files = {name: archive.read(name) for name in sorted(names)}
    number=version(files[VERSION].decode('ascii').strip())
    if (SUPERVISOR+'VERSION' in files)!=(number>=(3,1,0)):
        raise ValueError('Состав навыков не соответствует версии комплекта')
    if number>=(3,1,0) and (files[SUPERVISOR+'VERSION']!=files[VERSION] or
            not files[SUPERVISOR+'SKILL.md'].startswith(b'---\nname: qa-supervisor\n')):
        raise ValueError('Несогласованные версии или имя второго навыка')
    links = re.findall(r'\]\((references/[a-z0-9-]+\.md)\)', files[SKILL + 'SKILL.md'].decode('utf8'))
    if refs != {SKILL + name for name in links} or files[MANUAL] != files['QA/' + MANUAL]:
        raise ValueError('Несогласованные разделы навыка или инструкции')
    return files


def download(url, limit):
    with urlopen(url, timeout=45) as response:
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError('Превышен допустимый размер загрузки')
        return data


def fetch(archive=None, release=None):
    if archive:
        checksum = archive.with_name(archive.name + '.sha256').read_text('ascii')
        if archive.stat().st_size > LIMIT:
            raise ValueError('Слишком большой архив')
        data = archive.read_bytes()
    else:
        if release:
            version(release)
        route = 'download/v' + release if release else 'latest/download'
        url = f'{RELEASES}/{route}/{ARCHIVE}'
        checksum = download(url + '.sha256', 256).decode('ascii')
        data = download(url, LIMIT)
    if checksum.strip().split() != [digest(data), ARCHIVE]:
        raise ValueError('Контрольная сумма SHA-256 не совпадает')
    return data


def checked(path):
    for node in (path, *path.parents):
        if node.is_symlink() or (node.exists() and getattr(node.lstat(), 'st_file_attributes', 0) & 0x400):
            raise ValueError(f'Обнаружена ссылка — {node}')
    return path


def read(path):
    return path.read_bytes() if checked(path).exists() else None


def put(path, data):
    checked(path)
    if data is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(exist_ok=True, parents=True)
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def apply(changes):
    """Check the full workspace and profile before committing any changes."""
    pending = []
    for path, (expected, target) in changes.items():
        actual = read(path)
        if actual == target:
            continue
        if (digest(actual) if actual is not None else None) != expected:
            raise ValueError(f'Обнаружена локальная правка — {path}. Сравните файлы.')
        pending.append((path, actual, target))
    written = []
    try:
        for path, old, target in pending:
            if read(path) != old:
                raise ValueError(f'Файл изменился во время установки — {path}')
            put(path, target)
            written.append((path, old))
    except BaseException:
        for path, old in reversed(written):
            put(path, old)
        raise


def cached(cache, checksum):
    if not isinstance(checksum, str) or not re.fullmatch('[a-f0-9]{64}', checksum):
        raise ValueError('Некорректная запись в кэше версий')
    data = read(cache / (checksum + '.zip'))
    if not data or digest(data) != checksum:
        raise ValueError('Локальная копия релиза повреждена')
    return data


def profile_changes(home,old,new,*,legacy=False):
    """Check both skills together. Never remove a file outside the prior managed set."""
    changes={}
    for prefix in PROFILES:
        names=[n for n in sorted(old.keys()|new.keys()) if n.startswith(prefix)]
        if not names:
            continue
        folder=checked(home/'skills'/prefix.split('/')[1])
        meta=folder/'.qa-installed.json'
        raw=read(meta)
        saved=json.loads(raw) if raw is not None else {}
        if not isinstance(saved,dict):
            raise ValueError('Проверьте файл состояния навыка Codex')
        hashes={}
        for name in names:
            rel=name[len(prefix):]
            target=new.get(name)
            if target is not None:
                hashes[rel]=digest(target)
            prior=digest(old[name]) if name in old else saved.get(rel)
            if prior is None and legacy and (folder/rel).is_file():
                prior=LEGACY.get(name)
            changes[folder/rel]=(prior,target)
        changes[meta]=(digest(raw) if raw is not None else None,json.dumps(hashes,indent=2).encode('ascii') if hashes else None)
    return changes


def manage(command, workspace, archive=None, release=None):
    root = Path(os.path.abspath(workspace))
    cache = checked(root / 'QA/.qa-kit')
    home = Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex').absolute()
    profile = checked(home / 'skills/qa-acceptance')
    state_file = cache / 'state.json'
    raw = read(state_file)
    state = json.loads(raw) if raw is not None else {}
    if not isinstance(state, dict) or (raw is not None and not state.get('current')):
        raise ValueError('Проверьте файл состояния установки')
    current = state.get('current')
    previous = state.get('previous')
    old = unpack(cached(cache, current)) if current else {}
    if command == 'status':
        for label, path in [('Проект', root / VERSION), ('Профиль Codex', profile / 'VERSION'),
                            ('qa-supervisor',home/'skills/qa-supervisor/VERSION')]:
            print(label, (read(path) or b'-').decode('ascii').strip())
        print('Откат', state.get('previous_version') or '—')
        return
    if command != 'install' and not current:
        raise ValueError('Сначала выполните install для рабочей области')
    if command == 'rollback':
        if not previous:
            raise ValueError('Нет предыдущей версии для отката')
        data = cached(cache, previous)
    else:
        data = fetch(archive, release)
    new = unpack(data)
    number = new[VERSION].decode().strip()
    if release and number != release:
        raise ValueError('Версия архива отличается от выбранной')
    if old and command != 'rollback':
        before = old[VERSION].decode().strip()
        if version(number) < version(before):
            raise ValueError('Для возврата к предыдущей версии используйте rollback')
        if number == before and old != new:
            raise ValueError('Содержимое опубликованной версии изменилось')
    changes = profile_changes(home,old,new)
    for name in sorted(old.keys() | new.keys()):
        target = new.get(name)
        path = root / name
        expected = digest(old[name]) if name in old else None
        if not current and path.exists():
            expected = LEGACY.get(name)
            if name in UNPACKED_1_0 and digest(read(path)) == UNPACKED_1_0[name]:
                expected = UNPACKED_1_0[name]
        changes[path] = (expected, target)
    checksum = digest(data)
    if old != new:
        changes[cache / (checksum + '.zip')] = (None, data)
        record = {'current': checksum, 'previous': current,
                  'previous_version': old[VERSION].decode().strip() if old else None}
        changes[state_file] = (digest(raw) if raw is not None else None,
                               json.dumps(record, indent=2).encode('ascii'))
    apply(changes)
    print('QA Kit', number, '·', root / 'QA', '·', profile)


def main():
    parser = argparse.ArgumentParser(description='Управление QA Kit и навыком Codex')
    scripts = Path(__file__).resolve().parent
    default_root = scripts.parent.parent if scripts.name == 'scripts' and scripts.parent.name == 'QA' else None
    actions = parser.add_subparsers(dest='command', required=True)
    for command in ('install', 'update', 'rollback', 'status'):
        sub = actions.add_parser(command)
        sub.add_argument('--workspace', type=Path, required=command == 'install' or not default_root,
                         default=default_root,
                         help='Каталог, в котором находится или будет создана папка QA')
        if command in ('install', 'update'):
            source = sub.add_mutually_exclusive_group()
            source.add_argument('--archive', type=Path, help='Локальный QA-kit.zip с соседним файлом .sha256')
            source.add_argument('--release', help='Версия X.Y.Z, по умолчанию последний релиз GitHub')
    args = parser.parse_args()
    try:
        manage(args.command, args.workspace, getattr(args, 'archive', None), getattr(args, 'release', None))
    except (OSError, ValueError, BadZipFile, RuntimeError) as exc:
        parser.exit(1, f'QA Kit: {exc}\n')


if __name__ == '__main__':
    main()
