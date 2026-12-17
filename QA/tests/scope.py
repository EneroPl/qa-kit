"""Scope, evidence and configuration checks without network or device access."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import diagnostics
import history
import mdreport as md
import qa


def reject(fn,*args):
    try:
        fn(*args)
    except qa.Problem:
        return
    raise AssertionError('Expected rejection')


with patch.object(diagnostics,'checkout_state',side_effect=AssertionError), \
     patch.object(diagnostics,'android_tools',side_effect=AssertionError):
    assert diagnostics.doctor(None,None)['planfix']=='отключён'
with patch.object(diagnostics.shutil,'which',return_value='git'), \
     patch.object(diagnostics.subprocess,'check_output',return_value='# branch.oid abc1234\n# branch.head develop\n? local') as git, \
     patch.object(Path,'exists',return_value=True):
    state=diagnostics.checkout_state(ROOT)
    assert git.call_count==1 and state['branch']=='develop' and state['sha']=='abc1234' and state['changedFiles']==1

for platform,expected in [('darwin','macOS'),('win32','Windows'),('linux','Linux'),('other','unknown')]:
    with patch.object(diagnostics,'sys',SimpleNamespace(platform=platform,version=sys.version)):
        assert diagnostics.doctor(None,None)['hostOS']==expected
        if platform=='darwin':
            args=SimpleNamespace(host='local',platforms='a14',ios='none')
            assert qa.ios_handoff(args)=={'needed':False}

assert qa.platform_scope('pc')==['pc'] and len(qa.platform_scope('all'))==4
assert qa.platform_scope('android,ios')==['android','ios']
reject(qa.platform_scope,'pc,pc')
reject(qa.platform_scope,'mboile')
report=json.loads((ROOT/'examples/desktop.json').read_text('utf8'))
normalized=md.report(report)
assert normalized['issues'][0]['platforms']==['pc','android']
assert normalized['checks'][0]['cells']['ios']['status']=='blocked'
reject(md.report,report,['pc'])
reject(md.report,dict(report,checks=[]))
reject(md.report,dict(report,questions=[dict(text='?',to='admin')]))
reject(md.report,dict(report,retests=[dict(bug='Q-01',platform='pc',status='Повторяется')]))
reject(md.report,dict(report,context='data:image/png;base64,not-data'))
reject(md.report,dict(report,issues=[dict(report['issues'][0],criterion='C-99')]))
reject(md.report,dict(report,issues=[dict(report['issues'][0],variants={'a14':{}})]))
assert md.report(dict(report,retests=[dict(bug='B-01',platform='pc',status='Повторяется',note='Серый')]))['retests']
for key in ('serial','IMEI','user','token','localPath','UDID'):
    assert key not in history.system({key:'private'})
assert history.system({})=={'platform':'unknown','deviceType':'unknown'}
page=SimpleNamespace(evaluate=lambda _:dict(width=1280,height=720,locale='ru-RU',cookie='ignored'))
assert history.web_system(page,'pc',deviceType='desktop')==dict(platform='pc',deviceType='desktop',
    locale='ru-RU',viewport=dict(width=1280,height=720))
properties={'ro.product.model':'Pixel 7','ro.build.version.release':'14'}
assert history.android_system(properties.__getitem__,build='123')==dict(platform='android',
    deviceType='unknown',model='Pixel 7',os='Android',osVersion='14',build='123')
reject(history.system,{'platform':'a14','osVersion':'16'})
reject(history.system,{'platform':'pc','viewport':{'width':0,'height':900}})
reject(history.system,{'platform':'pc','environment':'custom'})
reject(history.system,{'model':'C:/Users/private/file'})
reject(history.system,{'platform':'phone'})
a=dict(platform='a14',deviceType='phone',model='Pixel 7',environment='custom',branch='feature')
b=dict(platform='a16',deviceType='tablet',model='Tablet')
issue=dict(id='B1',title='Test',actual='Reset',observed=['one','two'],variants={'ios':{'steps':['Tap']}})
facts=dict(report,issues=[issue],configurations={'one':a,'two':b})
result=md.report(facts)['issues'][0]
assert result['platforms']==['android'] and len(result['systems'])==2
assert [s['osVersion'] for s in result['systems']]==['14','16']
assert not {'observed','configurations'} & set(result)
assert history.systems({'variants':{'ios':{}}},{})['systems']==[history.system({})]
document=dict(items=[dict(result,kind='bug'),dict(result,kind='design'),dict(kind='developer')])
assert history.select(document,{'osVersion':'16'})[0]['systems']==[result['systems'][1]]
assert not history.select(document,{'osVersion':'16','model':'Pixel 7'})
assert len(history.select(document,{}))==1

pc=dict(status='pass',detail='Вижу Б')
check=dict(id='C1',name='Имя',actions='Открыть повторно',expected='Б',cells={'pc':pc})
row=dict(id='C1',platforms=['pc'],expected='Б')
good=dict(task='901',frontend='demo 42',backend='API 2',verdict='ok',plan=[row],checks=[check])
assert md.coverage(good)['verdict']=='ok' and md.report(good)['checks']
reject(md.report,good,['pc','mobile'])
for change in (dict(frontend=''),dict(backend=''),dict(plan=[]),dict(plan=[row,row]),
               dict(plan=[row,dict(row,id='C2')]),dict(plan=[dict(row,expected='А')]),
               dict(checks=[check,check]),dict(issues=[dict(id='B1',title='Ошибка',actual='А')])):
    reject(md.report,dict(good,**change))
for status in ('fail','partial','blocked','unknown','note','skip','na','pass'):
    fact=deepcopy(good)
    fact['checks'][0]['cells']['pc']=dict(status=status,detail='Признак' if status!='pass' else '')
    assert md.coverage(fact)['verdict']==('fix' if status=='fail' else 'other')
    reject(md.report,fact)
both=deepcopy(good)
both['plan'][0].update(platforms=['pc','mobile'],na={'mobile':'Только ПК по требованию'})
both['checks'][0]['cells']['mobile']=dict(status='na',detail='Вне применимости')
assert md.coverage(both)['na']==1 and md.report(both)
both['plan'][0]['na']['pc']='Не применимо'
both['checks'][0]['cells']['pc']['status']='na'
reject(md.report,both)
fix=dict(status='Исправлен',platform='pc',bug='B',build='demo',note='Повторно Б')
reject(md.verify_fix,fix)
fix.update(conditionMet=True,expectedMet=True)
reject(md.verify_fix,dict(fix,unstable=True,attempts=1))
md.verify_fix(dict(fix,unstable=True,attempts=3))

server=qa.platform_scope('backend')
full=qa.platform_scope('pc,backend')
cell=dict(status='pass',method='api',detail='После PATCH отдельный GET вернул Б')
api=dict(id='S1',name='Запись',actions='PATCH и GET',cells={'backend':cell})
plan=dict(id='S1',expected='Сохранено Б',platforms=server)
data=dict(task='901',backend='demo API 2',verdict='ok',plan=[plan],checks=[api])
assert md.report(data,server)['checks'][0]['cells']['backend']['method']=='api'
for method in (None,'ui','mock','code'):
    bad=deepcopy(data)
    bad['checks'][0]['cells']['backend']['method']=method
    reject(md.report,bad,server)
reject(md.report,good,full)
both=dict(good,plan=[row,plan],checks=[check,api])
reject(md.report,both,full)
pc.update(method='e2e',detail='Сохранить → PATCH → GET → Б после перезагрузки')
assert md.coverage(both,full)['passed']==2 and md.report(both,full)
for part in (pc,cell):
    part.update(status='blocked')
    assert md.coverage(both,full)['verdict']=='other'
    reject(md.report,both,full)
    part.update(status='fail')
    assert md.coverage(both,full)['verdict']=='fix'
    part.update(status='pass')
print('OK: platform and acceptance scope, systems, two devices, no inferred iOS, questions excluded, fullstack')
