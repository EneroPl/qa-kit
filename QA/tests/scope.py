"""Scope, evidence and configuration checks without network or device access."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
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


def test_fix_diff():
    """Use a private repository. The client receives only the two selected commit IDs."""
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)
        env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        def git(*args):
            return subprocess.check_output(['git','-c','user.name=QA','-c','user.email=qa@example.invalid',
                '-c','commit.gpgSign=false','-c','core.hooksPath=disabled-hooks',*args],
                cwd=path,env=env,stderr=subprocess.DEVNULL,text=True).strip()
        def change(name,body):
            (path/name).write_text(body+'\n',encoding='utf8')
            git('add','--',name)
            git('commit','-qm','fixture')
            return git('rev-parse','HEAD')
        git('init','-q','-b','main')
        before=change('field.txt','old')
        git('checkout','-qb','patch')
        fix=change('field.txt','new')
        git('checkout','-q','main')
        other=change('other.txt','unrelated')
        git('merge','--no-ff','-qm','merge','patch')
        merged=git('rev-parse','HEAD')
        reverted=change('field.txt','old')
        (path/'field.txt').write_text('uncommitted',encoding='utf8')
        with patch.dict(os.environ,env,clear=True):
            old=diagnostics.fix_diff(path,fix[:10],before)
            assert old['inHistory'] is False and old['different']==1
            matched=diagnostics.fix_diff(path,fix,merged)
            assert matched['inHistory'] is True and matched['different']==0
            with patch.dict(os.environ,GIT_DIR=str(path/'unrelated')):
                assert diagnostics.fix_diff(path,fix,merged)==matched
            assert matched['paths']==[dict(path='field.txt',differs=False)]
            later=diagnostics.fix_diff(path,fix,reverted)
            assert later['inHistory'] and later['different']==1
            reject(diagnostics.fix_diff,path,merged,merged)
            assert diagnostics.fix_diff(path,merged,merged,other)['paths']==matched['paths']
            for bad in ['--help','HEAD','0'*40,fix+'^']:
                reject(diagnostics.fix_diff,path,bad,merged)
            reject(diagnostics.fix_diff,path,fix,merged,other)
            reject(diagnostics.fix_diff,path,before,fix)
            cli=subprocess.check_output([sys.executable,'-B',str(ROOT/'qa.py'),'fix-diff',
                    '--checkout',folder,'--fix',fix,'--tested',merged],cwd=path)
            assert json.loads(cli)==matched
            (path/'.git/shallow').write_text(merged+'\n',encoding='ascii')
            assert diagnostics.fix_diff(path,fix,merged)['inHistory'] is None
        assert (path/'field.txt').read_text(encoding='utf8')=='uncommitted'
    print('OK: local fix diff, unrelated build, merge parent, reverted files, shallow history and no working tree edits')


test_fix_diff()


with patch.object(diagnostics,'checkout_state',side_effect=AssertionError), \
     patch.object(diagnostics,'android_tools',side_effect=AssertionError):
    assert diagnostics.doctor(None,None)['planfix']=='отключён'

with patch.object(diagnostics.subprocess,'check_output',side_effect=AssertionError):
    assert diagnostics.doctor(None,['pc','backend'],devices=True)['deviceCandidates']=={}
    assert 'deviceCandidates' not in diagnostics.doctor(None,['mobile'])
adb=('List of devices attached\n'
     'emulator-5554 device product:example\n'
     'privateone unauthorized\nprivatetwo offline\n'
     '127.0.0.1:5555 device product:sdk_x86\n'
     'privateid device usb:1-2 product:example model:Example device:example\n')
with patch.object(diagnostics.shutil,'which',side_effect=lambda tool:tool), \
     patch.object(diagnostics.subprocess,'check_output',side_effect=[adb,'a'*40+'\n']) as call:
    scan=diagnostics.doctor(None,['mobile'],devices=True)
    assert scan['deviceCandidates']=={'android':1,'ios':1} and 'private' not in str(scan)
    assert [c.args[0] for c in call.call_args_list]==[['adb','devices','-l'],['idevice_id','-l']]
with patch.object(diagnostics.shutil,'which',return_value='adb'), \
     patch.object(diagnostics.subprocess,'check_output',side_effect=[adb.split('privateid')[0],OSError()]):
    assert diagnostics.device_candidates(['a17'])=={'android':0}
    assert diagnostics.device_candidates(['android'])=={'android':None}
with patch.object(diagnostics,'android_tool',return_value='adb'), \
     patch.object(diagnostics.subprocess,'check_output',return_value=(
         '127.0.0.1:5555 device\n192.0.2.7:5555 device model:Demo\n192.0.2.8:5555 offline\n')):
    assert diagnostics.device_candidates(['android'])=={'android':1}
with patch.object(diagnostics,'android_tool',return_value='adb'), \
     patch.object(diagnostics.subprocess,'check_output',return_value=adb) as call:
    scan=diagnostics.doctor(None,['a17'],devices=True)
    assert scan['android']['adb'] and scan['deviceCandidates']=={'android':1}
    assert 'privateid' not in str(scan)
    assert [c.args[0] for c in call.call_args_list]==[['adb','devices','-l']]
with patch.object(diagnostics,'sys',SimpleNamespace(platform='darwin')), \
     patch.object(diagnostics.shutil,'which',side_effect=lambda t:'xcrun' if t=='xcrun' else None), \
     patch.object(diagnostics.subprocess,'check_output',return_value=(
         '== Devices ==\nMac (00006000-0000000000000000)\n'
         'Phone (18.0) (00008030-0000000000000000)\n== Devices Offline ==\n'
         'Offline (18.0) (00008030-0000000000000000)\n== Simulators ==\n'
         'Phone Simulator (18.0) (00008030-0000000000000000)\n')):
    assert diagnostics.device_candidates(['ios'])=={'ios':1}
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

assert qa.platform_scope('pc')==['pc'] and qa.platform_scope('a17')==['a17']
assert qa.platform_scope('all')==['pc','mobile','a14','a16','a17']
assert qa.platform_scope('android,ios')==['android','ios']
reject(qa.platform_scope,'pc,pc')
reject(qa.platform_scope,'mboile')
report=json.loads((ROOT/'examples/desktop.json').read_text('utf8'))
normalized=md.report(report)
assert normalized['issues'][0]['platforms']==['pc','android']
assert normalized['checks'][0]['cells']['ios']['status']=='blocked'
assert normalized['questions']==report['questions']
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
reject(history.system,{'platform':'a17','osVersion':'16'})
assert history.system({'platform':'a17'})==dict(platform='android',deviceType='unknown',osVersion='17')
reject(history.system,{'platform':'pc','viewport':{'width':0,'height':900}})
reject(history.system,{'platform':'pc','environment':'custom'})
reject(history.system,{'model':'C:/Users/private/file'})
reject(history.system,{'platform':'phone'})
a=dict(platform='a14',deviceType='phone',model='Pixel 7',environment='custom',branch='feature')
b=dict(platform='a16',deviceType='tablet',model='Tablet')
issue=dict(id='B1',title='Test',actual='Reset',observed=['one','two'],variants={'ios':{'steps':['Tap']}})
facts=dict(report,issues=[issue],configurations={'one':a,'two':b})
reject(md.report,facts)  # Android 14/16 cannot explain failures on PC and Android 17.
result=md.report(dict(facts,issues=[issue,*report['issues']]))['issues'][0]
assert result['platforms']==['android'] and len(result['systems'])==2
assert [s['osVersion'] for s in result['systems']]==['14','16']
assert not {'observed','configurations'} & set(result)
assert history.systems({'variants':{'ios':{}}},{})['systems']==[history.system({})]
document=dict(items=[dict(result,kind='bug'),dict(result,kind='design'),dict(kind='developer')])
assert history.select(document,{'osVersion':'16'})[0]['systems']==[result['systems'][1]]
assert not history.select(document,{'osVersion':'16','model':'Pixel 7'})
assert len(history.select(document,{}))==1

pc=dict(status='pass',detail='Вижу Б')
check=dict(id='C1',role='Владелец',precondition='Открыто имя',name='Имя',actions='Открыть повторно',expected='Б',cells={'pc':pc})
row=dict(id='C1',source='S1',role='Владелец',precondition='Открыто имя',platforms=['pc'],expected='Б')
good=dict(task='901',release='800',frontend='demo 42',backend='API 2',verdict='ok',plan=[row],checks=[check])
assert md.coverage(good)['verdict']=='other'
reject(md.report,good)
examples=(ROOT/'qa-acceptance/references/example.md').read_text('utf8').split('```json')[1:]
sample,question,dev,focused=[json.loads(block.split('```')[0]) for block in examples]
audit=good['audit']=deepcopy(dev['audit'])
audit['roleSources']={'S1':['Владелец']}
audit['access']={'Владелец':dict(source='E',state='own',evidence='Открыта собственная запись.')}
audit['inventory'].update(diagnostics.source_scan({'E':dict(kind='environment',text='Владелец записи.')}))
audit['roles']={'Владелец':dict(case='C1',source='S1')}
audit['flows']={'Открытие':dict(role='Владелец',case='C1',source='S1')}
audit['review']=md.intake_stamp(audit,good['plan'])
assert md.coverage(good)['verdict']=='ok' and md.report(good)['checks']
assert md.publication(dev)['issues'][0]['fixedDuringDevelopment']
assert history.retest_plan(focused,['pc'])['targets'][0]['systemIndex']==1
assert md.publication(focused,['pc'])['retests'][0]['systemIndex']==1
reject(md.publication,focused)
# The lower-level projection must also understand older saved observations.
dev['retests'][0].pop('system')
assert md.coverage(sample)['verdict']=='fix' and md.report(sample)['recap']['decision'].startswith('Нужна доработка')
sent=md.report(sample,['a17','a16'])
assert [s['osVersion'] for s in sent['issues'][0]['systems']]==['17','16']
assert set(sent['checks'][0]['cells'])=={'android','a16'}
assert 'Android 17' in sent['checks'][0]['cells']['android']['detail']
assert 'a17' in sample['checks'][0]['cells']
reject(md.report,sample,['a17'])
mixed_os=deepcopy(sample)
mixed_os['checks'][0]['cells']['android']=dict(status='pass',detail='Физический телефон, Android 15')
mixed_os['plan'][0]['platforms'].append('android')
sent=md.report(mixed_os)
assert {p:c['status'] for p,c in sent['checks'][0]['cells'].items()}==dict(a17='fail',a16='fail',android='pass')
# An open question is separate from both a confirmed bug and a gap in a required check.
with_question=dict(good,questions=[question])
out=md.report(with_question)
assert out['questions']==[question] and not out['issues'] and not out['retests']
assert md.coverage(with_question)['verdict']=='ok' and out['recap']==md.report(good)['recap']
unresolved=dict(with_question,verdict='other',plan=[row,dict(id='C2',platforms=['pc'])],
    checks=[check,dict(id='C2',name='Обрыв связи при сохранении',cells={'pc':dict(
        status='unknown',detail='Ответ потерян. Способ подтверждения записи не определён.')})])
review=md.coverage(unresolved)
assert review['verdict']=='other' and review['passed']==1 and review['required']==2
assert not md.report(unresolved)['issues']
unfounded=dict(id='B1',criterion='C2',title='Запись',actual='Ответ не получен.',platforms=['pc'])
ambiguous=dict(unresolved,issues=[unfounded])
reject(md.publication,ambiguous)
reject(md.publication,dict(facts=ambiguous,journal=False))
previous=[dict(items=[dict(unfounded,kind='bug')])]
assert md.publication(ambiguous,sources=previous)['issues'][0]['id']=='B1'
reject(lambda:md.publication(dict(unresolved,issues=[dict(unfounded,id='B2')]),sources=previous))
reject(md.report,dict(unresolved,verdict='ok'))
reject(md.report,dict(unresolved,verdict='fix'))
for value in ('fail',{'status':'fail'}):
    simple=dict(good,checks=[dict(check,cells={'pc':value})])
    assert 'C1/pc' in md.coverage(simple)['gaps'][0]
    reject(md.report,simple)
for value in (None,{},[],{'status':'unverified'}):
    reject(md.coverage,dict(good,checks=[dict(check,cells={'pc':value})]))
scoped=dict(good,plan=[dict(row,role='Владелец',precondition='Черновик открыт')])
assert md.coverage(scoped)['passed']==0
reject(md.report,scoped)
scoped['checks']=[dict(check,role='Владелец',precondition='Черновик открыт')]
assert md.coverage(scoped)['verdict']=='other'
scoped['audit']=dict(audit,review=md.intake_stamp(audit,scoped['plan']))
assert md.coverage(scoped)['verdict']=='ok'
for kind in ('technical','incidental'):
    reject(md.report,dict(good,issues=[dict(id='B1',title='Текст',actual='А',**{kind:True})]))
for mode in ('bug','quick','regression'):
    short=dict(good,mode=mode)
    del short['audit']
    reject(md.report,short)
    del short['verdict']
    assert md.coverage(short)['verdict']!='ok'
    assert 'только в пределах прогона' in md.report(short)['recap']['decision']
    del short['plan']
    assert md.report(short)['checks']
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
both['audit']['review']=md.intake_stamp(both['audit'],both['plan'])
assert md.coverage(both)['na']==1 and md.report(both)
desktop_only=deepcopy(both)
desktop_only['plan'][0]['platforms'].append('a17')
desktop_only['checks'][0]['cells']['a17']=dict(status='na',detail='Обработчик подключён только в клиенте ПК')
assert md.coverage(desktop_only)['verdict']=='other'
desktop_only['plan'][0]['na']['a17']='Модуль импортируется только в настольном меню'
desktop_only['audit']['review']=md.intake_stamp(desktop_only['audit'],desktop_only['plan'])
assert md.coverage(desktop_only)['na']==2 and md.coverage(desktop_only)['verdict']=='ok'
desktop_only['checks'][0]['cells']['a17']=dict(status='blocked',detail='Нет доступа к сборке')
assert md.coverage(desktop_only)['verdict']=='other'
both['plan'][0]['na']['pc']='Не применимо'
both['checks'][0]['cells']['pc']['status']='na'
reject(md.report,both)
fix=dict(status='Исправлен',platform='pc',bug='B',build='demo',note='Повторно Б')
reject(md.verify_fix,fix)
fix.update(conditionMet=True,expectedMet=True)
reject(md.verify_fix,dict(fix,unstable=True,attempts=1))
reject(md.verify_fix,dict(fix,unstable=True,attempts=3))
md.verify_fix(dict(fix,unstable=True,attempts=3,occurrences=0))

# A feature test retains the failure, fixes and evidence even after a green run.
dev.update(verdict='ok')
original=deepcopy(dev)
checked=md.report(dev)
bug=checked['issues'][0]
assert bug['foundDuringDevelopment'] is True and bug['fixedDuringDevelopment'] is True
assert bug['actual']==dev['issues'][0]['actual'] and len(bug['attachments'])==2
assert dev==original and md.coverage(dev)['verdict']=='ok'
different_role=dict(dev,plan=[dict(dev['plan'][0],role='Владелец')],verdict='other')
assert not md.report(different_role)['issues'][0]['fixedDuringDevelopment']
assert 'исправлен при разработке' in md.fallback(checked,'offline')
assert history.select({'items':[dict(bug,kind='bug')]},{'platform':'pc'})[0]['fixedDuringDevelopment']
assert 'foundDuringDevelopment' not in normalized['issues'][0]
ordinary=deepcopy(dev)
del ordinary['featureDevelopment'],ordinary['verdict']
original_issue=ordinary['issues'][0]
del original_issue['foundDuringDevelopment'],original_issue['developmentFix']
original_issue['attachments']=original_issue['attachments'][:1]
sent=md.report(ordinary)
assert sent['retests'][0]['status']=='Исправлен'
assert sent['issues'][0]['attachments']==original_issue['attachments']
assert not {'foundDuringDevelopment','fixedDuringDevelopment'} & sent['issues'][0].keys()
assert md.coverage(ordinary)['verdict']=='ok' and 'принята' in sent['recap']['decision']
assert sent['retests'][0]['systemIndex']==0
verified=ordinary['retests'][0]
for status in ('Исправлен ','неизвестно',''):
    evidence=dict(ordinary,retests=[dict(bug='B1',platform='pc',status=status)])
    reject(md.report,evidence)
    reject(md.coverage,evidence)
assert md.report(dict(ordinary,retests=[dict(verified,status=' Исправлен ')]))['retests'][0]['status']=='Исправлен'
for index in (-1,1,False,'0'):
    reject(md.report,dict(ordinary,retests=[dict(verified,systemIndex=index)]))
dual=deepcopy(ordinary)
dual['issues'][0]['systems']=[dict(platform='pc',browser=b) for b in ('Chrome','Firefox')]
reject(md.report,dual)
dual['retests']=[dict(verified,systemIndex=0),dict(verified,status='Заблокирован',systemIndex=1)]
assert md.coverage(dual)['verdict']=='other'
swapped=deepcopy(dual)
for entry in swapped['retests']:
    entry['systemIndex']=1-entry['systemIndex']
assert md.report(dual)!=md.report(swapped)
dual['retests'].append(dict(verified,systemIndex=1))
assert md.coverage(dual)['verdict']=='ok' and len(md.report(dual)['retests'])==3
dual['retests'].append(dict(verified,systemIndex=0,status='Повторно открыт'))
assert md.coverage(dual)['verdict']=='other'
assert 'система 2' in md.fallback(md.report(dual),'offline')
reject(md.report,dict(dev,featureDevelopment=False))
reject(md.report,dict(dev,issues=[dict(dev['issues'][0],fixedDuringDevelopment=True)]))
reject(md.report,dict(dev,issues=[dict(dev['issues'][0],actual='')]))
reject(md.report,dict(dev,retests=[dict(dev['retests'][0],expectedMet=False)]))
reject(md.report,dict(dev,retests=[dict(dev['retests'][0],systemIndex=1)]))
retest=dev['retests'][0]
failure=dict(retest,status='Повторяется',note='Цвет снова серый')
for change in (dict(retests=[]),dict(issues=[dict(dev['issues'][0],developmentFix='')]),
               dict(retests=[retest,failure]),dict(retests=[dict(retest,status='Заблокирован')]),
               dict(retests=[dict(retest,status='Частично исправлен')]),
               dict(issues=[dict(dev['issues'][0],systems=[a, b])],retests=[])):
    pending=dict(dev,**change)
    assert md.coverage(pending)['verdict']=='other'
    reject(md.report,pending)
    assert not md.report(dict(pending,verdict='other'))['issues'][0]['fixedDuringDevelopment']
regressed=deepcopy(dev)
regressed['checks'][0]['cells']['pc']['status']='fail'
assert md.coverage(regressed)['verdict']=='fix'
reject(md.report,dict(regressed,verdict='fix'))  # The only observation still says fixed.
assert not md.report(dict(regressed,verdict='fix',retests=[failure]))['issues'][0]['fixedDuringDevelopment']
recovered=md.report(dict(dev,retests=[failure,retest]))
assert len(recovered['retests'])==2 and recovered['issues'][0]['fixedDuringDevelopment']
mixed=dict(dev,issues=[*dev['issues'],dict(id='B2',title='Другой',actual='Ошибка')])
reject(md.report,mixed)
multi=deepcopy(dev)
multi['issues'][0]['systems']=[a,b]
multi['checks'][0]['cells']={'a14':pc,'a16':pc}
multi['plan'][0]['platforms']=['a14','a16']
multi['audit']['review']=md.intake_stamp(multi['audit'],multi['plan'])
multi['retests']=[dict(retest,platform='a14')]
reject(md.report,multi)
multi['retests'].append(dict(retest,platform='a16'))
assert md.report(multi)['issues'][0]['fixedDuringDevelopment']
current=deepcopy(dev)
current['issues'][0]['systems']=[dict(a,platform='a17')]
current['checks'][0]['cells']={'a17':pc}
current['plan'][0]['platforms']=['a17']
current['audit']['review']=md.intake_stamp(current['audit'],current['plan'])
current['retests']=[dict(retest,platform='a17')]
verified=md.report(current,['a17'])
assert verified['issues'][0]['fixedDuringDevelopment']
entry=verified['retests'][0]
assert entry['systemIndex']==0 and entry['platform']=='android' and 'Android 17' in entry['note']
# Re-read the bot projection without the private input flags. Retain an old fix
# but still reject a new "fixed" observation without fresh evidence.
saved_bug=dict(verified['issues'][0],kind='bug',history=['Исправлен'],retests=verified['retests'])
saved_doc=dict(task='901',rid='800',frontend='demo 42',backend='API 2',branch='canary',
               date='2026-01-01T00:00:00Z',decision=verified['recap']['decision'],
               checks=verified['checks'],items=[saved_bug],retests=verified['retests'])
extra=dict(checks=[dict(id='C2',name='Ещё один случай',expected='Б',cells=dict(pc=pc))])
merged,retained,updates,changed=history.combine([saved_doc],extra,{})
assert changed and set(merged['checks'][0]['cells'])=={'a17'}
assert not history.incomplete([saved_doc],merged,dict(required=2,verdict='ok'),{})
restored=md.report(merged,retained=retained)
assert restored['retests']==verified['retests']
assert restored['issues'][0]['fixedDuringDevelopment']
assert restored['issues'][0]['summary']==verified['issues'][0]['summary']
reject(history.combine,[saved_doc],dict(extra,retests=[entry]),{})
reject(md.report,merged)
current['issues'][0]['systems']=[b]
reject(md.report,current)
current['issues'][0].pop('foundDuringDevelopment')
current['issues'][0].pop('developmentFix')
assert md.coverage(current)['verdict']=='other'
reject(md.report,current)
two=deepcopy(dev)
two['issues'][0]['systems'].append(dict(platform='pc',browser='Firefox'))
reject(md.report,two)
two['retests']=[dict(retest,systemIndex=i) for i in (0,1)]
assert md.report(two)['issues'][0]['fixedDuringDevelopment']
two['retests'].append(dict(failure,systemIndex=1))
reject(md.report,two)
assert 'fixedDuringDevelopment' not in md.report(dict(report,featureDevelopment=True))['issues'][0]
print('OK: scoped device discovery, development findings, verified fixes, history, multi-device reopen')

server=qa.platform_scope('backend')
full=qa.platform_scope('pc,backend')
cell=dict(status='pass',method='api',detail='После PATCH отдельный GET вернул Б')
api=dict(id='S1',name='Запись',role='Владелец',precondition='Открыто имя',actions='PATCH и GET',cells={'backend':cell})
plan=dict(row,id='S1',expected='Сохранено Б',platforms=server)
data=dict(task='901',release='800',backend='demo API 2',verdict='ok',plan=[plan],checks=[api],
          audit=json.loads(json.dumps(audit).replace('C1','S1')))
data['audit']['review']=md.intake_stamp(data['audit'],data['plan'])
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


def test_retest_scope():
    firefox=dict(platform='pc',deviceType='desktop',browser='Firefox',viewport={'width':1440,'height':800})
    mobile=dict(platform='mobile',deviceType='phone',browser='Chrome',viewport={'width':375,'height':800})
    bug=dict(id='B1',title='Имя пропадает',criterion='C1',actual='Пусто',systems=[firefox])
    fixed=dict(bug='B1',platform='pc',system=firefox,build='42',note='Имя осталось',status='Исправлен',
               conditionMet=True,expectedMet=True)
    cell=dict(status='pass',method='ui',detail='После сохранения видно имя')
    check=dict(id='C1',name='Имя',cells={'pc':cell})
    facts=dict(task='901',mode='bug',checks=[check],issues=[bug],retests=[fixed])
    assert md.publication(facts)['retests'][0]['systemIndex']==0
    reject(md.publication,dict(facts,issues=[dict(bug,unstable=True)]))
    reject(md.publication,dict(facts,plan=[dict(id='C1',role='Владелец',expected='Имя',platforms=['pc'])]))
    reject(md.publication,dict(facts,plan=[dict(id='C1',expected='Имя',platforms=['pc','mobile'])]))
    reject(md.publication,dict(facts,retests=[]))
    reject(md.publication,dict(facts,selectedBugs=['B2']))
    for status in ('blocked','fail','partial'):
        reject(md.publication,dict(facts,checks=[dict(check,cells={'pc':dict(cell,status=status)})]))
    reject(md.publication,dict(facts,retests=[dict(fixed,status='Повторяется')]))
    for edits in (dict(browser='Chrome'),dict(viewport={'width':1280,'height':800}),dict(platform='mobile')):
        reject(md.publication,dict(facts,retests=[dict(fixed,system=dict(firefox,**edits))]))
    for edits in (dict(attempts=1,occurrences=0),dict(attempts=5),dict(attempts=3,occurrences=1),
                  dict(attempts=2,occurrences=False)):
        reject(md.publication,dict(facts,retests=[dict(fixed,unstable=True,**edits)]))
    measured=dict(fixed,unstable=True,attempts=10,occurrences=0)
    out=md.publication(dict(facts,retests=[measured]))
    assert '0 из 10' in out['retests'][0]['note'] and out['issues'][0]['retestEvidence'][0]['attempts']==10
    saved=dict(task='901',rid='800',branch='develop',frontend='42',backend='api',retests=out['retests'],
               items=[dict(out['issues'][0],kind='bug')],checks=out['checks'])
    new,retained,_,_=history.combine([saved],dict(checks=[check]),{})
    restored=md.publication(new,retained=retained)
    assert restored['retests']==out['retests']
    assert restored['issues'][0]['retestEvidence']==out['issues'][0]['retestEvidence']
    reject(md.publication,dict(facts,retests=[dict(fixed,status='Повторяется'),measured]))
    phone=dict(bug,id='B2',criterion='C2',systems=[mobile],variants={'mobile':{'steps':['Коснуться']}})
    second=dict(check,id='C2',cells={'mobile':cell})
    more=dict(facts,mode='quick',issues=[bug,phone],checks=[check,second],selectedBugs=['B1','B2'],
              retests=[fixed,dict(fixed,platform='mobile',bug='B2',system=mobile)])
    targets=history.retest_plan(more)['targets']
    assert [(t['bug'],t['platform']) for t in targets]==[('B1','pc'),('B2','mobile')]
    assert len(md.publication(more)['retests'])==2
    both=dict(check,cells={'pc':cell,'mobile':cell})
    reject(md.publication,dict(more,checks=[both,second]),['pc','mobile'])
    mixed=dict(facts,issues=[dict(bug,systems=[mobile,firefox])])
    reject(md.publication,mixed)
    narrowed=md.publication(mixed,['pc'])
    assert narrowed['retests'][0]['systemIndex']==1 and len(narrowed['issues'][0]['systems'])==2
    dual=dict(facts,issues=[dict(bug,systems=[firefox,dict(firefox,browser='Chrome')])],
              retests=[dict(fixed,systemIndex=0),dict(fixed,systemIndex=1,status='Повторяется',
                       system=dict(firefox,browser='Chrome'),note='Пусто')],
              checks=[dict(check,cells={'pc':dict(cell,status='fail',detail='Firefox прошёл, Chrome пусто')})])
    assert len(md.publication(dual)['retests'])==2
    no_device=dict(issues=[dict(bug,systems=[],variants={'ios':{'steps':['Коснуться']}})])
    assert history.retest_plan(no_device)==dict(targets=[],clarify=['B1'])
    old=dict(facts,issues=[dict(bug,systems=[a])],checks=[dict(check,cells={'a17':cell})],
             retests=[dict(fixed,platform='a17',system={'platform':'a17'},status='Не проверен')])
    assert 'systemIndex' not in md.publication(old,['a17'])['retests'][0]
    reject(md.publication,dict(old,retests=[dict(old['retests'][0],status='Исправлен')]),['a17'])
    physical=dict(facts,issues=[dict(bug,systems=[dict(platform='android',osVersion='15')])],
                  checks=[dict(check,cells={'android':cell})],
                  retests=[dict(fixed,platform='android',system={'platform':'android','osVersion':'13'})])
    reject(md.publication,physical)
    linked=dict(facts,issues=[dict(bug,sourceCheck=dict(id='C1',role='Редактор'))])
    reject(md.publication,linked)
    assert md.publication(dict(linked,checks=[dict(check,role='Редактор')]))


test_retest_scope()
print('OK: retest per issue, original scope, configuration evidence, conflicting statuses and frequency')
for state in ('pass','fail'):
    diagnostic=dict(good,verdict='other',checks=[dict(check,cells={
        'pc':dict(status=state,method='component',detail='Только компонент')})])
    assert md.coverage(diagnostic)['verdict']=='other'
    assert md.publication(diagnostic)['checks'][0]['cells']['pc']['status']=='unknown'
partial=dict(good,mode='regression',plan=[row,dict(row,id='C2')])
del partial['audit']
del partial['verdict']
projected=md.publication(partial)
reject(md.publication,dict(partial,plan=[]))
reject(md.publication,dict(partial,plan=[dict(row,name='Другое название')]))
assert 'android' in md.publication(dict(partial,plan=[dict(row,platforms=['a17'])],
    checks=[dict(check,cells={'a17':pc})]))['checks'][0]['cells']
assert 'C2/pc' in projected['recap']['decision'] and 'остальные 1' in projected['recap']['decision']
assert projected['checks'][1]['cells']['pc']['status']=='unknown'
without_expectation=dict(good,plan=[dict(id='C1',platforms=['pc'])],
                         checks=[dict(check,cells={'pc':dict(status='fail',detail='Открылась форма')})])
assert md.coverage(without_expectation)['verdict']=='other'
reject(md.publication,dict(good,issues=[dict(id='B1',title='Сомнение',actual='Неясно',confirmed=False)]))

# Only the user-selected emulator. Reject unconfirmed versions without a fallback.
with patch.object(diagnostics,'android_tool',return_value='adb'), \
     patch.object(diagnostics.subprocess,'check_output',side_effect=[
         diagnostics.subprocess.TimeoutExpired('adb',1),b'\n17\n37\n',b'1\r\n17\r\n37\r\n',
         b'1\n16\n36\n',b'1\n17\n36\n',b'1\n16\n36\n']) as read, patch('time.sleep') as sleep:
    reject(diagnostics.android_ready,'phone','a17',10)
    reject(diagnostics.android_ready,'emulator-5554','a17',0)
    assert not read.called
    emulator='emulator-5554'
    assert diagnostics.android_ready(emulator,'a17',10)==dict(booted=True,android='17',api='37',polls=3)
    assert sleep.call_count==2
    reject(diagnostics.android_ready,emulator,'a17',10)
    reject(diagnostics.android_ready,emulator,'a17',10)
    assert diagnostics.android_ready(emulator,'a16',10)['api']=='36'
    assert all(c.args[0][:4]==['adb','-s',emulator,'shell'] for c in read.call_args_list)
with patch.object(diagnostics,'android_tool',return_value='adb'), \
     patch.object(diagnostics.subprocess,'check_output',return_value=b'0\n17\n37\n') as read, \
     patch('time.monotonic',side_effect=[0,0,1,1]), patch('time.sleep'):
    reject(diagnostics.android_ready,emulator,'a17',1)
    assert read.call_count==1
print('OK: isolated Android readiness, OS and API, bounded polling, no fallback')

def timing_checks(root):
    (root/'qa-acceptance').mkdir()
    (root/'qa-acceptance'/'VERSION').write_text('2.7.0','ascii')
    def event(ms,key,*actions,clients=None):
        with patch('time.perf_counter_ns',return_value=(1000+ms)*1_000_000):
            return diagnostics.timing(key,list(actions),clients,root=root)
    assert event(0,'recent')==[] and not (root/'.qa-kit').exists()
    reject(event,0,'start','unknown')
    first=event(0,'start','full')['run']
    second=event(0,'start','bug',clients='pc')['run']
    event(0,first,'pc')
    event(4000,first,'+tests')
    event(8000,first,'pc:done')
    reject(event,8001,first,'finish:done')
    reject(event,8001,first,'+tests')
    reject(event,8001,first,'tests:done','unexpected-text')
    assert event(8100,first,'show')['outcomes']['active']==1
    event(10000,first,'tests:done')
    reject(event,10000,first,'finish:done')
    result=event(10000,first,'finish:done',clients='pc,mobile')
    assert result['durationMs']==10000 and result['parallelMs']==4000
    assert result['stageMs']==dict(analysis=0,pc=8000,tests=6000)
    assert result['endedUtcMs']-result['startedUtcMs']==10000 and not result['unattributedMs']
    assert result['platforms']==['pc','mobile'] and result['version']=='2.7.0'
    reject(event,12000,first,'cleanup')
    saved=event(12000,first,'show')
    assert saved['spans'][-1]==dict(stage='tests',startMs=4000,endMs=10000,durationMs=6000,result='done')
    # Three parallel operations, two retries, a brief interruption and cleanup.
    event(50,second,'+user','+tool')
    event(100,second,'user:done','tool:done','boot','+emulator')
    event(200,second,'login')
    event(300,second,'scenarios','+retry')
    event(330,second,'retry:failed','+retry','+reconnect')
    event(350,second,'retry:done','reconnect:done','emulator:blocked','cleanup')
    result=event(400,second,'finish:blocked',clients='pc,a17')
    assert result['counts']['retry']==2 and result['stageMs']['retry']==50
    assert result['stageMs']['reconnect']==20 and result['stageMs']['user']==50
    assert result['parallelMs']==300 and result['outcomes']['blocked']==2
    assert result['mode']=='bug' and result['durationMs']==400 and not result['unattributedMs']
    assert event(15000,first,'show')==saved and len(event(0,'recent'))==2
    for mode in ('quick','supplement','regression'):
        key=event(0,'start',mode)['run']
        event(10,key,'+user')
        assert event(20,key,'finish:cancelled')['outcomes']=={'cancelled':2}
    assert b'unexpected-text' not in (root/'.qa-kit'/'timing.sqlite3').read_bytes()

with tempfile.TemporaryDirectory() as tmp:
    timing_checks(Path(tmp).resolve())
print('OK: timing, overlap, restart, concurrent runs, atomic errors, retries and no payloads')
