# SPDX-License-Identifier: MIT
"""Сопоставить пары LIVECT10 или две новые пары CT/TC с общим build_id.

Старый режим без --new сохраняет SHA LIVECT10 и прежний заголовок. Новый режим
--new принимает две пары с добавочным столбцом build_id и равенством сборки.
"""
import argparse
import csv
import hashlib
import io
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from attempt_profile import WARMUP

BASE = "aaba6cff5bbd8847881397f8c32eb2d192f3e9314ff053062d6d1498329cc45a"
HEADER = ("mode interval attempts seconds start_s end_s samples mac_per_attempt "
          "checked_tiles th_s us_per_attempt").split()
NEW_HEADER = HEADER + ["build_id"]
INTERVALS = ("job", "steady")
MAC = 32_212_254_720
REFERENCE = Path(__file__).resolve().parents[4] / "docs/gb202-livect10-20261219.csv"


def require(ok, label):
    if not ok:
        raise ValueError(label)


def _reuse(left, right):
    # Detect a copied stage even when C and T were relabeled, or one role
    # was replaced. This cannot authenticate a measurement.
    for a in ("C", "T"):
        for b in ("C", "T"):
            if all(math.isclose(left[a, w], right[b, w], rel_tol=1e-12) for w in INTERVALS):
                return True
    return all(math.isclose(a, b, rel_tol=1e-12)
               for a, b in zip(sorted(left.values()), sorted(right.values())))


def _valid_build(value):
    return isinstance(value, str) and bool(value) and value.isprintable() and not any(
        c.isspace() for c in value)


def _read_table(raw, order, header, label, with_build):
    reader = csv.reader(io.StringIO(raw.decode("utf-8"), newline=""), strict=True)
    require(next(reader, None) == header, f"заголовок {label}")
    times = {}
    build = None
    for mode in order:
        for window in INTERVALS:
            row = next(reader, [])
            require(len(row) == len(header) and row[:2] == [mode, window], f"ожидалось {mode} {window}")
            if with_build:
                ident = row[len(HEADER)]
                require(_valid_build(ident) and (build is None or build == ident),
                        "идентификатор измеряемой сборки")
                build = ident
            _, _, attempts, seconds, start, end, samples, mac, tiles, rate, us = row[:len(HEADER)]
            n, s = int(attempts), float(seconds)
            require(n > 0 and 0 < s <= 12, "счётчик или длительность")
            require(int(mac) == MAC and int(tiles) == n * 61440, "размер работы")
            if window == "job":
                require(start == end == samples == "", "границы в job")
                # NSTEP warmup is an attempt count independent of steady's 2 s.
                require(mode != "T" or n > WARMUP, "нет попыток T после прогрева NSTEP")
                total, elapsed = n, s
            else:
                a, b = float(start), float(end)
                require(2 <= a <= 2.25 and 5.75 <= b < 6 and b <= elapsed, "границы steady")
                require(n <= total and 4 * s <= int(samples) - 1, "покрытие steady")
                require(math.isclose(s, b - a, rel_tol=1e-12), "длительность steady")
            # start_s и end_s относятся к часам своей строки. У C и T отдельные
            # старты процессов, и между режимами они не смешиваются.
            time = s * 1e6 / n
            require(math.isclose(float(rate), n * MAC / 1e12 / s, rel_tol=1e-12), "скорость")
            require(math.isclose(float(us), time, rel_tol=1e-12), "время попытки")
            times[mode, window] = time
    require(next(reader, None) is None, "лишняя строка")
    return times, build


def read_pair(raw, order):
    """Проверить арифметику и заявленный порядок строк. Время в мкс на попытку."""
    require(order in ("CT", "TC"), "порядок пары")
    if order == "CT":
        require(hashlib.sha256(raw).hexdigest() == BASE, "отличие от опубликованной LIVECT10")
    times, _ = _read_table(raw, order, HEADER, "LIVECT10", False)
    return times


def read_new_pair(raw, order):
    """Проверить новую пару с добавочным столбцом build_id и вернуть времена и сборку."""
    require(order in ("CT", "TC"), "порядок пары")
    return _read_table(raw, order, NEW_HEADER, "новой пары", True)


def metrics(times, window):
    c, t = times["C", window], times["T", window]
    return 100 * c / t, t - c


def mean_shift(ct, tc, window):
    """Изменение среднего времени попытки от CT к TC при равном весе режимов."""
    return math.fsum((tc[m, window] - ct[m, window]) / 2 for m in "CT")


def compare(ct, tc, *, source="LIVECT10"):
    for w in INTERVALS:
        require({ct["C", w], ct["T", w]} != {tc["C", w], tc["T", w]},
                f"{w} совпадает с {source}, проверить повторное использование")
    for window in INTERVALS:
        r1, d1 = metrics(ct, window)
        r2, d2 = metrics(tc, window)
        yield window, r2 - r1, (d1 + d2) / 2, (d1 - d2) / 2


def compare_new(ct, ct_build, tc, tc_build):
    """Сравнить две новые пары одной сборки без подмены контрольной пары архивом."""
    require(_valid_build(ct_build) and _valid_build(tc_build), "неверный идентификатор сборки")
    require(ct_build == tc_build, "идентификатор измеряемой сборки не совпадает")
    baseline = read_pair(REFERENCE.read_bytes(), "CT")
    require(not _reuse(ct, baseline) and not _reuse(tc, baseline), "совпадение с LIVECT10")
    require(not _reuse(ct, tc), "совпадение стадий CT и TC, проверить повторное использование")
    return compare(ct, tc, source="новой парой CT")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--new", action="store_true",
                        help="сравнить две новые пары CT и TC с общим build_id")
    parser.add_argument("ct", type=Path, help="исходный CSV LIVECT10 или новый CSV CT")
    parser.add_argument("tc", type=Path, nargs="?",
                        help="проверенная обратная пара, обязательна для --new")
    args = parser.parse_args()
    try:
        if args.new:
            if args.tc is None:
                raise ValueError("для --new нужны две пары CT и TC")
            ct, ct_build = read_new_pair(args.ct.read_bytes(), "CT")
            tc, tc_build = read_new_pair(args.tc.read_bytes(), "TC")
            contrasts = list(compare_new(ct, ct_build, tc, tc_build))
            pairs = [("новая C → T", ct), ("новая T → C", tc)]
            build = ct_build
        else:
            ct = read_pair(args.ct.read_bytes(), "CT")
            pairs = [("C → T", ct)]
            contrasts = None
            if args.tc:
                tc = read_pair(args.tc.read_bytes(), "TC")
                pairs.append(("T → C", tc))
                contrasts = list(compare(ct, tc))
    except (ValueError, OverflowError, csv.Error, OSError) as exc:
        parser.error(str(exc))
    if args.new:
        print(f"Измеряемая сборка {build}")
    for label, times in pairs:
        for window in INTERVALS:
            ratio, delta = metrics(times, window)
            print(f"{label} {window}   T/C {ratio:.6f}%   T − C {delta:+.6f} мкс/попытку")
    if contrasts is not None:
        for window, pp, center, position in contrasts:
            print(f"{window}   контраст T−C (полусумма) {center:+.6f} мкс/попытку"
                  f"   вклад порядка (полуразность) {position:+.6f} мкс/попытку"
                  f"   сдвиг среднего TC−CT {mean_shift(ct, tc, window):+.6f} мкс/попытку"
                  f"   изменение T/C {pp:+.6f} п.п.")
            if metrics(ct, window)[1] * metrics(tc, window)[1] < 0:
                print(f"{window}   знак T−C зависит от порядка запуска.")
        print("Разложение на вклад профиля и порядка предполагает постоянную добавку. "
              "Одна CT и одна TC не разделяют прогрев, предыдущую "
              "стадию, дрейф и CUDA Events.")
    else:
        print("Только LIVECT10. Данных T → C для сравнения нет.")


if __name__ == "__main__":
    main()
