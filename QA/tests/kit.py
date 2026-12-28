"""Lifecycle tests with a disposable workspace, fake releases and Codex profile."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
from unittest.mock import patch

QA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(QA/'scripts'))
import kit
import package_kit


def fails(func, *args):
    try:
        func(*args)
    except ValueError:
        return
    raise AssertionError(f'Expected rejection from {func.__name__}')


def release(folder, body):
    folder.mkdir()
    path = folder / kit.ARCHIVE
    path.write_bytes(body)
    path.with_suffix('.zip.sha256').write_text(kit.digest(body) + '  ' + kit.ARCHIVE + '\n', 'ascii')
    return path


def cli(*args, script=QA/'scripts/kit.py', bad=False):
    proc = subprocess.run([sys.executable, script, *args], cwd=QA, capture_output=True,
                          text=True, encoding='utf8', timeout=30)
    assert (proc.returncode != 0) == bad and 'Traceback' not in proc.stderr, (proc.stdout, proc.stderr)
    return proc.stdout


def main(folder):
    root = folder / 'Учебный проект'
    home = folder / 'Codex'
    os.environ.update(CODEX_HOME=str(home), PYTHONUTF8='1')
    profile = home/'skills/qa-acceptance'
    files = package_kit.contents()
    number = files[kit.VERSION].decode().strip()
    binary = package_kit.pack(files)
    assert binary == package_kit.pack(dict(reversed(list(files.items()))))
    assert kit.unpack(binary) == files
    assert not any('LOCAL.md' in p or '/tasks/' in p or '/regression/' in p for p in files)
    for name in ('../escape', 'QA/tasks/private.json', 'QA/LOCAL.md', 'QA/Task-Cases-901.md','QA/QA-Journal-901.html',
                 'QA/qa-acceptance/references/../bad.md'):
        fails(kit.unpack, package_kit.pack({**files, name: b'unexpected'}))
    fails(kit.version, '01.2.0')
    cli('--tag', 'v0.0.0-invalid', script=QA/'scripts/package_kit.py', bad=True)
    first = release(folder/'first', binary)
    # An upgrade from the actual 2.x file layout must survive rollback.
    previous_files = {n:v for n,v in files.items() if n not in
                      {'QA/'+name for name in set(kit.FILES)-set(kit.FILES_2)}}
    previous_files[kit.VERSION] = b'2.9.0\n'
    old_archive = release(folder/'legacy',package_kit.pack(previous_files))
    prior_root = folder/'Upgrade'
    with patch.dict(os.environ,CODEX_HOME=str(folder/'upgrade-home')):
        cli('install','--workspace',prior_root,'--archive',old_archive)
        cli('install','--workspace',prior_root,'--archive',first)
        assert (prior_root/'QA/journal.py').is_file()
        cli('rollback','--workspace',prior_root)
        assert not (prior_root/'QA/journal.py').exists() and (prior_root/kit.VERSION).read_bytes()==b'2.9.0\n'
    future = '.'.join(map(str, (kit.version(number)[0] + 1, 0, 0)))
    updated = dict(files)
    updated[kit.VERSION] = (future + '\n').encode()
    fails(kit.unpack,package_kit.pack(updated))
    updated[kit.SUPERVISOR+'VERSION']=updated[kit.VERSION]
    updated['QA/README.md'] += b'\nUpdate\n'
    second = release(folder/'second', package_kit.pack(updated))
    with patch.object(kit, 'download', side_effect=[first.with_suffix('.zip.sha256').read_bytes(), binary]) as get:
        assert kit.fetch(release=number) == binary
        assert get.call_args.args[0].endswith(f'/download/v{number}/QA-kit.zip')
    with patch.object(kit, 'download', side_effect=[b'invalid', binary]):
        fails(kit.fetch)
    paths = ('QA/LOCAL.md', 'QA/.python-path', 'QA/.skill-version', 'QA/tasks/T/history.json',
             'QA/.qa-kit/hub-url', 'QA/.qa-kit/timing.sqlite3', 'QA/Отчёты/T/T-Report.md', 'QA/regression/hub/T/results.md',
             'QA/Отчёты/T/Report-v1.html', 'QA/regression/index.json', 'QA/archive/a', 'QA/tasks/T/evidence/a',
             'QA/Task-Cases-901.md','QA/QA-Journal-901.html')
    for name in paths:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'local')

    def verify(expected):
        for name, data in expected.items():
            assert (root / name).read_bytes() == data, name
            if name.startswith(kit.SKILL):
                assert (profile / name[len(kit.SKILL):]).read_bytes() == data
            if name.startswith(kit.SUPERVISOR):
                assert (profile.parent/'qa-supervisor'/name[len(kit.SUPERVISOR):]).read_bytes()==data
        assert all((root / name).read_bytes() == b'local' for name in paths)
        assert cli('--kit-version', script=root/'QA/qa.py').strip() == expected[kit.VERSION].decode().strip()

    argv = ['install', '--workspace', root, '--archive', first]
    cli(*argv)
    cli(*argv)
    verify(files)
    runner = root / 'QA/scripts/kit.py'
    cli('rollback', script=runner, bad=True)
    # Future releases may add a file. Only an installer that knows both layouts
    # may install it and remove it again when reverting to the previous release.
    extra = 'scripts/new_command.py'
    expanded = release(folder/'expanded', package_kit.pack({**updated, 'QA/'+extra: b'# example'}))
    fails(kit.manage, 'update', root, expanded)
    with patch.object(kit, 'LAYOUTS', (*kit.LAYOUTS, (*kit.FILES, extra))):
        kit.manage('update', root, expanded)
        assert (root/'QA'/extra).is_file()
        (root/'QA'/extra).write_bytes(b'custom')
        fails(kit.manage, 'rollback', root)
        assert (root/'QA'/extra).read_bytes() == b'custom'
        (root/'QA'/extra).write_bytes(b'# example')
        kit.manage('rollback', root)
        assert not (root/'QA'/extra).exists()
    verify(files)
    for path in (root/'QA/README.md', profile/'SKILL.md',profile.parent/'qa-supervisor/SKILL.md'):
        orig = path.read_bytes()
        path.write_bytes(b'custom')
        cli('update', '--archive', second, script=runner, bad=True)
        assert path.read_bytes() == b'custom' and (root / kit.VERSION).read_bytes() == files[kit.VERSION]
        path.write_bytes(orig)
        verify(files)

    # An exceptional write must leave all completed writes undone.
    real = kit.put
    def fail_once(path, data):
        if path == profile/'VERSION' and data == updated[kit.VERSION]:
            raise OSError('simulated write error')
        real(path, data)
    with patch.object(kit, 'put', side_effect=fail_once):
        try:
            kit.manage('update', root, second)
        except OSError as exc:
            assert 'simulated write error' in str(exc)
        else:
            raise AssertionError('Simulated failure was not exercised')
    verify(files)
    cli('update', '--archive', second, script=runner)
    cli('update', '--archive', second, script=runner)
    verify(updated)
    cli('update', '--archive', first, script=runner, bad=True)
    assert number in cli('status', script=runner)
    cli('rollback', script=runner)
    verify(files)
    cli('rollback', script=runner)
    verify(updated)
    local = root / 'QA/.qa-kit'
    previous = json.loads((local/'state.json').read_text('ascii'))['previous']
    (local / (previous + '.zip')).write_bytes(b'broken')
    cli('rollback', script=runner, bad=True)
    verify(updated)
    # Exercise the original installation route and its edit protection, in a separate profile.
    os.environ['CODEX_HOME'] = str(folder/'another-home')
    sync = root/'QA/scripts/sync_skill.py'
    cli('--install', script=sync)
    cli('--install', script=sync)
    entry = folder/'another-home/skills/qa-acceptance/SKILL.md'
    reviewer=entry.parent.parent/'qa-supervisor/SKILL.md'
    assert reviewer.read_bytes()==updated[kit.SUPERVISOR+'SKILL.md']
    reviewer.write_bytes(b'local supervisor')
    cli('--install',script=sync,bad=True)
    assert reviewer.read_bytes()==b'local supervisor'
    reviewer.write_bytes(updated[kit.SUPERVISOR+'SKILL.md'])
    entry.write_bytes(b'custom')
    cli('--install', script=sync, bad=True)
    assert entry.read_bytes() == b'custom'
    print('OK: release checks, install, idempotence, local edits, failure recovery, update, offline rollback, skill sync')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        # macOS may put the disposable workspace under /var, a link to /private/var.
        # Resolve only our fixture. Keep the installer's symlink checks intact.
        main(Path(tmp).resolve(strict=True))
