# CLAIMWAIT39 · обслуживание HOLD при публикации серии

[Отчёт](../../../../docs/gb202-claimwait39-20261219.md) · [парные наблюдения](local.csv). Достаточно запустить `python3 -IBS summarize.py` из этого каталога для воспроизведения сводной таблицы. Входные интервалы в нс, вывод в мкс. Δ — on минус off внутри пары. AB означает первым off, BA первым on. p90 выбирается по ближайшему верхнему рангу. Для slow всего 12 пар.

[Один экспериментальный патч движка](engine.patch) применяется в отдельной копии. [Правка ROLLCOST14](probe.patch) одинакова в двух сборках. Она сохраняет принудительную проверку после публикации, отмечает внутри обёртки claim только первую публикацию после 64 промахов и связывает с ней синхронизации файла и каталога. Определение потока внутри claim существенно, флаг из потока вычислений не переносится между потоками. На границе 63 → 0 отдельно проверяется принадлежность чтения и освобождения владельцу допуска. Прежних изменений 55, 38 и предварительной записи нет. Оба бинарника CPU, используются реальный локальный журнал и каналы, вычислительный вызов синтетический.

## Порядок воспроизведения

Из корня отдельной чистой копии 88010968be3cc5fa15a24ad299df4df9a24f212c с этим каталогом опыта и закреплёнными подмодулями. Требуются Linux x86-64, GNU C++ и проверенная библиотека по [Proof.cmake](../../../../cmake/Proof.cmake). Внешние пути можно передать как NEURO_PROOF_LIBRARY и NEURO_PROOF_BUILD_REPORT. Выбрать доступные ядра. Новые каталоги для каждой независимой серии. Остальные нагрузки во время измерения не запускать.

```bash
set -eu
umask 077
p=tools/experiments/gb202/claimwait39
test -z "$(git status --porcelain -- native)"
git apply --check "$p/engine.patch"
for mode in off on
do
  b=build/$mode
  test ! -e "$b"
  if test "$mode" = on
  then
    git apply "$p/engine.patch"
  fi
  cmake -S . -B "$b" -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_PROJECT_neuro_INCLUDE="$PWD/$p/probe.cmake" \
    -DNEURO_BUILD_CPU_CHECKS=ON -DNEURO_ENABLE_CUDA=OFF \
    -DNEURO_ENABLE_PROOF=ON -DNEURO_TEST_PROOF_DRAIN=ON \
    -DNEURO_COMPACT_WITNESS=OFF -DNEURO_BTENGINE57=OFF \
    -DNEURO_PIPE_WAKE=OFF -DNEURO_PIPE_RECHECK=OFF
  tests='compute_suspend|miner_ledger|inference_gate|miner_engine|gb202_control|mining_job|drain_wire|proof_drain'
  extra=''
  if test "$mode" = off
  then
    tests="$tests|rollgate"
    extra=neuro_rollgate_test
  fi
  cmake --build "$b" -j5 --target gap_engine neuro_compute_suspend_test \
    neuro_miner_ledger_test neuro_inference_gate_test neuro_miner_engine_test $extra \
    neuro_gb202_control_test neuro_mining_job_test neuro_proof_drain_test
  ctest --test-dir "$b" -R "^neuro_($tests)$" --output-on-failure -j2
  cmake --build "$b" -j4 --target claimwait39
done
cmp build/off/claimwait39.cpp build/on/claimwait39.cpp
cmp build/off/CMakeFiles/claimwait39.dir/claimwait39.cpp.o build/on/CMakeFiles/claimwait39.dir/claimwait39.cpp.o
taskset -c 4-7 python3 -IBS "$p/run.py" build build/checks --checks
python3 -IBS "$p/capture.py" build/checks
taskset -c 4-7 python3 -IBS "$p/run.py" build build/paired
python3 -IBS "$p/capture.py" build/paired > build/relative.csv
python3 -IBS "$p/reject.py" build/paired build/checks
python3 -IBS "$p/summarize.py" build/relative.csv
git apply -R "$p/engine.patch"
```

Не пересобирать off после применения патча движка. Если работа прервана, сохранить данные и проверить применимость обратного патча к своим изменениям. Не запускать повторно прерванные пары. Сценарий init создаёт исходный журнал на раунд вне сравнения. Проверки с ошибками идут отдельным блоком только для кандидата. Старый neuro_rollgate требует синхронного claim на потоке владельца и получения ACK после fsync каталога. Его исходные ожидания проверены на off и оставлены в проекте. Сценарии кандидата и отличие семантики описаны в отчёте.

| Измеренная сборка | SHA-256 |
|---|---|
| off | e4553ba906ff6fe3e2fd1028dafd78f19b33993a8e05d91f2962400233e1dc1f |
| on | a0dfa728dbdb213a53041758d9a01ab5dacdcd2c51e74b92fc257690ac0f42ed |

Приватные файлы в checks и paired содержат синтетические журналы и абсолютные отметки времени. Для публикации предназначены только относительные значения local.csv.
