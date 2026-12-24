# SPDX-License-Identifier: MIT
import copy
import unittest

from sendcost441 import compare


STAMP = 9_000_000_000_000
MARKER = STAMP + 10_000_000_000
PHASES = (
    "stamp_to_start_ns",
    "start_to_sent_ns",
    "sent_to_first_content_ns",
    "first_content_to_finish_ns",
)


def make_parts(*, stamp=STAMP, to_start, client_prep, http_to_100,
               from_100_to_body, send, send_to_content, delivery,
               to_eof, close, marker=None, extra=None):
    start = stamp + to_start
    headers = start + client_prep
    interim = headers + http_to_100
    body = interim + from_100_to_body
    sent = body + send
    content_first = sent + send_to_content
    content_last = content_first + delivery
    eof = content_last + to_eof
    finish = eof + close
    report = {
        "start_ns": start,
        "headers_sent_ns": headers,
        "interim_ns": interim,
        "body_ns": body,
        "sent_ns": sent,
        "content_first_ns": content_first,
        "content_last_ns": content_last,
        "eof_ns": eof,
        "finish_ns": finish,
    }
    if extra is not None:
        report.update(extra)
    return {
        "report": report,
        "stamp_ns": stamp,
        "marker_ns": stamp + 10_000_000_000 if marker is None else marker,
    }


def make_call(*, to_start, phase2, phase3, phase4, stamp=STAMP,
              marker=None, extra=None):
    return make_parts(
        stamp=stamp,
        to_start=to_start,
        client_prep=phase2 - 3,
        http_to_100=1,
        from_100_to_body=1,
        send=1,
        send_to_content=phase3,
        delivery=phase4 - 2,
        to_eof=1,
        close=1,
        marker=marker,
        extra=extra,
    )


def expected_result(obs_phases, q_phases):
    phases = {}
    for name, obs_ns, q_ns in zip(PHASES, obs_phases, q_phases):
        phases[name] = {
            "obs_ns": obs_ns,
            "q_ns": q_ns,
            "diff_ns": obs_ns - q_ns,
        }
    obs_total = sum(obs_phases)
    q_total = sum(q_phases)
    return {
        "phases": phases,
        "total": {
            "obs_ns": obs_total,
            "q_ns": q_total,
            "diff_ns": obs_total - q_total,
        },
        "first_content_from_stamp_diff_ns": (
            sum(obs_phases[:3]) - sum(q_phases[:3])
        ),
        "first_content_from_start_diff_ns": (
            sum(obs_phases[1:3]) - sum(q_phases[1:3])
        ),
    }


class TestSendCost441(unittest.TestCase):
    def assert_telescopes(self, result):
        obs_sum = q_sum = diff_sum = 0
        for name in PHASES:
            row = result["phases"][name]
            self.assertEqual(
                row["diff_ns"], row["obs_ns"] - row["q_ns"])
            obs_sum += row["obs_ns"]
            q_sum += row["q_ns"]
            diff_sum += row["diff_ns"]
        total = result["total"]
        self.assertEqual(obs_sum, total["obs_ns"])
        self.assertEqual(q_sum, total["q_ns"])
        self.assertEqual(diff_sum, total["diff_ns"])
        self.assertEqual(
            result["first_content_from_stamp_diff_ns"],
            sum(result["phases"][name]["diff_ns"]
                for name in PHASES[:3]),
        )
        self.assertEqual(
            result["first_content_from_start_diff_ns"],
            sum(result["phases"][name]["diff_ns"]
                for name in PHASES[1:3]),
        )

    def test_decomposition_and_signed_differences(self):
        obs = make_call(to_start=1_000, phase2=100, phase3=200, phase4=120)
        q = make_call(to_start=200, phase2=150, phase3=100, phase4=80)
        result = compare(obs, q)

        self.assertEqual(
            result,
            expected_result(
                (1_000, 100, 200, 120),
                (200, 150, 100, 80),
            ),
        )
        self.assert_telescopes(result)

    def test_start_shift_only(self):
        obs = make_call(to_start=700, phase2=100, phase3=100, phase4=100)
        q = make_call(to_start=300, phase2=100, phase3=100, phase4=100)
        result = compare(obs, q)
        expected = expected_result(
            (700, 100, 100, 100), (300, 100, 100, 100))
        self.assertEqual(result, expected)
        self.assertEqual(result["total"]["diff_ns"], 400)
        self.assertEqual(result["first_content_from_stamp_diff_ns"], 400)
        self.assertEqual(result["first_content_from_start_diff_ns"], 0)
        self.assert_telescopes(result)

    def test_partial_compensation(self):
        obs = make_call(to_start=1_000, phase2=700, phase3=300, phase4=120)
        q = make_call(to_start=1_000, phase2=400, phase3=550, phase4=120)
        result = compare(obs, q)
        expected = expected_result(
            (1_000, 700, 300, 120),
            (1_000, 400, 550, 120),
        )
        self.assertEqual(result, expected)
        self.assertEqual(
            [result["phases"][name]["diff_ns"] for name in PHASES],
            [0, 300, -250, 0],
        )
        self.assertEqual(result["total"]["diff_ns"], 50)
        self.assertEqual(
            result["first_content_from_stamp_diff_ns"], 50)
        self.assertEqual(
            result["first_content_from_start_diff_ns"], 50)
        self.assert_telescopes(result)

    def test_marker_boundary_and_crossing(self):
        marker = 10_000_000_001
        obs = make_parts(
            stamp=1,
            to_start=0,
            client_prep=2_500_000_000,
            http_to_100=2_500_000_000,
            from_100_to_body=2_500_000_000,
            send=2_499_999_999,
            send_to_content=500,
            delivery=10,
            to_eof=20,
            close=30,
            marker=marker,
        )
        q = make_parts(
            stamp=1,
            to_start=0,
            client_prep=2_500_000_000,
            http_to_100=2_500_000_000,
            from_100_to_body=2_500_000_000,
            send=2_499_999_998,
            send_to_content=400,
            delivery=10,
            to_eof=20,
            close=30,
            marker=marker,
        )
        self.assertEqual(obs["report"]["sent_ns"], marker - 1)
        self.assertGreater(obs["report"]["content_first_ns"], marker)
        result = compare(obs, q)
        self.assertEqual(
            result,
            expected_result(
                (0, 9_999_999_999, 500, 60),
                (0, 9_999_999_998, 400, 60),
            ),
        )
        self.assert_telescopes(result)

        at_marker = make_parts(
            stamp=1,
            to_start=0,
            client_prep=2_500_000_000,
            http_to_100=2_500_000_000,
            from_100_to_body=2_500_000_000,
            send=2_500_000_000,
            send_to_content=500,
            delivery=10,
            to_eof=20,
            close=30,
            marker=marker,
        )
        self.assertEqual(at_marker["report"]["sent_ns"], marker)
        with self.assertRaises(ValueError):
            compare(at_marker, q)

    def test_no_leaks_and_no_input_mutation(self):
        obs = make_call(
            to_start=1_000, phase2=100, phase3=200, phase4=120,
            extra={"id": "obs-secret-id", "raw": "raw-obs"},
        )
        q = make_call(
            to_start=200, phase2=150, phase3=100, phase4=80,
            extra={"id": "q-secret-id", "raw": "raw-q"},
        )
        obs_before = copy.deepcopy(obs)
        q_before = copy.deepcopy(q)
        result = compare(obs, q)

        self.assertEqual(obs, obs_before)
        self.assertEqual(q, q_before)
        self.assertEqual(
            set(result),
            {
                "phases",
                "total",
                "first_content_from_stamp_diff_ns",
                "first_content_from_start_diff_ns",
            },
        )
        self.assertEqual(set(result["phases"]), set(PHASES))
        self.assertEqual(set(result["total"]),
                         {"obs_ns", "q_ns", "diff_ns"})
        for name in PHASES:
            self.assertEqual(
                set(result["phases"][name]),
                {"obs_ns", "q_ns", "diff_ns"},
            )

        absolute = set(obs["report"].values()) | set(q["report"].values())
        absolute.update({
            obs["stamp_ns"], obs["marker_ns"],
            q["stamp_ns"], q["marker_ns"],
        })

        def leaves(value):
            if type(value) is dict:
                for inner in value.values():
                    yield from leaves(inner)
            else:
                yield value

        for value in leaves(result):
            self.assertIs(type(value), int)
            self.assertNotIn(value, absolute)
        rendered = repr(result)
        self.assertNotIn("obs-secret-id", rendered)
        self.assertNotIn("q-secret-id", rendered)
        self.assertNotIn("raw-obs", rendered)
        self.assertNotIn("raw-q", rendered)

    def test_errors_are_reported_without_mutation(self):
        obs = make_call(to_start=1_000, phase2=100, phase3=200, phase4=120)
        q = make_call(to_start=200, phase2=150, phase3=100, phase4=80)
        bad_reports = []

        missing = copy.deepcopy(q)
        del missing["report"]["finish_ns"]
        bad_reports.append(("missing", missing))

        order = copy.deepcopy(q)
        order["report"]["headers_sent_ns"] = order["report"]["start_ns"]
        bad_reports.append(("order", order))

        marker = copy.deepcopy(q)
        marker["marker_ns"] += 1
        bad_reports.append(("marker", marker))

        stamp = copy.deepcopy(q)
        stamp["stamp_ns"] = stamp["report"]["start_ns"] + 1
        stamp["marker_ns"] = stamp["stamp_ns"] + 10_000_000_000
        bad_reports.append(("stamp", stamp))

        bool_value = copy.deepcopy(q)
        bool_value["report"]["start_ns"] = True
        bad_reports.append(("bool", bool_value))

        for name, bad in bad_reports:
            with self.subTest(name=name):
                before = copy.deepcopy(bad)
                with self.assertRaises(ValueError):
                    compare(obs, bad)
                self.assertEqual(bad, before)


if __name__ == "__main__":
    unittest.main()
