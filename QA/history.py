"""QA Bot observations: structured configurations and read-only selection of bugs."""
import re

from qa import need

PLATFORMS = ('pc','mobile','android','ios','backend','unknown')
TYPES = ('desktop','phone','tablet','server','unknown')
FIELDS = ('model','os','osVersion','browser','browserVersion','appVersion','build',
          'environment','backendEnvironment','branch','locale')
ANDROID = {'a14':'14','a16':'16'}
SENSITIVE = re.compile(
    r'(?i)qa_[\w-]{32}\b|/open#|(?:^|\s)bearer\s+|(?:cookie|password|token|authorization|пароль)\s*[:=]|'
    r'[a-z]:[\\/]|/(?:home|users)/|data:[^\s,]*;base64,|\bbase64,|[\w.+-]+@[\w.-]+\.\w+')

def clean(value):
    need(isinstance(value,str) and not SENSITIVE.search(value),
         'Уберите из фактов ключи, контакты, личные пути, ссылки доступа и Base64.')
    return value.strip()


def platform(key):
    value='android' if key in ANDROID else key
    need(value in PLATFORMS,'Проверьте платформу воспроизведения.')
    return value


def system(source):
    """Only non-identifying, explicitly observed properties may enter a report."""
    need(isinstance(source,dict),'Для каждой конфигурации нужен объект.')
    key=source.get('platform') or 'unknown'
    kind=source.get('deviceType') or 'unknown'
    need(kind in TYPES,'Проверьте тип устройства.')
    result=dict(platform=platform(key),deviceType=kind)
    for field in FIELDS:
        value=source.get(field)
        if value is not None and value!='':
            value=clean(value)
            need(len(value)<=240 and '\n' not in value and '\r' not in value and '://' not in value,
                 'Проверьте системные поля.')
            if value:
                result[field]=value
    if key in ANDROID:
        version=result.setdefault('osVersion',ANDROID[key])
        need(version.split('.')[0]==ANDROID[key],'Версия Android расходится с платформой.')
    if result.get('environment')=='custom':
        need(result.get('branch'),'Для custom укажите ветку.')
    if source.get('viewport') is not None:
        size=source['viewport']
        need(result['platform'] in ('pc','mobile') and isinstance(size,dict)
             and all(type(size.get(k)) is int and size[k]>0 for k in ('width','height')),
             'Для веба укажите ширину и высоту окна в CSS-пикселях.')
        result['viewport']={k:size[k] for k in ('width','height')}
    return result


def web_system(page,platform,**known):
    """Read only CSS dimensions and language from the already selected Playwright page."""
    need(platform in ('pc','mobile'),'Для браузера укажите pc или mobile.')
    observed=page.evaluate('() => ({width: innerWidth, height: innerHeight, locale: navigator.language})')
    return system({**known,'platform':platform,'viewport':observed,'locale':observed.get('locale')})


def android_system(getprop,**known):
    """The caller supplies a reader bound to the tested device, never a serial number."""
    return system({**known,'platform':'android','os':'Android',
                   'model':getprop('ro.product.model'),'osVersion':getprop('ro.build.version.release')})


def systems(issue,configurations,scope=None):
    """Never infer a reproduction from the plan, variants or attachment labels."""
    declared=issue.get('platforms',[])
    records=issue.get('systems',[])
    refs=issue.get('observed',[])
    need(isinstance(declared,list) and isinstance(records,list) and isinstance(refs,list)
         and isinstance(configurations,dict) and all(isinstance(r,str) and r in configurations for r in refs),
         'Сверьте конфигурации воспроизведения.')
    rows=[]
    for record in records+[configurations[r] for r in refs]:
        row=system(record)
        if row not in rows:
            rows.append(row)
    for name in declared:
        key=platform(name)
        if not any(r['platform']==key and (name not in ANDROID or
                   r.get('osVersion','').split('.')[0]==ANDROID[name]) for r in rows):
            rows.append(system(dict(platform=name)))
    if not rows:
        rows=[system({})]
    need(len(rows)<=300,'Проверьте число конфигураций.')
    for row in rows:
        if scope and row['platform']!='unknown':
            allowed=row['platform'] in scope
            if row['platform']=='android':
                allowed |= any(ANDROID.get(p)==row.get('osVersion','').split('.')[0] for p in scope)
            need(allowed,'Конфигурация бага вне охвата прогона.')
    return dict(platforms=list(dict.fromkeys(r['platform'] for r in rows)),systems=rows)


def select(report,filters):
    """Apply the entire predicate to the same system. Questions never qualify."""
    need(isinstance(report,dict) and isinstance(report.get('items'),list)
         and set(filters)<=set(FIELDS)|{'platform','deviceType'},'Проверьте отчёт и фильтр.')
    result=[]
    for item in report['items']:
        if item.get('kind')!='bug':
            continue
        matches=[system(s) for s in item.get('systems',[])]
        matches=[s for s in matches if all(s.get(k)==v for k,v in filters.items())]
        if matches or not filters:
            row=dict(id=item['id'],title=clean(item['title']),systems=matches)
            for flag in ('foundDuringDevelopment','fixedDuringDevelopment'):
                if type(item.get(flag)) is bool:
                    row[flag]=item[flag]
            result.append(row)
    return result
