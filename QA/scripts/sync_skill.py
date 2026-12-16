"""Bundle the readable handbook and update only managed Codex skill files."""
from pathlib import Path
import argparse
import json
import os
import re

from kit import digest, version

QA = Path(__file__).resolve().parent.parent
SKILL = QA / 'qa-acceptance'
ENTRY = 'SKILL.md'
OLD = 'df98b78190783478303d78dbb80ffbfd99f437c87118353f5acdeccd25e36fde'
MARK = '<!-- Generated from QA/qa-acceptance. Edit the modules. -->'


def linked(path):
    return path.is_symlink() or bool(getattr(path.lstat() if path.exists() else None,
                                                'st_file_attributes', 0) & 0x400)


def sources():
    main = (SKILL / ENTRY).read_text('utf8')
    if not main.startswith('---\nname: qa-acceptance\n'):
        raise ValueError('Проверьте имя навыка')
    refs = list(dict.fromkeys(re.findall(r'\]\((references/[a-z0-9-]+\.md)\)', main)))
    if not refs or set(refs) != {p.relative_to(SKILL).as_posix() for p in (SKILL/'references').glob('*.md')}:
        raise ValueError('Проверьте ссылки на разделы навыка')
    if any(linked(p) for p in (SKILL, SKILL/'references', SKILL/ENTRY, SKILL/'VERSION', *(SKILL/r for r in refs))):
        raise ValueError('Недопустимая ссылка в источниках навыка')
    modules = {rel: (SKILL / rel).read_bytes() for rel in [ENTRY, 'VERSION', *refs]}
    version(modules['VERSION'].decode('ascii').strip())
    return modules


def handbook(files):
    body = files[ENTRY].decode('utf8')
    body = re.sub(r'\[([^\]]+)\]\(references/[a-z0-9-]+\.md\)', r'«\1»', body)
    parts = [body.rstrip(), MARK]
    for rel, data in files.items():
        if rel.startswith('references/'):
            parts.append(re.sub(r'^# ', '## ', data.decode('utf8').strip()))
    return ('\n\n'.join(parts) + '\n').encode('utf8')


def put(target, data):
    if linked(target):
        raise ValueError(f'Ссылка вместо файла — {target}')
    if target.is_file() and target.read_bytes() == data:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + '.qa-tmp')
    with tmp.open('xb') as out:
        out.write(data)
    tmp.replace(target)


def install(files):
    home = Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex') / 'skills' / 'qa-acceptance'
    meta = home / '.qa-installed.json'
    if any(linked(p) for p in (home, home/'references', meta)):
        raise ValueError('Каталог установленного навыка содержит ссылку')
    saved = json.loads(meta.read_text('utf8')) if meta.is_file() else {ENTRY: OLD}
    # Preflight the complete set before replacing a single section.
    for rel, data in files.items():
        path = home / rel
        if linked(path) or (path.exists() and digest(path.read_bytes()) not in {saved.get(rel), digest(data)}):
            raise ValueError(f'Обнаружена отдельная правка {path}. Сравните версии.')
    for rel, data in files.items():
        if rel != ENTRY:
            put(home/rel, data)
    put(home/ENTRY, files[ENTRY])
    put(meta, json.dumps({rel: digest(blob) for rel, blob in files.items()}, indent=2).encode('ascii'))
    print(home / ENTRY)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--install', action='store_true')
    args = parser.parse_args()
    files = sources()
    body = handbook(files)
    local = QA / 'QA-шаблон.md'
    original = QA.parent / local.name
    for path in [local, original]:
        if path.exists() and digest(path.read_bytes()) != OLD and MARK.encode() not in path.read_bytes():
            raise ValueError(f'Сторонняя инструкция — {path}')
        put(path, body)
    if args.install:
        install(files)
    print('Разделов', len(files) - 2, '·', local)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from None
