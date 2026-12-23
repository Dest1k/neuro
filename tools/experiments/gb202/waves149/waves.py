#!/usr/bin/env python3
"""Integer SM-wave bounds for identical panel kernels.

Usage:
    python3 waves.py SM CTA_PER_SM GRID PANELS STREAMS
    python3 waves.py --self-test

GRID is a positive CTA count or WIDTHxHEIGHT (for example 80x6).
SM is one shared SM pool. PANELS is the total number of identical panels
distributed over STREAMS independent CUDA streams; their distribution is
not known, so the reported wave bounds cover every distribution.
Panels in one stream are ordered and cannot share a wave or merge tails.
Streams may overlap, subject to capacity = SM * CTA_PER_SM.

Bounds:
    panel_waves = ceil(grid / capacity)
    waves_lower = max(ceil(panels*grid/capacity),
                      ceil(panels/streams)*panel_waves)
    waves_upper = panels*panel_waves
For streams=1 both bounds equal panels*panel_waves; they do not collapse
to ceil(panels*grid/capacity).

Fill values are exact integer ratios and enclosing integer percentage
bounds (floor for the lower end, ceil for the upper end). They describe
modelled slot occupancy, not measured speedup.
"""
import argparse
import json


def _ceil_div(numerator, denominator):
    return (numerator + denominator - 1) // denominator


def _positive_int(name, value):
    if type(value) is not int or value < 1:
        raise ValueError(f"{name} must be a positive int")
    return value


def parse_grid(value):
    if type(value) is int:
        if value > 0:
            return value
    elif isinstance(value, (tuple, list)) and len(value) == 2:
        if all(type(item) is int and item > 0 for item in value):
            return value[0] * value[1]
    elif isinstance(value, str):
        text = value.strip().lower().replace("×", "x").replace("*", "x")
        if text.count("x") == 1:
            left, right = text.split("x")
            try:
                width = int(left)
                height = int(right)
            except ValueError:
                pass
            else:
                if width > 0 and height > 0:
                    return width * height
        elif "x" not in text:
            try:
                count = int(text)
            except ValueError:
                pass
            else:
                if count > 0:
                    return count
    raise ValueError("grid must be a positive CTA count or WIDTHxHEIGHT")


def wave_bounds(sm, cta_per_sm, grid, panels, streams):
    sm = _positive_int("sm", sm)
    cta_per_sm = _positive_int("cta_per_sm", cta_per_sm)
    grid_cta = parse_grid(grid)
    panels = _positive_int("panels", panels)
    streams = _positive_int("streams", streams)

    capacity = sm * cta_per_sm
    panel_waves = _ceil_div(grid_cta, capacity)
    panel_full_waves = grid_cta // capacity
    panel_tail_cta = grid_cta % capacity
    panel_slots = panel_waves * capacity

    total_cta = panels * grid_cta
    naive_waves = _ceil_div(total_cta, capacity)
    busiest_stream_panels_lower = _ceil_div(panels, streams)
    single_stream_exact_waves = panels * panel_waves
    waves_lower = max(naive_waves,
                      busiest_stream_panels_lower * panel_waves)
    waves_upper = panels * panel_waves

    fill_lower_den = waves_upper * capacity
    fill_upper_den = waves_lower * capacity

    return {
        "sm": sm,
        "cta_per_sm": cta_per_sm,
        "capacity_cta": capacity,
        "grid_cta": grid_cta,
        "panels": panels,
        "streams": streams,
        "panel_waves": panel_waves,
        "panel_full_waves": panel_full_waves,
        "panel_tail_cta": panel_tail_cta,
        "panel_slots": panel_slots,
        "panel_fill_percent_floor": (grid_cta * 100) // panel_slots,
        "panel_fill_percent_ceil": _ceil_div(grid_cta * 100, panel_slots),
        "tail_fill_percent_floor": (panel_tail_cta * 100) // capacity,
        "tail_fill_percent_ceil": _ceil_div(panel_tail_cta * 100, capacity),
        "total_cta": total_cta,
        "naive_aggregate_waves": naive_waves,
        "single_stream_exact_waves": single_stream_exact_waves,
        "busiest_stream_panels_lower": busiest_stream_panels_lower,
        "waves_lower": waves_lower,
        "waves_upper": waves_upper,
        "fill_lower_num": total_cta,
        "fill_lower_den": fill_lower_den,
        "fill_lower_percent_floor": (total_cta * 100) // fill_lower_den,
        "fill_upper_num": total_cta,
        "fill_upper_den": fill_upper_den,
        "fill_upper_percent_ceil": _ceil_div(total_cta * 100, fill_upper_den),
    }


def _self_test():
    cases = [
        (
            "188 SM, limit 2, grid 80x6=480, 1 panel, 1 stream",
            (188, 2, "80x6", 1, 1),
            {
                "capacity_cta": 376,
                "panel_waves": 2,
                "panel_full_waves": 1,
                "panel_tail_cta": 104,
                "total_cta": 480,
                "naive_aggregate_waves": 2,
                "single_stream_exact_waves": 2,
                "waves_lower": 2,
                "waves_upper": 2,
                "fill_lower_percent_floor": 63,
                "fill_upper_percent_ceil": 64,
                "tail_fill_percent_floor": 27,
                "tail_fill_percent_ceil": 28,
            },
        ),
        (
            "188 SM, limit 3, grid 80x6=480, 1 panel, 1 stream",
            (188, 3, "80x6", 1, 1),
            {
                "capacity_cta": 564,
                "panel_waves": 1,
                "panel_full_waves": 0,
                "panel_tail_cta": 480,
                "total_cta": 480,
                "naive_aggregate_waves": 1,
                "single_stream_exact_waves": 1,
                "waves_lower": 1,
                "waves_upper": 1,
                "fill_lower_percent_floor": 85,
                "fill_upper_percent_ceil": 86,
                "tail_fill_percent_floor": 85,
                "tail_fill_percent_ceil": 86,
            },
        ),
        (
            "188 SM, limit 3, tail beyond 564: grid 576, 1 panel",
            (188, 3, 576, 1, 1),
            {
                "capacity_cta": 564,
                "panel_waves": 2,
                "panel_full_waves": 1,
                "panel_tail_cta": 12,
                "total_cta": 576,
                "naive_aggregate_waves": 2,
                "single_stream_exact_waves": 2,
                "waves_lower": 2,
                "waves_upper": 2,
                "fill_lower_percent_floor": 51,
                "fill_upper_percent_ceil": 52,
                "tail_fill_percent_floor": 2,
                "tail_fill_percent_ceil": 3,
            },
        ),
        (
            "188 SM, limit 3, 7 panels in one stream cannot merge",
            (188, 3, 480, 7, 1),
            {
                "capacity_cta": 564,
                "panel_waves": 1,
                "total_cta": 3360,
                "naive_aggregate_waves": 6,
                "single_stream_exact_waves": 7,
                "waves_lower": 7,
                "waves_upper": 7,
            },
        ),
        (
            "188 SM, limit 3, 4 panels, 2 shared-pool streams",
            (188, 3, 300, 4, 2),
            {
                "capacity_cta": 564,
                "panel_waves": 1,
                "total_cta": 1200,
                "naive_aggregate_waves": 3,
                "busiest_stream_panels_lower": 2,
                "waves_lower": 3,
                "waves_upper": 4,
                "fill_lower_percent_floor": 53,
                "fill_upper_percent_ceil": 71,
            },
        ),
    ]

    for name, arguments, expected in cases:
        result = wave_bounds(*arguments)
        mismatches = {
            key: {"expected": value, "got": result.get(key)}
            for key, value in expected.items()
            if result.get(key) != value
        }
        if mismatches:
            raise SystemExit(
                json.dumps({"control": name, "ok": False,
                            "mismatches": mismatches}, sort_keys=True))
        print(json.dumps({
            "control": name,
            "ok": True,
            "waves_lower": result["waves_lower"],
            "waves_upper": result["waves_upper"],
            "fill_lower_percent_floor": result["fill_lower_percent_floor"],
            "fill_upper_percent_ceil": result["fill_upper_percent_ceil"],
        }, sort_keys=True))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Integer CTA-wave bounds for identical panel kernels.")
    parser.add_argument("--self-test", action="store_true",
                        help="run the built-in controls and exit")
    parser.add_argument("sm", nargs="?", type=int, help="SM count in one pool")
    parser.add_argument("cta_per_sm", nargs="?", type=int,
                        help="maximum resident CTAs per SM")
    parser.add_argument("grid", nargs="?",
                        help="CTA count or WIDTHxHEIGHT per panel")
    parser.add_argument("panels", nargs="?", type=int,
                        help="total identical panels across streams")
    parser.add_argument("streams", nargs="?", type=int,
                        help="number of independent streams sharing the pool")
    args = parser.parse_args(argv)

    if args.self_test:
        _self_test()
        return 0

    if any(value is None for value in
           (args.sm, args.cta_per_sm, args.grid, args.panels, args.streams)):
        parser.error("SM CTA_PER_SM GRID PANELS STREAMS are required")

    try:
        result = wave_bounds(args.sm, args.cta_per_sm, args.grid,
                             args.panels, args.streams)
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
