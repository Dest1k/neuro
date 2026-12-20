# SPDX-License-Identifier: MIT
"""Сопоставить две опубликованные пары в формате CSV LIVECT10 после проверки возврата."""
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
INTERVALS = ("job", "steady")
MAC = 32_212_254_720


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read_pair(raw, order):
    """Проверить арифметику и заявленный порядок строк. Время в мкс на попытку."""
    require(order in ("CT", "TC"), "порядок пары")
    if order == "CT":
        require(hashlib.sha256(raw).hexdigest() == BASE, "отличие от опубликованной LIVECT10")
    reader = csv.reader(io.StringIO(raw.decode("utf-8"), newline=""), strict=True)
    require(next(reader, None) == HEADER, "заголовок LIVECT10")
    times = {}
    for mode in order:
        for window in INTERVALS:
            row = next(reader, [])
            require(len(row) == len(HEADER) and row[:2] == [mode, window], f"ожидалось {mode} {window}")
            _, _, attempts, seconds, start, end, samples, mac, tiles, rate, us = row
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
            time = s * 1e6 / n
            require(math.isclose(float(rate), n * MAC / 1e12 / s, rel_tol=1e-12), "скорость")
            require(math.isclose(float(us), time, rel_tol=1e-12), "время попытки")
            times[mode, window] = time
    require(next(reader, None) is None, "лишняя строка")
    return times


def metrics(times, window):
    c, t = times["C", window], times["T", window]
    return 100 * c / t, t - c


def compare(ct, tc):
    for w in INTERVALS:
        require({ct["C", w], ct["T", w]} != {tc["C", w], tc["T", w]},
                f"{w} совпадает с LIVECT10, проверить повторное использование")
    for window in INTERVALS:
        r1, d1 = metrics(ct, window)
        r2, d2 = metrics(tc, window)
        yield window, r2 - r1, (d1 + d2) / 2, (d1 - d2) / 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ct", type=Path, help="исходный CSV LIVECT10")
    parser.add_argument("tc", type=Path, nargs="?", help="проверенная обратная пара в том же формате")
    args = parser.parse_args()
    try:
        ct = read_pair(args.ct.read_bytes(), "CT")
        pairs = [("C → T", ct)]
        if args.tc:
            tc = read_pair(args.tc.read_bytes(), "TC")
            pairs.append(("T → C", tc))
            contrasts = list(compare(ct, tc))
    except (ValueError, OverflowError, csv.Error, OSError) as exc:
        parser.error(str(exc))
    for label, times in pairs:
        for window in INTERVALS:
            ratio, delta = metrics(times, window)
            print(f"{label} {window}   T/C {ratio:.6f}%   T − C {delta:+.6f} мкс/попытку")
    if args.tc:
        for window, pp, center, position in contrasts:
            print(f"{window}   изменение T/C {pp:+.6f} п.п.   полусумма {center:+.6f} мкс"
                  f"   полуразность {position:+.6f} мкс")
    else:
        print("Только LIVECT10. Данных T → C для сравнения нет.")


if __name__ == "__main__":
    main()
