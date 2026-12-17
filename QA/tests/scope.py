"""Scope, consent and platform adapters. Never open a real credential store."""
import ctypes
from copy import deepcopy
from contextlib import redirect_stdout,redirect_stderr
import io
import os
import json
from pathlib import Path
import secrets
import sys
from types import SimpleNamespace
from unittest.mock import patch,Mock

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import qa
import hub
import history
import mdreport as md
import diagnostics


def reject(fn,*args):
    try:
        fn(*args)
    except qa.Problem as error:
        assert dummy not in str(error)
        return
    raise AssertionError('Expected rejection')


with patch.dict(os.environ,{},clear=True):
    assert hub.configured_url()=='https://48.102.180.57'
    os.environ['QA_HUB_URL']='https://example.invalid:8443/'
    assert hub.configured_url()=='https://example.invalid:8443'
dummy=secrets.token_urlsafe(35)
url='https://example.invalid:9443'
target='QA Hub Codex:'+url
for invalid in ('https://example.invalid/path','https://other@example.invalid','http://localhost','https://x#y','https://x?z'):
    reject(hub.origin,invalid)
# Verify explicit provider selection even when another keyring is configured.
for platform,module in [('darwin','keyring.backends.macOS'),('linux','keyring.backends.SecretService')]:
    store={}
    class Fake:
        def get_password(self,service,user):
            return store.get((service,user))
        def set_password(self,service,user,key):
            store[service,user]=key
    with patch.object(sys,'platform',platform),patch.dict(sys.modules,{module:SimpleNamespace(Keyring=Fake)}):
        capture=io.StringIO()
        with redirect_stdout(capture),redirect_stderr(capture):
            hub.keychain(target,dummy)
        assert dummy not in capture.getvalue() and store.get((target,'Codex'))==dummy
        assert hub.read_credential(url)==dummy
        reject(hub.read_credential,'https://example.invalid')
        reject(hub.read_credential,'https://other.invalid:9443')

# Windows reads an exact-size UTF-16LE blob, then frees the native allocation.
raw=dummy.encode('utf-16-le')
blob=ctypes.create_string_buffer(raw)
cred=hub.Credential(Type=1,TargetName=target,CredentialBlobSize=len(raw),
                    CredentialBlob=ctypes.cast(blob,ctypes.c_void_p))
api=Mock()
def read(name,kind,flags,out):
    assert name==target and kind==1 and flags==0
    ctypes.cast(out,ctypes.POINTER(ctypes.POINTER(hub.Credential)))[0]=ctypes.pointer(cred)
    return True
api.CredReadW.side_effect=read
def write(item,flags):
    c=ctypes.cast(item,ctypes.POINTER(hub.Credential)).contents
    assert c.Type==1 and c.TargetName==target and c.CredentialBlobSize==len(raw)
    assert ctypes.string_at(c.CredentialBlob,c.CredentialBlobSize)==raw
    return True
api.CredWriteW.side_effect=write
with patch.object(ctypes,'WinDLL',return_value=api,create=True):
    hub.windows_credential(target,dummy)
    assert hub.windows_credential(target)==dummy
    api.CredReadW.side_effect=None
    api.CredReadW.return_value=False
    with patch.object(ctypes,'get_last_error',return_value=1168,create=True):
        assert hub.windows_credential(target) is None
    with patch.object(ctypes,'get_last_error',return_value=5,create=True):
        reject(hub.windows_credential,target)
    api.CredReadW.side_effect=read
    cred.TargetName='different'
    reject(hub.windows_credential,target)
    assert api.CredFree.call_count==2

with patch.object(diagnostics,'checkout_state',side_effect=AssertionError), \
     patch.object(diagnostics,'android_tools',side_effect=AssertionError):
    assert diagnostics.doctor(None,None)['planfix']=='отключён'
scope=qa.platform_scope('pc')
assert scope==['pc'] and len(qa.platform_scope('all'))==4
reject(qa.platform_scope,'pc,pc')
diag=diagnostics.doctor(ROOT/'example-nonexistent',scope)
assert diag['planfix']=='отключён' and 'android' not in diag
data=json.loads((ROOT/'examples/desktop.json').read_text('utf8'))
data.update(title='Пример',date='2026-12-16')
tag='v2.10.0'
text=md.assemble(data,'901',tag,1,scope)
assert 'pc=pass' in text and 'mobile=' not in text
reject(md.parse,text,'902',tag)
reject(md.parse,text,'901',tag+'0')
data['checks'][0]['cells']['mobile']=dict(status='blocked')
reject(md.assemble,data,'901',tag,1,scope)
doc=md.assemble(data,'901',tag,1,['pc','mobile','a14'])
assert 'mobile=blocked' in doc and 'a14=unknown' in doc
data['checks'][0]['task']='902'
reject(md.assemble,data,'901',tag,1)

def backend_scope():
    server=qa.platform_scope('backend')
    full=qa.platform_scope('pc,backend')
    assert server==['backend'] and full==['pc','backend']
    assert 'backend' not in qa.platform_scope('all') and qa.platform_scope('auto') is None
    reject(qa.platform_scope,'backend,backend')
    cell=dict(status='pass',method='api',detail='После PATCH отдельный GET вернул Б')
    check=dict(id='S1',name='Запись',actions='PATCH и GET',cells={'backend':cell})
    row=dict(id='S1',expected='Сохранено Б',platforms=server)
    facts=dict(title='Правка',date='2026-12-17',backend='demo API 2',verdict='ok',plan=[row],checks=[check])
    assert md.coverage(facts)['verdict']=='ok'
    text=hub.inbox_body(dict(facts=facts),'901',tag,server)['text']
    assert 'backend=pass' in text and 'Frontend' not in text and cell['detail'] in text
    reject(md.assemble,facts,'901',tag,1,scope)
    reject(md.assemble,dict(facts,backend=''),'901',tag,1,server)
    for method in (None,'ui','mock','code'):
        bad=deepcopy(facts)
        bad['checks'][0]['cells']['backend']['method']=method
        assert md.coverage(bad,server)['verdict']=='other'
        reject(hub.inbox_body,dict(facts=bad),'901',tag,server)
    client=dict(id='UI',name='Имя',actions='Сохранить',cells={'pc':dict(status='pass',detail='Вижу Б')})
    uirow=dict(id='UI',expected='Вижу Б',platforms=['pc'])
    ui=dict(facts,frontend='demo 1',plan=[uirow],checks=[client])
    assert md.coverage(ui,scope)['verdict']=='ok' and md.coverage(ui,full)['verdict']=='other'
    both=dict(ui,plan=[uirow,row],checks=[client,check])
    reject(md.assemble,both,'901',tag,1,full)
    pc=client['cells']['pc']
    pc.update(method='e2e',detail='Сохранить → PATCH → GET → Б после перезагрузки')
    assert md.coverage(both,full)['passed']==2
    text=md.assemble(both,'901',tag,1,full)
    assert 'Сквозная проверка · '+pc['detail'] in text and 'API · '+cell['detail'] in text
    pc.update(status='blocked')
    assert md.coverage(both,full)['verdict']=='other'
    pc.update(status='fail')
    assert md.coverage(both,full)['verdict']=='fix'
    pc.update(status='pass')
    for i,p in enumerate(full):
        skipped=deepcopy(both)
        skipped['plan'][i]['na']={p:'Вне охвата'}
        skipped['checks'][i]['cells'][p]=dict(status='na',detail='Пропуск')
        assert md.coverage(skipped,full)['verdict']=='other'
    cell.update(status='blocked',detail='API недоступен')
    assert md.coverage(both,full)['verdict']=='other'
    reject(hub.inbox_body,dict(facts=both),'901',tag,full)
    cell.update(status='fail',detail='После PATCH отдельный GET вернул А')
    assert md.coverage(both,full)['verdict']=='fix'
    reject(md.assemble,both,'901',tag,1,full)
    bug=dict(id='B1',title='Имя не сохранено',criterion='S1',platforms=server,actual=cell['detail'])
    text=md.assemble(dict(both,verdict='fix',issues=[bug]),'901',tag,1,full)
    entry=dict(bug='B1',platform='backend',build='demo API 3',status='Повторяется',note=cell['detail'])
    entries=hub.observation_entries([entry],{'B1'},server)
    edited=history.update(text,'901',tag,entries,server)
    assert 'demo API 3' in edited and 'pc=pass' in edited and 'backend=fail' in edited
    reject(history.update,text,'901',tag,[dict(entry,platform='pc')],full)
    print('OK: backend and fullstack evidence, blocked scope, inbox and isolated retest')


backend_scope()


def gate():
    check=dict(id='C1',name='Значение',actions='Открыть повторно',expected='Б',
               cells={'pc':dict(status='pass',detail='Вижу Б')})
    row=dict(id='C1',platforms=['pc'],expected='Б')
    good=dict(title='Правка',date='2026-12-17',frontend='demo 42',backend='API 2',
              verdict='ok',plan=[row],checks=[check])
    def doc(facts,platforms=None):
        return md.assemble(facts,'901',tag,1,platforms)
    assert md.coverage(good)['verdict']=='ok' and 'pc=pass' in doc(good)
    reject(doc,good,['pc','mobile'])
    for change in (dict(frontend=''),dict(backend=''),dict(plan=[]),dict(plan=[row,row]),
                   dict(plan=[row,dict(row,id='C2')]),dict(plan=[dict(row,expected='А')]),
                   dict(checks=[check,check]),dict(issues=[dict(id='B1',criterion='C1')])):
        reject(doc,dict(good,**change))
    for status in ('fail','partial','blocked','unknown','note','skip','na','pass'):
        fact=deepcopy(good)
        fact['checks'][0]['cells']['pc']=dict(status=status,detail='Признак' if status!='pass' else '')
        assert md.coverage(fact)['verdict']==('fix' if status=='fail' else 'other')
        reject(doc,fact)
    wrong=dict(check,cells={'mboile':dict(status='pass')})
    reject(doc,dict(good,checks=[wrong],verdict='other'))
    for kind in ('technical','incidental'):
        issue={'id':'B1','title':'Другое','summary':'Вне задачи',kind:True}
        assert 'Вердикт: ok' in doc(dict(good,issues=[issue]))
        reject(doc,dict(good,issues=[dict(issue,platforms=['mboile'])],verdict='other'))
    both=deepcopy(good)
    both['plan'][0].update(platforms=['pc','mobile'],na={'mobile':'Только ПК по требованию'})
    both['checks'][0]['cells']['mobile']=dict(status='na',detail='Вне применимости')
    assert md.coverage(both)['na']==1 and 'mobile=na' in doc(both)
    only=deepcopy(both)
    only['plan'][0]['na']['pc']='Не применимо'
    only['checks'][0]['cells']['pc']['status']='na'
    reject(doc,only)

    both['checks'][0]['cells']['mobile']=dict(status='fail',detail='Вижу А')
    both['checks'].append(dict(check,id='C2',cells={'pc':dict(status='fail',detail='Ошибка C2')}))
    before=doc(dict(both,verdict='fix',date='2026-12-15',frontend='demo 41'))
    reject(md.merge,before,doc(good),'901',tag)
    partial=doc(dict(good,verdict='other'))
    combined=md.merge(before,partial,'901',tag)
    assert all(s in combined for s in ('mobile=fail','Вижу А','Ошибка C2','2026-12-15 · demo 41 · API 2'))
    assert md.merge(combined,partial,'901',tag)==combined
    reject(md.merge,before,partial.replace('Ожидание: Б','Ожидание: В'),'901',tag)
    wider=doc(dict(good,verdict='other',plan=[]),['pc','mobile'])
    assert 'mobile=fail' in md.merge(before,wider,'901',tag,checks=[check])
    issue=dict(status='Исправлен',platform='pc',bug='B',build='demo',note='Повторно Б')
    reject(hub.observation_entries,[issue],{'B'},None)
    issue.update(conditionMet=True,expectedMet=True)
    assert hub.observation_entries([issue],{'B'},None)[0].keys()=={'status','platform','bug','build','time','note'}
    reject(hub.observation_entries,[dict(issue,unstable=True,attempts=1)],{'B'},None)
    assert hub.observation_entries([dict(issue,unstable=True,attempts=3)],{'B'},None)

    # Confirm the exact publication path, with all transport replaced in memory.
    client=Mock(url='https://example.invalid')
    stamp='"previous"'
    card=dict(id='901',report=dict(id=1,task='901',release=tag,format='md',version=1,rev=1))
    client.post.return_value=dict(action='revision',version=1,rev=2,url='/reports/901/v1/r2')
    client.document.return_value=(before,{'ETag':stamp})
    def send(facts):
        return hub.publish(client,'901',tag,'87',dict(facts=facts,etag=stamp),platforms=['pc'])
    with patch.object(hub,'scope',return_value=('87',{'901':card},{})), \
         patch.object(hub,'emergency',side_effect=AssertionError):
        reject(send,good)
        client.post.assert_not_called()
        send(dict(good,verdict='other'))
        assert 'mobile=fail' in client.post.call_args.args[1] and 'Ошибка C2' in client.post.call_args.args[1]
        with_issue=dict(good,checks=[dict(check,cells={'pc':dict(status='fail',detail='Вижу А')})],
                        verdict='fix',issues=[dict(id='B',criterion='C1',title='Потеря',actual='А',platforms=['pc'])])
        client.document.return_value=(doc(with_issue),{'ETag':stamp})
        reject(send,good)
        reject(send,dict(good,retests=[dict(issue,expectedMet=False)]))
        assert client.post.call_count==1
        send(dict(good,retests=[issue]))
        accepted=client.post.call_args.args[1]
        assert 'Вердикт: ok' in accepted and 'Исправлен' in accepted and '## Баг B' in accepted
        assert client.post.call_args.args[2]=={'If-Match':stamp}


with patch.object(diagnostics.shutil,'which',return_value='git'), \
     patch.object(diagnostics.subprocess,'check_output',return_value='# branch.oid abc1234\n# branch.head develop\n? local') as git, \
     patch.object(Path,'exists',return_value=True):
    state=diagnostics.checkout_state(ROOT)
    assert git.call_count==1 and state['branch']=='develop' and state['sha']=='abc1234' and state['changedFiles']==1


for platform,expected in [('darwin','macOS'),('win32','Windows'),('linux','Linux'),('other','unknown')]:
    # Keep shutil.which on the real host while simulating diagnostics' OS detection.
    with patch.object(diagnostics,'sys',SimpleNamespace(platform=platform,version=sys.version)):
        assert diagnostics.doctor(None,None)['hostOS']==expected
        if platform=='darwin':
            args=SimpleNamespace(host='local',platforms='a14',ios='none')
            assert qa.ios_handoff(args)=={'needed':False}

gate()
print('OK: acceptance gate, previous observations by client, retest evidence')
print('OK: HTTPS origin, Windows, macOS and Linux credential adapters with fakes, platform and task scope')
