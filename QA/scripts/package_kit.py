"""Portable kit. Only explicitly listed source files enter the distribution."""
from zipfile import ZipFile, ZIP_DEFLATED
from sync_skill import QA, sources, handbook

files = [
    'qa.cmd', 'qa.py', 'build.py', 'compact.py', 'history.py', 'diagnostics.py',
    'requirements.txt', 'README.md', 'examples/content.json', 'examples/desktop.json',
    'templates/full.html', 'templates/bug.html', 'templates/report-tools.html', 'templates/theme.css',
    'templates/v11.css', 'templates/actions.js', 'templates/player.js', 'templates/v11.js',
    'templates/imported.js', 'templates/imported.css', 'templates/regression.html',
    'tests/cli.py', 'tests/template.cjs', 'tests/scope.py', 'scripts/sync_skill.py', 'scripts/package_kit.py'
]
modules = sources()
manual = handbook(modules)
if (QA / 'QA-шаблон.md').read_bytes() != manual:
    raise SystemExit('Сначала выполните python scripts/sync_skill.py')
contents = {'QA-шаблон.md': manual, 'QA/QA-шаблон.md': manual}
contents.update({'QA/qa-acceptance/' + rel: body for rel, body in modules.items()})
contents.update({'QA/' + rel: (QA / rel).read_bytes() for rel in files})
target = QA / 'QA-kit.zip'
tmp = target.with_suffix('.tmp')
with ZipFile(tmp, 'w', ZIP_DEFLATED, compresslevel=7) as z:
    for name, body in contents.items():
        z.writestr(name, body)
with ZipFile(tmp) as z:
    if z.testzip() or set(z.namelist()) != set(contents) or any(z.read(k) != v for k, v in contents.items()):
        raise ValueError('Ошибка проверки архива')
tmp.replace(target)
print(target, len(contents), 'файлов')
