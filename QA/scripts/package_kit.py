"""Build a reproducible, allowlisted archive and its SHA-256 file."""
import argparse
from io import BytesIO
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

from kit import ARCHIVE, FILES, MANUAL, SKILL, VERSION, checked, digest, unpack, version
from sync_skill import QA, sources, handbook, put


def contents():
    modules = sources()
    manual = handbook(modules)
    for path in (QA / MANUAL, QA.parent / MANUAL):
        if checked(path).read_bytes() != manual:
            raise ValueError('Сначала выполните python scripts/sync_skill.py')
    files = {MANUAL: manual, 'QA/' + MANUAL: manual}
    files.update({SKILL + rel: body for rel, body in modules.items()})
    files.update({'QA/' + rel: checked(QA / rel).read_bytes() for rel in FILES})
    return files


def pack(files):
    stream = BytesIO()
    with ZipFile(stream, 'w') as archive:
        for name, body in sorted(files.items()):
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, body, compress_type=ZIP_DEFLATED, compresslevel=7)
    return stream.getvalue()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--tag', help='Проверить имя тега перед публикацией')
    args = parser.parse_args()
    files = contents()
    number = files[VERSION].decode('ascii').strip()
    version(number)
    if args.tag is not None and args.tag != 'v' + number:
        parser.error(f'Для этой версии нужен тег v{number}')
    data = pack(files)
    if unpack(data) != files:
        raise ValueError('Ошибка проверки архива')
    put(QA / ARCHIVE, data)
    put(QA / (ARCHIVE + '.sha256'), f'{digest(data)}  {ARCHIVE}\n'.encode('ascii'))
    print(f'{ARCHIVE} · v{number} · {len(files)} файлов · SHA-256 {digest(data)}')


if __name__ == '__main__':
    main()
