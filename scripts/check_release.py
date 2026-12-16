"""Validate repository contents and extract notes for the current release."""
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'QA/scripts'))
from kit import ARCHIVE, VERSION, unpack


def main():
    files = unpack((ROOT / 'QA' / ARCHIVE).read_bytes())
    number = files[VERSION].decode().strip()
    tracked = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).decode('utf8')
    allowed = {'.gitignore', '.gitattributes', 'README.md', 'CHANGELOG.md',
               'scripts/check_release.py', '.github/workflows/qa-kit.yml'}
    diff = set(tracked.rstrip('\0').split('\0')) ^ (allowed | set(files))
    if diff:
        raise SystemExit('Проверьте состав репозитория: ' + ', '.join(sorted(diff)))
    for name, body in files.items():
        if (ROOT / name).read_bytes() != body:
            raise SystemExit(f'Файл в архиве отличается от исходника: {name}')
    changelog = (ROOT / 'CHANGELOG.md').read_text('utf8')
    sections = re.split(r'(?m)^## ', changelog)[1:]
    if not sections or sections[0].splitlines()[0].split()[0] != number:
        raise SystemExit(f'Первая запись в CHANGELOG.md должна описывать {number}')
    notes = sections[0].partition('\n')[2].strip()
    if not notes:
        raise SystemExit('Заполните описание релиза')
    (ROOT/'QA/release-notes.md').write_text(notes + '\n', encoding='utf8')
    print(f'OK: v{number}, {len(files)} файлов в архиве, состав репозитория проверен')


if __name__ == '__main__':
    main()
