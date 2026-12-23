# CROSS160 · продление разрешения и завершение проверки при HOLD

23 декабря 2026 года. На CPU проверили совместную работу
[ограниченного чтения RENEW150](../renew150) и [DRAIN157](../drain157)
в изолированной копии [FLEET146](../fleet146). Сборка для SM120 подготовлена.
Запуска на GPU и измерений производительности в этой работе не было.
Контроль WIDE118 и основной исполнитель сохранены.

## Что удалось проверить

Гигачад написал пять сценариев. SHA256 исходного cross.cpp равен
`e740c7f7f71e27a4404ac2cd44b0c3a4199dee219afb6bdc51f1dbc29f2eee85`.
Они прошли на объединённых исходниках. Для интеграции Астра разделила проверки
двух часов и добавила контроль исходного срока при совместном чтении. В каждом
подтверждении дополнительно проверяются 480 плиток, поколение исполнителя,
порядок временных отметок и отсутствие раннего NDRAIN2 между вызовами
`finish` и `confirm_attempt`.

| Вход | Результат на CPU |
|---|---|
| Одиночное продление №3 через 10 мс после выдачи, затем HOLD №4 | Новые панели запрещены. На 349-й мс от продления ещё можно перепроверить найденный результат. После подтверждения работы получен ровно один NDRAIN2 №4. |
| Срок продления достигнут по обоим часам, только по настенным или только по монотонным | Во всех трёх случаях на 350-й мс перепроверка запрещена. Опрос статуса не публикует событие. |
| HOLD №3 с освобождением памяти | Перепроверка запрещена. В тесте вызов функции освобождения памяти и NDRAIN2 №3 произошли при подтверждении уже завершённой работы. |
| GRANT №3 и HOLD №4 одной записью | Новая панель не выдана. При подтверждении учтён HOLD №4. |
| Те же два кадра в одной записи через 10 мс после первоначальной выдачи | На 349-й мс от начальной выдачи виден HOLD. На 350-й мс разрешение истекает, хотя кадрам в очереди только 340 мс. |
| Продление после перерыва в 351 мс | Внутри прежнего сканирования запрещены и новая панель, и перепроверка. |

Все восемь сценариев прошли. Подмена часов действует только в тестовом
процессе. На тех же исходниках штатный CPU-тест FLEET146 прошёл два цикла
HOLD, 32 промаха и 16 отмен, отказ получателя и пустую выдачу. Проверка
смешанного пакета в полном исполнителе с очередью отправки ведётся отдельно.

## Воспроизведение

Для Linux с libstdc++ использовать подготовленные зависимости proof, как в
FLEET146. Выбрать отдельные каталоги сборки. Файл [worker.cmake](worker.cmake)
применяет патчи к копиям, созданным FLEET146. Штатные исходники не меняются.

```bash
export CUDA_VISIBLE_DEVICES="" RAYON_NUM_THREADS=2
q=tools/experiments/gb202
args=(-DCMAKE_BUILD_TYPE=Release -DCMAKE_SKIP_RPATH=ON -DNEURO_ENABLE_PROOF=ON
      "-DCMAKE_PROJECT_INCLUDE=$PWD/$q/cross160/worker.cmake")
cmake -S . -B build/cross160host "${args[@]}" -DNEURO_ENABLE_CUDA=OFF
cmake --build build/cross160host --parallel 2 --target cross160_test fleet146_test
build/cross160host/cross160_test
build/cross160host/fleet146_test
```

Сборка SM120 использует SDK с CUDA 13.0 и прежние ограничения LIVE19.
Команды ниже только собирают и проверяют локальный комплект. Каталог
назначения kit.py должен быть новым.

```bash
export SYSROOT="$SDK/root" CC="$SDK/bin/gcc" CXX="$SDK/bin/g++"
nv="$SYSROOT/usr/local/cuda-13.0"
lib="$SYSROOT/usr/lib/x86_64-linux-gnu"
export PATH="$nv/bin:$PATH"
cmake -S . -B build/cross160gpu "${args[@]}" -DNEURO_ENABLE_CUDA=ON \
    -DCMAKE_CUDA_ARCHITECTURES=120-real -DCMAKE_CUDA_RUNTIME_LIBRARY=Static \
    "-DCMAKE_C_COMPILER=$CC" "-DCMAKE_CXX_COMPILER=$CXX" "-DCMAKE_CUDA_HOST_COMPILER=$CXX" \
    "-DCMAKE_CUDA_COMPILER=$nv/bin/nvcc" "-DOPENSSL_ROOT_DIR=$SYSROOT/usr" \
    "-DOPENSSL_INCLUDE_DIR=$SYSROOT/usr/include" "-DOPENSSL_SSL_LIBRARY=$lib/libssl.so" \
    "-DOPENSSL_CRYPTO_LIBRARY=$lib/libcrypto.so"
cmake --build build/cross160gpu --parallel 3 --target fleet146_miner
mkdir build/cross160-pack
install -m 0500 build/cross160gpu/cross160_miner build/cross160-pack/live19_miner
python3 -IBS "$q/live19/kit.py" build/cross160-pack "$SYSROOT" build/cross160-kit
(cd build/cross160-kit && sha256sum --quiet -c SHA256SUMS)
```

Заголовок, код шлюза и код движка в обеих сборках совпали побайтно.
В исполняемом файле обнаружены четыре образа SM120. Проверены зависимости
для целевой среды и 18 записей в манифесте. Число образов в файле не
показывает число испытанных GPU.

| Артефакт этого прогона | SHA256 |
|---|---|
| cross160_miner, в комплекте live19_miner | `93bb7cff77fc6a420fe6b252d22641328fb11f980dfb23eb75bc13c6710e2fc1` |
| SHA256SUMS | `103102716d9ee350457d32851950acd7671440618191160de301401e112e2b67` |
