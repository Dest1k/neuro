# SEEDPOLL38 · опрос после очистки серии

[Результат и решение](../../../../docs/gb202-seedpoll38-20261219.md). Только локальный CPU, два варианта ZEROSEED55 на [SEEDPATH37](../seedpath37). Из этого каталога `python3 -IBS summarize.py` и `python3 -IBS tradeoff.py` воспроизводят таблицы из [относительных интервалов](local.csv). Вход в нс, вывод в мкс. Каждая строка CSV описывает один переход. В сценарии repeat HOLD приходится только на второй. delta17 и delta32 означают 17-ю и 32-ю порядковые статистики из 48 парных разностей. Условное сопоставление разных сценариев в tradeoff.py описано в отчёте.

## Воспроизведение

Чистая отдельная копия d350e7ff8 с каталогом этого опыта, закреплёнными подмодулями и проверенной библиотекой [proof](../../../../cmake/Proof.cmake). При внешней сборке задать пути NEURO_PROOF_LIBRARY и NEURO_PROOF_BUILD_REPORT. Выбрать доступные ядра. Не запускать одновременно с другими измерениями. В корне этой копии выполнить один раз в новые каталоги.

```sh
set -eu
umask 077
p=tools/experiments/gb202/seedpoll38
b=build/seed38
git apply --check "$p/engine.patch"
git apply "$p/engine.patch"
cmake -S . -B "$b" -G 'Unix Makefiles' -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_PROJECT_neuro_INCLUDE="$PWD/$p/probe.cmake" \
  -DNEURO_BUILD_CPU_CHECKS=ON -DNEURO_ENABLE_CUDA=OFF -DNEURO_ENABLE_PROOF=ON \
  -DNEURO_COMPACT_WITNESS=OFF -DNEURO_BTENGINE57=OFF \
  -DNEURO_PIPE_WAKE=OFF -DNEURO_PIPE_RECHECK=OFF
cmake --build "$b" -j4 --target seedpoll38_off seedpoll38_on \
  neuro_mining_job_test neuro_compute_suspend_test neuro_miner_ledger_test \
  neuro_inference_gate_test neuro_miner_engine_test neuro_rollgate_test neuro_gb202_control_test
ctest --test-dir "$b" --output-on-failure -j2 \
  -R '^neuro_(compute_suspend|miner_ledger|inference_gate|miner_engine|rollgate|gb202_control|mining_job|drain_wire)$'
patch --batch --fuzz=0 --forward -s -o "$b/run38.py" "$p/../seedpath37/run.py" "$p/run.patch"
taskset -c 4-7 python3 -IBS "$b/run38.py" "$b" "$b/paired" --pairs 48
python3 -IBS "$p/capture.py" "$b/paired" > "$b/local.csv"
python3 -IBS "$p/reject.py" "$b/paired"
python3 -IBS "$p/summarize.py" "$b/local.csv"
python3 -IBS "$p/tradeoff.py" "$b/local.csv"
python3 -IBS "$p/plain.py" "$b"
git apply -R "$p/engine.patch"
```

[Общий патч](engine.patch) подключает синхронный вызов владельца допуска. Ссылка в before_zero действительна только на стеке evaluate_claimed. Нельзя сохранять её в очереди. [Вторая правка](poll.patch) добавляет одно место вызова в 55. [Расширение измерителя](probe.patch) различает три фазы и регистрирует отдельное чтение при повторном допуске. [Запуск](run.patch) использует только off и on. Старый вариант stock не собирается и не запускается. Обычная сборка проекта не подключает этот опыт.

[Проверка без измерителя](plain.py) отдельно собирает исходный 55 с poll.patch и исходным reset.inc. Она связывает его с двумя имеющимися тестами, проверяет символы и запускает их без обёрток линковщика. Для измерения этот вариант не используется. При ошибке сохранить захват, остановиться и снять только собственный engine.patch в отдельной копии. Рабочие журналы оставлять локально.

| Измеренная сборка | SHA-256 |
|---|---|
| off | ec32d405bd9efb9c814995b5552c67a19a5ab585ab926269eeab3d8f23ebabc0 |
| on | c632efa82c59333287a1fffa7fb3540ca92a97b0deea505252333b411fe2809e |
