from qa import *
from base64 import b64decode
import binascii
def validate(d,entry):
 need(isinstance(entry,dict) and entry['bug'] in {i['id'] for i in d['issues']},'Баг не из этой задачи')
 need(entry['status'] in STATUSES and entry['platform'] in d['platforms'],'Статус или устройство не поддерживается')
 need(all(isinstance(entry.get(k),str) for k in ['uid','build','time','note']),'Неполная запись')
 code(entry['uid']);dt.datetime.fromisoformat(entry['time'].replace('Z','+00:00'))
 need(entry['build'].strip() and len(entry['build'])<=150 and len(entry['note'])<=6000,'Проверьте сборку и примечание')
 need(len(entry.get('proof',[]))<=6,'Прикрепите до шести файлов')
 for proof in entry.get('proof',[]):
  typ,payload=proof['src'].split(',',1)
  magic={'data:image/png;base64':b'\x89PNG\r\n\x1a\n','data:image/jpeg;base64':b'\xff\xd8\xff','data:video/mp4;base64':b'ftyp'}
  need(typ in magic and len(payload)<45000000,'Недопустимое вложение')
  raw=b64decode(payload,validate=True);need(magic[typ] in raw[:12],'Ошибка формата')
def merge(d,payload):
 need(payload.get('schema')=='yg-retest-1' and payload['task']==d['task'],'Задача или формат не совпадает')
 prev={e['uid']:e for e in d['retests']}
 for record in payload['entries']:
  validate(d,record)
  if record['uid'] in prev:need(record==prev[record['uid']],'Обнаружен конфликт записи')
  else:prev[record['uid']]=record
 d['retests']=sorted(prev.values(),key=lambda r:r['time'])
 print('Всего записей ретеста',len(d['retests']))
