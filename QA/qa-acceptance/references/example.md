# Пример фактов

Полный учебный объект есть в `QA/examples/desktop.json`. Здесь один и тот же баг проявился на двух устройствах. Вариант для iOS нужен только для передачи шагов. Запуск на iOS не подтверждён.

```json
{
  "task": "901", "release": "800", "branch": "develop",
  "context": "При переименовании сохраняется исходный цвет.",
  "recap": {"decision":"Нужна доработка. После сохранения цвет сбрасывается."},
  "checks": [{"id":"C1","name":"Сохранение цвета","cells":{"a14":"fail","a16":"fail"}}],
  "configurations": {
    "first":{"platform":"a14","deviceType":"phone","model":"Pixel 7","environment":"develop"},
    "second":{"platform":"a16","deviceType":"tablet","environment":"develop"}
  },
  "issues": [{
    "id":"B1","criterion":"C1","title":"После смены имени пропадает выбранный цвет",
    "priority":"P2","severity":"Minor","environment":"Приложение Android на develop",
    "observed":["first","second"],"steps":["Переименовать синий проект","Открыть его снова"],
    "expected":"Цвет синий.","actual":"Цвет серый.",
    "variants":{"ios":{"steps":["Изменить название и вернуться жестом назад"]}}
  }],
  "questions":[{"id":"Q1","to":"developer","text":"Какие поля обновляет операция?","reason":"Меняется цвет проекта."}],
  "retests":[]
}
```

После преобразования у `B1` будут `platforms` со значением `["android"]` и два объекта `systems` с версиями ОС 14 и 16. Передавать одновременно словарь и те же объекты вручную не нужно.
