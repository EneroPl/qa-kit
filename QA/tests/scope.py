"""Scope, consent and platform adapters. Never open a real credential store."""
import ctypes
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
print('OK: HTTPS origin, Windows, macOS and Linux credential adapters with fakes, platform and task scope')
