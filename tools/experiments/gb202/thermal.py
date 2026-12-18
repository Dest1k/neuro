"""Закрытые сохранённые данные одного цикла. Только CPU и стандартная библиотека.
python3 -IBS thermal.py КАТАЛОГ_ЦИКЛА
Выход — только сводка. Проверяются точные входные байты, затем внутренние SHA.
"""
import base64
import hashlib
import json
from pathlib import Path
from statistics import median
import sys

INPUTS = """7b7c4b25dcc8b43ec8f9680a58dae82c138e68fd6b1a25ba3227e399ff1dd9f3  idle1.json
d3c5992cd9e49fa8a46e285165bf84f0aa8445c6b0764f432506cbea5f4cc733  idle2.json
75733822e5ecc0fa848443987faa0af121ee66129998c1a8b4669be497061c8e  idle3.json
3295b592645c2cecd46754eb2b7f601aad0dad549b32e0e97233dfa4ae64585a  kit3-proof.json
133fec31d62d1c1d8fb436ef3ccef164df3ad41ce67c0ff3914a71d8191745ad  quad1-proof.json
763c4a85f1cc831739fa970569ff16ddef32975784d568d8f1379a181dc23fe4  res1-proof.json
4a0dd9755424fe2d6fa13287454e0f4ec049f6132d6df031877875ec190b1eb7  profile1-proof.json
2a935a13629044e11cbf5dfc6fba1f069ac4f5b43ffc47906fbe9e340723d832  density1-preflight.json
2190821f96460f9ea1fd1e55fb0e87dec7f17361d1e7c1f948f0386519e7e838  geometry1-proof.json
6ff1864760109f76bc3ff058c39a14d48fb1b08cd58d403b7dd4ba142c24ca5a  bct1-proof.json
bce70c65dcf7c0e6f3116f5d9af32ebf13c07fa5c112142e3acd2d94aef0e1d0  ptxas1-proof.json
f10e56d9cfc48a2c19101f67218ef6379d6697ab78c9fbbebf23eefe7fccc353  cycle.py
f9266bf060ba9570f88daeb1a2abb372d8c9591489ea5fbefda702201b7d7f0a  ptxas-r1/ntptxasmain.py
28d814329e5c345f9671a3ade58146f565fc7a7ed4afa1658673333ff2d2c972  ntquadmain.py
15478b26fe413a4a5fdcc7878f2d9176c3707a46422ced8105e2124f78f0e575  ntbctmain.py
8a19b61dfa8f218646c42bdcc79157e0bed976241ddc529f0ba19921464bc2f1  ntgeometrymain.py"""
NS = 1_000_000_000


def need(ok):
    if not ok:
        raise ValueError()


def checked(data, expected):
    need(hashlib.sha256(data).hexdigest() == expected)
    return data


def inputs(root):
    docs = {}
    for entry in INPUTS.splitlines():
        digest, name = entry.split()
        path = root / name
        need(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root.resolve()))
        data = checked(path.read_bytes(), digest)
        if name.endswith('.json'):
            docs[name.split('.')[0].split('-')[0]] = json.loads(data)
    return docs


def stream(doc, name):
    if 'trace' in doc:
        if name not in doc:
            return []
        rows = doc[name]
        data = ''.join(json.dumps(r, separators=(',', ':')) + '\n' for r in rows).encode()
        checked(data, doc.get(name + '_sha', doc.get('nv_sha')))
        return rows
    field = doc['files']['.nv' if name == 'trace' else '.ctx']
    data = checked(base64.b64decode(field['data'], validate=True), field['sha'])
    need(data.endswith(b'\n'))
    return [json.loads(line) for line in data.splitlines()]


def check_scans(rows, index):
    prev = -1
    for r in rows:
        need(type(r) is list and len(r) == index + 1 and len(r[index]) == 4)
        need(type(r[0]) is type(r[1]) is int and prev < r[0] <= r[1])
        prev = r[1]
        if index == 3:
            for card in r[3]:
                need(len(card) == 5 and all(type(v) is int and 0 <= v < 2**32-1 for v in card))
                need(card[1] < 150 and card[3] <= 100 and not card[4] & ~96)


def sec(delta):
    return round(delta / NS, 6)


def temps(r):
    return [v[1] for v in r[3]]


def point(row):
    return dict(c=temps(row), w=[v[2] / 1000 for v in row[3]])


def summary(windows):
    # Разрывы между окнами никогда не входят в интеграл.
    rows = [r for w in windows for r in w]
    pairs = [(a, b, (b[0]+b[1]-a[0]-a[1])/2) for w in windows for a, b in zip(w, w[1:])]
    span = sum(dt for a, b, dt in pairs)
    need(span > 0)
    ts = [temps(r) for r in rows]
    return dict(n=len(rows), coverage_s=sec(span),
                max_gap_ms=round(max(p[2] for p in pairs)/1e6, 3),
                max_scan_ms=round(max(r[1]-r[0] for r in rows)/1e6, 3),
                median_c=list(map(median, zip(*ts))), peak_c=list(map(max, zip(*ts))),
                mean_w=[round(sum((a[3][i][2] + b[3][i][2])*dt for a, b, dt in pairs)
                              / (2000*span), 3) for i in range(4)],
                min_free_mib=min(c[0] for r in rows for c in r[3]),
                therm_scans=sum(any(c[4] for c in r[3]) for r in rows),
                gpu1_strictly_hottest=sum(t[1] > max(t[0], t[2], t[3]) for t in ts),
                gpu1_delta_c=[median(t[1]-t[i] for t in ts) for i in (0, 2, 3)],
                below88=sum(max(t) < 88 for t in ts), at_most90=sum(max(t) <= 90 for t in ts))


def wall(t1, t2):
    # Показания одной машины. Не экстраполируем на другую шкалу.
    duration = t2[0]-t1[0]
    need(duration > 0 and abs(duration-(t2[1]-t1[1])/NS) < .01)
    return round(duration, 6)


def analyze(docs):
    idle = [docs.pop(n) for n in ('idle1', 'idle2', 'idle3')]
    for d in idle:
        check_scans(d['rows'], 3)
        need(d['error'] is None and all(r[2] == 0 for r in d['rows']))
        need(d['t'][1] <= d['rows'][0][0] < d['rows'][-1][1] <= d['end'][1])
    out = {'idle': summary([d['rows'] for d in idle]), 'transitions': {}}
    out['idle']['windows'] = [dict(wall_s=wall(d['t'], d['end']), **summary([d['rows']])) for d in idle]
    for name, d in docs.items():
        rows, ctx = stream(d, 'trace'), stream(d, 'ctx')
        stop = rows.pop() if isinstance(rows[-1], dict) else None
        check_scans(rows, 3)
        check_scans(ctx, 2)
        tags = d['tags']
        t = {k: tags[k]['t'][1] for k in ('enter', 'armed', 'hold', 'ready', 'go',
                                            'granted', 'post', 'release', 'restored') if k in tags}
        need(list(t.values()) == sorted(t.values()))
        if name == 'ptxas1':
            need('hold' not in t and 'go' not in t and 'granted' not in t and 'allow' not in tags)
            need(stop['abort'][:2] == ['board', 'RuntimeError'] and ['safe', 65] in stop['abort'][2])
            need(ctx and all(all(x and x[0] == d['pid'] for x in r[2]) for r in ctx))
            need(all(r[2] == 0 for r in rows))
            first = rows[0][0]
            end = rows[-1][1]
            need(first < ctx[0][0] < ctx[-1][1] <= end <= stop['t'][1] < t['post'])
            out['ptxas1'] = dict(summary([rows]), first=point(rows[0]), last=point(rows[-1]),
                previous=point(rows[-2]), wall_s=wall(tags['enter']['t'], tags['post']['t']),
                scan_envelope_s=sec(end-first), from_armed_s=sec(end-t['armed']),
                first_gpu1_at_or_above_s={v: sec(next(r[1] for r in rows if temps(r)[1]>=v)-first)
                                          for v in range(87, 93)},
                context_scans=len(ctx), last_context_age_s=sec(end-ctx[-1][1]),
                stop_after_s=sec(stop['t'][1]-end), later_stock_c=d['stock']['peak'],
                later_stock_delay_s=sec(d['stock']['t'][1]-end))
            continue
        # До granted включаем только полностью завершённые обходы.
        end = t.get('granted', rows[-1][1])
        pre = [r for r in rows if r[1] <= end]
        free = [r for r in ctx if r[1] <= end]
        need(all(all(x is None for x in r[2]) for r in free))
        clear = free[0][1] if free else None

        def delay(a, b):
            return sec(t[b]-t[a]) if a in t and b in t else None

        tr = dict(before=summary([pre]), first=point(pre[0]), last=point(pre[-1]),
                  hold_ready_s=delay('hold', 'ready'), ready_go_s=delay('ready', 'go'),
                  go_grant_s=delay('go', 'granted'), ready_grant_s=delay('ready', 'granted'),
                  release_restored_s=delay('release', 'restored'), snapshots={},
                  hold_clear_s=None, hold_below88_s=None, clear_ready_s=None, after_clear={},
                  cool_after_clear_s=None, cool_after_hold_s=None)
        for k in ('hold', 'ready', 'go', 'granted'):
            if k in t:
                r = next(r for r in reversed(pre) if r[1] <= t[k])
                tr['snapshots'][k] = dict(point(r), age_s=sec(t[k]-r[1]))
        if 'hold' in t:
            below = next(r for r in pre if r[0] >= t['hold'] and max(temps(r)) < 88)
            tr['hold_below88_s'] = sec(below[1]-t['hold'])
            tr['hold_last_s'] = sec(pre[-1][1]-t['hold'])
        if clear is not None:
            need(clear <= t['ready'])
            tr['clear_ready_s'] = sec(t['ready']-clear)
            if 'hold' in t:
                need(t['hold'] < clear)
                tr['hold_clear_s'] = sec(clear-t['hold'])
            # Ретроспективный фильтр, не команда для допуска. Не заполняем разрывы.
            streak = last = None
            for r in pre:
                if r[0] < clear:
                    continue
                if last is None or r[1]-last > NS//4:
                    streak = None
                last = r[1]
                if max(temps(r)) > 75 or any(c[0] < 4096 or c[4] for c in r[3]):
                    streak = None
                    continue
                streak = r[1] if streak is None else streak
                if r[0]-streak >= NS:
                    tr['cool_after_clear_s'] = sec(r[1]-clear)
                    if 'hold' in t:
                        tr['cool_after_hold_s'] = sec(r[1]-t['hold'])
                    break
            for offset in (0, 1, 2, 5, 10):
                target = clear + offset * NS
                r = next(r for r in pre if r[0] >= target)
                tr['after_clear'][offset] = dict(point(r), late_s=sec(r[1]-target))
        out['transitions'][name] = tr
    return out


if __name__ == '__main__':
    try:
        need(len(sys.argv) == 2)
        result = analyze(inputs(Path(sys.argv[1])))
        print(json.dumps(result, allow_nan=False, sort_keys=True, separators=(',', ':')))
    except Exception:
        sys.exit('Ошибка проверки локальных данных. Сводка отклонена.')
