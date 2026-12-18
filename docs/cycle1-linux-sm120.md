# Цикл 1. Проверка Linux-сборки SM120 до передачи GPU

18 декабря 2026 года. Исходный срез `c5f35f78398722d74835479b75bac818553f6c62`.
В следующем срезе `59b814e` изменились документация и тест границ приёмника.
Исходники майнера и измерительные скрипты совпадают. Серверный хешрейт,
принятую пулом работу, время уступки GPU и влияние на инференс этот этап
не измеряет.

## Что удалось проверить

| Проверка | Наблюдение |
|---|---|
| Новый каталог CMake, Release, CUDA и proof включены | 29 из 29 локальных тестов, включая TLS и проверки хостовой части CUDA |
| Независимый проверяющий PlainProof | 6 доказательств, 6 ожидаемых приёмов и 60 ожидаемых отказов |
| TCP replay в режиме CPU через CUDA-сборку клиента | 19 из 19 сценариев, проверены 23 представленных доказательства |
| Упакованный майнер в режиме CPU, профиль 1024 × 1024 | Два локальных ACK, два разных корня A, затем независимая проверка обоих доказательств |
| Загрузчик и библиотеки Ubuntu 24.04 для x86-64 | Все 9 ELF разрешили зависимости внутри целевого дерева. Верхние требования GLIBC 2.38 и GLIBCXX 3.4.32 |
| Прямой вызов через целевой загрузчик без GPU | `neuro_fullk_probe --host-validation` прошёл 22 проверки, `neuro_pearl_probe --host-only` прошёл 3 случая, 0 запусков GPU |
| Код устройства | Во всех 7 CUDA-программах найдены образы SM120, в самом майнере 4. Ссылка на `cudart_static`, без динамической зависимости от CUDA runtime |

Майнеру нужны GLIBC 2.38, GLIBCXX 3.4.30, libssl.so.3 и libcrypto.so.3.
Доступные на целевой ВМ границы по отчёту оператора составляют 2.39 и 3.4.33.
Это проверка совместимости зависимостей. Реальную работу драйвера с кодом
устройства можно подтвердить только после передачи GPU.

| Артефакт этого среза | SHA-256 |
|---|---|
| neuro_miner | `ef5c7ddaecd6c14ce4a010169d761cd7eb58680ed315bad6463efc31e1f95a95` |
| libcp_proof_ffi.a | `ec83365439f9e08a39e0af9d3e322833836a2ff46b3c411a92eabe388754faed` |
| pearl-proof-check | `bc0fa4bdfbc5b0d811831c011547db01a90dc3426b4c03604dc8158af91e8452` |
| Манифест 29 файлов первого комплекта | `f22fccdfd02b0bdddd7b971b9d348ecca755ceb6fdc7db75e126242ad9ad651b` |
| Приватный архив первого комплекта | `2dc147027eb5f77d9cb662df096a0791015ead8f34e12546dc108e36ecaa3c11` |

## Как повторить проверку

Взять зафиксированные подмодули и полное дерево исходников, включая
`requirements-fixtures.txt`. Сокращённому архиву компиляции не хватило этого
файла для replay, его взяли по тому же коммиту. Скриптам проверки нужен
также настоящий `artifacts/proof-build.json` от использованных Rust-артефактов.
Здесь подключены ранее собранные библиотека и независимый проверяющий по
совпадающим SHA, конфигурации и отчёту v2. Повторной сборки Rust в этом
опыте не было. Для нового дерева следовать [рецепту proof](proof.md#build-and-reproduce).

Использованы CMake 4.2.3, GCC/G++ 13.2 и отдельное дерево Ubuntu 24.04
с glibc 2.39, заголовками OpenSSL 3.0.13 и CUDA 13.0.88. Подписи индексов
и SHA-256 пакетов проверены до распаковки. Для воспроизведения задать
`SYSROOT` как абсолютный путь к такому дереву, а `CC` и `CXX` как пути к
обёрткам gcc и g++ 13, передающим `--sysroot="$SYSROOT"` перед аргументами.
В нём должны разрешаться ссылки lib и lib64. Сборка не требует GPU.
В новом рабочем дереве с уже проверенной сборкой proof выполнить

```sh
set -eu
export CUDA_VISIBLE_DEVICES="" RAYON_NUM_THREADS=2
nv="$SYSROOT/usr/local/cuda-13.0"
lib="$SYSROOT/usr/lib/x86_64-linux-gnu"
export PATH="$nv/bin:$PATH"
b=build/cycle1-sm120
ref=build/proof-target/x86_64-unknown-linux-gnu/release/pearl-proof-check
cmake -S . -B "$b" -DCMAKE_BUILD_TYPE=Release -DCMAKE_SKIP_RPATH=ON \
  -DCMAKE_C_COMPILER="$CC" -DCMAKE_CXX_COMPILER="$CXX" \
  -DCMAKE_CUDA_HOST_COMPILER="$CXX" -DCMAKE_CUDA_COMPILER="$nv/bin/nvcc" \
  -DCMAKE_CUDA_ARCHITECTURES=120-real -DCMAKE_CUDA_RUNTIME_LIBRARY=Static \
  -DNEURO_BUILD_CPU_CHECKS=ON -DNEURO_ENABLE_CUDA=ON -DNEURO_ENABLE_PROOF=ON \
  -DOPENSSL_ROOT_DIR="$SYSROOT/usr" -DOPENSSL_INCLUDE_DIR="$SYSROOT/usr/include" \
  -DOPENSSL_SSL_LIBRARY="$lib/libssl.so" -DOPENSSL_CRYPTO_LIBRARY="$lib/libcrypto.so"
cmake --build "$b" --parallel 5
ctest --test-dir "$b" -j2 --timeout 90 --output-on-failure
python3 tools/check_pearl_proofs.py --native "$b/neuro_pearl_proof" --reference "$ref"
python3 tools/replay_pool.py --backend cpu --native "$b/neuro_pool_replay_client_cuda" --reference "$ref"
python3 -IB tools/test_miner_loopback.py --backend cpu --miner "$b/neuro_miner" --reference "$ref"
cp "$ref" "$b/pearl-proof-check"
python3 -IB tests/test_check_sm120_kit.py
python3 -IB tools/check_sm120_kit.py --bin "$b" --sysroot "$SYSROOT"
```

[Проверка ELF](../tools/check_sm120_kit.py) предназначена для доверенной
локальной сборки. Она вызывает readelf, cuobjdump и целевой загрузчик с
`--inhibit-cache --list`. Проверяются список зависимостей, версии символов,
отсутствие встроенных путей библиотек, наличие TLS в майнере и архитектура
перечисленных cubin. Сохранить полученные хеши для каждого нового кандидата.
Пересборка в другом каталоге может изменить байты файлов.

Для первого аппаратного контроля после допуска вести раздельные каталоги
по физическим картам, проверять соответствие индекса CUDA и карты. Для двух
попыток 1024 × 1024 ожидаются 16 384 тайла на CUDA. Пара синтетических ACK
требует последующей проверки самих доказательств через `--verify-dir` и
`--reference`. Реальная эффективность учитывается отдельно по [проверенным
квитанциям](verified-receipts.md) и фактам приёма действующим пулом.
