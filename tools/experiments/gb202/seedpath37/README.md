# SEEDPATH37 · контролируемая смена серии на CPU

[Решение и таблицы](../../../../docs/gb202-seedpath37-20261219.md). Только локальная надстройка [ROLLCOST14](../rollcost14) для [ZEROSEED55](../zeroseed55). Штатный и изменённый адаптеры собираются в отдельные исполняемые файлы. Синтетический пул и вычислительный вызов, настоящие InferenceGate и MinerLedger. Связь между процессами с внешним сервером не требуется. GPU не используется.

## Чтение существующих результатов

В каталоге опыта `python3 -IBS summarize.py` печатает таблицу по [local.csv](local.csv), значения в мкс. Входные интервалы в нс. Раунды 0…23 основного и дополнительного блоков независимы. Внутри раунда пара определяется полями scenario и pair. Поле first показывает порядок. Суммарная строка first_last_ns заполнена один раз на процесс.

- continuous содержит 12 переходов, first и repeat получают HOLD на переходах 1 и 2. Дополнительный late получает HOLD на переходе 12. При анализе HOLD использовать только hold=1. Нули длительностей отсутствующих событий не входят в статистику.
- success равен 0 для штатной сборки, 1 после проверки сохранённого состояния, 2 после успешного импорта и сравнения корней. Учитывается сам факт прохождения ветви под блокировкой.
- gap_ns охватывает переход от конца вызова 63 до входа в следующий, to_dir_ns заканчивается у возврата синхронизации каталога. after_poll_ns начинается после проверки разрешения. При HOLD он также охватывает ожидание GRANT. replay_ns начинается при снятии барьера после очистки и заканчивается после установки штампа состояния.
- Отсчёт hold_* идёт от начала записи HOLD. wake — снятие барьера, read — фактическое чтение, seen — регистрация, ack — внутренняя метка NDRAIN2, capture — приём строки обработчиком потока вывода, received — получение контроллером, denied — возврат отказа допуска. cancel_sync и retry_sync охватывают синхронизацию файла и каталога соответствующей публикации. grant_next начинается перед записью GRANT.

## Новый изолированный запуск

Linux x86-64, GNU C/C++, CMake, patch, Python 3.10+, штатные закреплённые подмодули и проверенная библиотека Rust. В измерении использовалась уже собранная библиотека x86_64-unknown-linux-gnu release. CMake сверяет её с отчётом и конфигурацией. По умолчанию ожидаются пути из [Proof.cmake](../../../../cmake/Proof.cmake). В другой рабочей копии можно явно указать NEURO_PROOF_LIBRARY и NEURO_PROOF_BUILD_REPORT. При их отсутствии сначала выполнить штатную локальную сборку `CARGO_NET_OFFLINE=true python3 tools/build_pearl_proof.py` с подготовленным кешем.

Из корня отдельной копии bc6e087ff с патчем этого опыта, в новые каталоги и с доступными на машине CPU. Два запуска сценариев последовательны. Паузы и длительности чувствительны к файловой системе, виртуализации и соседней нагрузке.

```sh
set -eu
umask 077
p=tools/experiments/gb202/seedpath37
b=build/seed37
cmake -S . -B "$b" -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_PROJECT_neuro_INCLUDE="$PWD/$p/probe.cmake" \
  -DNEURO_BUILD_CPU_CHECKS=ON -DNEURO_ENABLE_CUDA=OFF \
  -DNEURO_ENABLE_PROOF=ON -DNEURO_COMPACT_WITNESS=OFF -DNEURO_PIPE_WAKE=OFF
cmake --build "$b" -j 4 --target seedpath37_stock seedpath37_seed \
  seedpath37_late_stock seedpath37_late_seed
taskset -c 4-7 python3 -IBS "$p/run.py" "$b" "$b/main" --pairs 24
taskset -c 4-7 python3 -IBS "$p/run.py" "$b" "$b/late" --late --pairs 24
python3 -IBS "$p/measure.py" "$b/main" > "$b/main.csv"
python3 -IBS "$p/measure.py" "$b/late" > "$b/late.csv"
python3 -IBS "$p/reject.py" "$b/main" "$b/late"
{ cat "$b/main.csv"; tail -n +2 "$b/late.csv"; } > "$b/results.csv"
python3 -IBS "$p/summarize.py" "$b/results.csv"
```

[Дополнительная правка](late.patch) меняет только выбор границы HOLD и метку отдельного блока. Не смешивать его записи до 12-й границы с основным continuous. Для проверки итоговой таблицы нужен полный набор из 24 пар каждого сценария. Сырые журналы содержат начальное состояние тестового задания, хранить их локально.

| Измеренный бинарник | SHA-256 |
|---|---|
| stock | fadd0873ff252929ebd6cacb21e5bb36558d09767da8ec587eab01009b444afb |
| seed | dc436cbeb3fc2c6596135207bd4ecfd27319fcb769e81b6be2d974ee52cbb581 |
| late_stock | 53f9154fb4351721ec609426e4d38cddf91827b66e78b1fb6bd7a52f78fb9a50 |
| late_seed | b66ff8e2e666af8762f97c69cf89c1469e7c6a0dcae65b579cf6965c441e400c |
