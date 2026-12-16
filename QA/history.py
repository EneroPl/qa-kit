"""Apply only requested observations to a freshly read server document."""
from datetime import datetime
import mdreport as md
import qa


def update(text, task, tag, entries, platforms=None):
    qa.need(isinstance(entries,list) and entries,'Нужны наблюдения по проверенным багам')
    header,sections = md.parse(text,task,tag)
    edits = {}
    seen = set()
    for item in entries:
        key,platform = item['bug'],item['platform']
        qa.need(key in sections and sections[key][0]=='Баг','Укажите ID основного бага этой задачи')
        qa.need((key,platform) not in seen,'Две записи об одной платформе одного бага')
        seen.add((key,platform))
        _,fields,index = sections[key]
        allowed = [v.strip() for v in fields.get('Платформы','').split(',') if v.strip()]
        if not allowed and fields.get('Проверка'):
            criterion = sections[fields['Проверка']][1]
            allowed = [p.strip().partition('=')[0] for p in criterion['Платформы'].split(',')]
        qa.need(platform in (allowed or qa.PLATFORMS) and (not platforms or platform in platforms),
                'Платформа вне охвата бага')
        qa.need(item['status'] in qa.STATUSES and item['note'].strip() and item['build'].strip(),
                'Укажите статус, сборку и наблюдение')
        now = datetime.now().astimezone().isoformat(timespec='seconds')
        timestamp = item.get('time',now)
        datetime.fromisoformat(timestamp.replace('Z','+00:00'))
        observation = '  Ретест · '+md.observation(dict(item,time=timestamp))
        edits.setdefault(index,[]).append(observation)
    lines = text.split('\n')
    for index in sorted(edits,reverse=True):
        pos = index+md.description_end(lines[index:])
        lines[pos:pos]=edits[index]
    result = '\n'.join(lines)
    md.parse(result,task,tag,int(header['Версия']))
    return result
