"""Reproduce the four-card B34 to B35 decomposition from verified offsets."""

from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "live19"))
from duty_map import duty_map
from fleet_parts import fleet_parts
from group_rate import group_rate, _HASHES_PER_TILE
from phase_parts import phase_parts

RANKS = ("0", "1", "2", "3")

# Timestamps are nanoseconds from the first cold frame on one common clock.
# Per card: classified tiles, recorded active ns, warm, done, resume, final.
B34 = {
    "common": dict(begin=0, request=2413726384, settled=4704177484,
                   grant=4885250331, stop=5473547099, end=5915637863),
    "cards": {
        "0": (318197760, 909611924, 1745633059, 2414116435, 4921857475, 5162986023),
        "1": (324403200, 924226661, 1743368419, 2414117048, 4908222547, 5161700579),
        "2": (310702080, 927254184, 1740139003, 2414172539, 4910248963, 5163469611),
        "3": (313036800, 918334890, 1737040088, 2414220484, 4921678509, 5162833003),
    },
}

B35 = {
    "common": dict(begin=0, request=2422969101, settled=4554839576,
                   grant=4732749240, stop=5333352833, end=5727221568),
    "cards": {
        "0": (312115200, 925225992, 1750037025, 2423479505, 4766727514, 5018511026),
        "1": (307752960, 926977379, 1749445527, 2423295586, 4765404855, 5018532175),
        "2": (312668160, 947419747, 1736447928, 2423409381, 4757611300, 5018069594),
        "3": (308060160, 927011642, 1749578716, 2423461274, 4765280855, 5018409939),
    },
}


def unpack(run):
    phases, rows = {}, {}
    for rank in RANKS:
        tiles, active, warm, done, resume, final = run["cards"][rank]
        marks = dict(run["common"], warm=warm, done=done, resume=resume, final=final)
        split = duty_map(marks)
        if split["active"] != active or sum(split.values()) != marks["end"] - marks["begin"]:
            raise ValueError(f"unreconciled times for GPU{rank}")
        phases[rank] = split
        rows[rank] = dict(root=rank, tiles=tiles, active_ns=active,
                          start_ns=marks["begin"], end_ns=marks["end"])
    return phases, rows


def main():
    a, left = unpack(B34)
    b, right = unpack(B35)
    effects = fleet_parts(RANKS, left, right)
    totals = {}
    for rank in RANKS:
        parts = phase_parts(left[rank]["tiles"] * _HASHES_PER_TILE, a[rank],
                            right[rank]["tiles"] * _HASHES_PER_TILE, b[rank])
        if sum(parts.values()) != effects["by_rank"][rank]["duty_effect"]:
            raise ArithmeticError(f"duty mismatch on GPU{rank}")
        for key, value in parts.items():
            totals[key] = totals.get(key, 0) + value

    for name, split, rows in (("B34", a, left), ("B35", b, right)):
        group = group_rate(RANKS, rows)
        elapsed = group["elapsed_ns"]
        print(name, "mean ms per card and share of full interval")
        for key in split["0"]:
            mean = Fraction(sum(row[key] for row in split.values()), len(RANKS))
            print(f"{key:14} {float(mean / 10**6):12.6f} {float(mean / elapsed):10.5%}")
        print(f"elapsed ms     {elapsed / 10**6:12.6f}")
        for key in ("active_hps", "elapsed_hps"):
            print(f"{key:14} {float(group[key] / 10**12):12.6f} TH/s")

    print("B35 minus B34, fleet TH/s")
    for key in ("delta", "active_effect", "duty_effect"):
        print(f"{key:14} {float(effects[key] / 10**12):+12.6f}")
    for key, value in totals.items():
        print(f"  {key:12} {float(value / 10**12):+12.6f}")


if __name__ == "__main__":
    main()
