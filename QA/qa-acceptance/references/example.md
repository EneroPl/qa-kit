# Пример фактов

Полный учебный объект есть в `QA/examples/desktop.json`. Здесь пользователь согласился на дополнительный прогон на подключённом планшете с Android 16. Один и тот же баг проявился там и в эмуляторе Android 17. Вариант для iOS нужен только для передачи шагов. Запуск на iOS не подтверждён.

```json
{
  "task": "901", "title":"Переименование проекта", "release": "800", "branch": "develop", "mode":"full",
  "handoff":{"ids":["C1"],"change":"Можно переименовать проект.","risk":"Может измениться цвет.",
             "preparation":"Создайте синий проект.","cleanup":"Удалите созданный тестовый проект."},
  "frontend":"demo 41", "backend":"demo API 2",
  "context": "При переименовании сохраняется исходный цвет.",
  "plan":[{"id":"C1","platforms":["a17","a16"],"expected":"Цвет синий."}],
  "checks": [{"id":"C1","name":"Сохранение цвета","actions":["Смените имя","Заново откройте проект"],"expected":"Цвет синий.","cells":{
    "a17":{"status":"fail","detail":"В эмуляторе после открытия цвет серый."},
    "a16":{"status":"fail","detail":"На физическом планшете при повторном открытии цвет серый."}
  }}],
  "configurations": {
    "first":{"platform":"a17","deviceType":"phone","model":"Pixel 7","environment":"develop"},
    "second":{"platform":"a16","deviceType":"tablet","environment":"develop"}
  },
  "issues": [{
    "id":"B1","criterion":"C1","title":"После смены имени пропадает выбранный цвет",
    "priority":"P2","severity":"Minor","environment":"Приложение Android на develop",
    "observed":["first","second"],"steps":["Переименовать синий проект","Открыть его снова"],
    "expected":"Цвет синий.","actual":"Цвет серый.",
    "variants":{"ios":{"steps":["Изменить название и вернуться жестом назад"]}}
  }],
  "questions":[],
  "retests":[]
}
```

После преобразования у `B1` будут `platforms` со значением `["android"]` и два объекта `systems` с версиями ОС 17 и 16. Передавать одновременно словарь и те же объекты вручную не нужно. Правило сохранения цвета однозначно, уточнение по этому багу не требуется.

Пример отдельного вопроса разработчику, когда неизвестно, как установить результат операции после потери связи

```json
{"id":"Q1","to":"developer","text":"Как по API определить результат сохранения, если соединение оборвалось до получения ответа?","reason":"В контракте описан только успешный ответ. Без подтверждения результата нельзя отличить повтор отправки от создания второй записи."}
```

## Пример проверки при разработке фичи

Пользователь поручил реализовать переименование и в ходе разработки запустил проверку через `qa-acceptance`. В сборке 41 обнаружили сброс цвета, затем исправили и перепроверили. Пример объекта `facts` для отправки с двумя вложениями

```json
{
  "task":"901","featureDevelopment":true,"frontend":"demo 42","backend":"demo API 2",
  "mode":"full","plan":[{"id":"C1","platforms":["pc"],"expected":"Цвет остаётся синим."}],
  "recap":{"note":"Исправление B1 проверено на ПК в сборке 42."},
  "checks":[{"id":"C1","name":"Цвет после переименования","cells":{"pc":{"status":"pass","detail":"После повторного открытия цвет синий."}}}],
  "issues":[{
    "id":"B1","criterion":"C1","title":"При переименовании сбрасывается цвет",
    "foundDuringDevelopment":true,"developmentFix":"В запросе переименования сохранили выбранный цвет.",
    "systems":[{"platform":"pc","deviceType":"desktop","build":"41","environment":"develop"}],
    "environment":"ПК, develop, сборка 41","priority":"P2","severity":"Minor",
    "steps":["Переименовать синий проект","Открыть снова"],"expected":"Цвет синий.","actual":"Цвет серый.",
    "attachments":[{"file":"before.jpg","device":"pc","label":"До исправления · ПК · 41"},
                   {"file":"after.mp4","device":"pc","label":"После исправления · ПК · 42"}]
  }],
  "retests":[{"bug":"B1","platform":"pc","status":"Исправлен","system":{"platform":"pc","deviceType":"desktop","environment":"develop","build":"42"},"build":"42","note":"После переименования и открытия цвет синий.","conditionMet":true,"expectedMet":true}]
}
```

У `B1` оба признака будут истинны. Если повторную проверку не выполнили, `fixedDuringDevelopment` останется ложным.

## Точечный ретест только на ПК

Раньше ошибка была на ПК и в приложении. Пользователь попросил повторить только ПК. Вызови `retest-plan --platforms pc` с этими `issues` до запуска. После теста проверь `preflight --platforms pc` и используй то же ограничение при отправке. В примере десять валидных попыток, подробности прежнего прогона остаются в исходном отчёте.

```json
{
  "task":"901","release":"800","mode":"bug","selectedBugs":["B1"],
  "branch":"develop","frontend":"demo 42","backend":"demo API 2",
  "issues":[{"id":"B1","criterion":"C1","title":"При отпускании открывается ещё одна форма",
    "steps":["Перетащить встречу на час","Отпустить указатель"],
    "expected":"Изменено время одной встречи, форма создания закрыта.",
    "actual":"Открылась лишняя форма.",
    "systems":[{"platform":"android","deviceType":"phone","osVersion":"17"},
               {"platform":"pc","deviceType":"desktop","browser":"Firefox","viewport":{"width":1440,"height":900}}]}],
  "checks":[{"id":"C1","name":"Завершение переноса",
    "cells":{"pc":{"method":"ui","status":"pass","detail":"Лишней формы нет, после открытия время изменилось на час."}}}],
  "retests":[{"bug":"B1","platform":"pc","systemIndex":1,"build":"42","status":"Исправлен",
    "system":{"platform":"pc","deviceType":"desktop","browser":"Firefox","viewport":{"width":1440,"height":900}},
    "conditionMet":true,"expectedMet":true,"unstable":true,"attempts":10,"occurrences":0,
    "note":"После отпускания форма создания не появилась, новое время сохранилось."}]
}
```

Вывод относится к Firefox при 1440 × 900. Сохранение сведений об Android не означает новый прогон на телефоне.
