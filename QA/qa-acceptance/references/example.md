# Пример фактов

Для `inventory` использованы четыре исходных фрагмента из [сверки источников](plan-audit.md#первое-чтение). Значения `stamp` и `review` вычисляет клиент. Первый пример оставляет аудит открытым из-за недоступной истории и невозможности проверить отказ. Пример проверки при разработке показывает результат завершённой сверки.

Полный учебный объект есть в `QA/examples/desktop.json`. Здесь пользователь согласился на дополнительный прогон на подключённом планшете с Android 16. Один и тот же баг проявился там и в эмуляторе Android 17. Вариант для iOS нужен только для передачи шагов. Запуск на iOS не подтверждён.

```json
{
  "task": "901", "title":"Переименование проекта", "release": "800", "branch": "develop", "mode":"full",
  "handoff":{"ids":["C1"],"change":"Можно переименовать проект.","risk":"Может измениться цвет.",
             "preparation":"Создайте синий проект.","cleanup":"Удалите созданный тестовый проект."},
  "frontend":"demo 41", "backend":"demo API 2",
  "context": "При переименовании сохраняется исходный цвет.",
  "audit":{
    "inventory":{"T":{"kind":"task","count":1,"stamp":"1c011540d0055e37"},"S1":{"kind":"docs","count":1,"stamp":"de5851c984ec1593"},"M":{"kind":"design","count":1,"stamp":"a6183da26e448fe1"},"E":{"kind":"environment","count":1,"stamp":"4ac5b83511c2ba6a","hints":{"1":["Редактор"]}}},
    "links":{"T.1":"C1","S1.1":"C1","M.1":"C1","E.1":"C1"},
    "access":{"Редактор":{"source":"E","state":"allowed","evidence":"В учебной сессии редактор может менять название."}},
    "roleSources":{"E":["Редактор"]},
    "roles":{"Редактор":{"source":"E","case":"C1"}},
    "flows":{"Имя и цвет":{"source":"S1","role":"Редактор","case":"C1"}},
    "context":{"Смена проекта":{"source":"S1","authority":"requirement","exclude":"Форма одного проекта без переключения."}},
    "recovery":{"Отказ сохранения":{"source":"Учебный стенд","open":"Нет управления отказом."}},
    "history":{"unavailable":"Учебный пример без подключения."},
    "noTests":{"source":"Условия упражнения","authority":"user","exclude":"Заданы только ручные проверки."}
  },
  "plan":[{"id":"C1","source":"S1","role":"Редактор","precondition":"Проект синий","platforms":["a17","a16"],"expected":"Цвет синий."}],
  "checks": [{"id":"C1","role":"Редактор","precondition":"Проект синий","name":"Сохранение цвета","actions":["Смените имя","Заново откройте проект"],"expected":"Цвет синий.","cells":{
    "a17":{"status":"fail","detail":"В эмуляторе после открытия цвет серый."},
    "a16":{"status":"fail","detail":"На физическом планшете при повторном открытии цвет серый."}
  }}],
  "configurations": {
    "first":{"platform":"a17","deviceType":"phone","model":"Pixel 7","environment":"develop"},
    "second":{"platform":"a16","deviceType":"tablet","environment":"develop"}
  },
  "analogs":{"B1":{"source":"Форма проекта","open":"Другие места изменения проекта недоступны на учебном стенде."}},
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
  "mode":"full","release":"800",
  "audit":{
    "review":"1-688cdcaa0f1999f167b9ad6a",
    "inventory":{"T":{"kind":"task","count":1,"stamp":"1c011540d0055e37"},"S1":{"kind":"docs","count":1,"stamp":"de5851c984ec1593"},"M":{"kind":"design","count":1,"stamp":"a6183da26e448fe1"},"E":{"kind":"environment","count":1,"stamp":"4ac5b83511c2ba6a","hints":{"1":["Редактор"]}}},
    "links":{"T.1":"C1","S1.1":"C1","M.1":"C1","E.1":"C1"},
    "access":{"Редактор":{"source":"E","state":"allowed","evidence":"В учебной сессии редактор может менять название."}},
    "roleSources":{"E":["Редактор"]},
    "roles":{"Редактор":{"source":"E","case":"C1"}},
    "flows":{"Имя и цвет":{"source":"S1","role":"Редактор","case":"C1"}},
    "context":{"Переход между проектами":{"source":"S1","authority":"requirement","exclude":"В форме открыт один проект, смены объекта нет."}},
    "recovery":{"Повтор":{"source":"Условия учебной задачи","authority":"user","exclude":"Проверяется только успешный путь."}},
    "history":{"task":"901","release":"800","branch":"","runs":0,"open":[]},
    "noTests":{"source":"Учебный стенд","authority":"user","exclude":"Автотесты не входят в предоставленный пример."}
  },
  "plan":[{"id":"C1","source":"S1","role":"Редактор","precondition":"Проект синий","platforms":["pc"],"expected":"Цвет остаётся синим."}],
  "recap":{"note":"Исправление B1 проверено на ПК в сборке 42."},
  "analogs":{"B1":{"source":"Форма метки","component":"LabelEditor","handler":"rename","save":"Обновление цвета при переименовании","only":"Сверены поля метки и вызовы rename. В этой форме единственное поле имени."}},
  "checks":[{"id":"C1","role":"Редактор","precondition":"Проект синий","name":"Цвет после переименования","cells":{"pc":{"status":"pass","detail":"После повторного открытия цвет синий."}}}],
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
