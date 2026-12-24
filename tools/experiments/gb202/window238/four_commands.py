# SPDX-License-Identifier: MIT
"""Validate a four-rank history once and return four sequence maps in rank order.

Each map keeps the original integer sequence keys and the corresponding
(start_ns, end_ns, duty) tuples used by fleet_drain._commands.
"""


def four_commands(frames):
    if type(frames) is not list or not frames:
        raise ValueError

    limit = (1 << 63) - 1
    key_names = ("0", "1", "2", "3")
    commands = ({}, {}, {}, {})
    previous_end = None
    previous_sequences = [None, None, None, None]

    for frame_index, frame in enumerate(frames):
        if type(frame) is not dict:
            raise ValueError

        start_ns = frame["start_ns"] if "start_ns" in frame else None
        end_ns = frame["end_ns"] if "end_ns" in frame else None
        if type(start_ns) is not int or start_ns < 0 or start_ns > limit:
            raise ValueError
        if type(end_ns) is not int or end_ns < 0 or end_ns > limit:
            raise ValueError
        if end_ns < start_ns:
            raise ValueError
        if previous_end is not None and start_ns < previous_end:
            raise ValueError

        if "sequences" not in frame:
            raise ValueError
        sequences = frame["sequences"]
        if type(sequences) is not dict or len(sequences) != 4:
            raise ValueError
        for key in key_names:
            if key not in sequences:
                raise ValueError
        for key in sequences:
            if type(key) is not str or key not in key_names:
                raise ValueError

        for slot, key in enumerate(key_names):
            value = sequences[key]
            if type(value) is not int or value < 1 or value > limit:
                raise ValueError
            if frame_index > 0 and value != previous_sequences[slot] + 1:
                raise ValueError
            previous_sequences[slot] = value

        if "duty" not in frame:
            raise ValueError
        duty = frame["duty"]
        if type(duty) is not list or len(duty) != 4:
            raise ValueError
        for value in duty:
            if type(value) is not int or value < 0 or value > 1000:
                raise ValueError

        commands[0][previous_sequences[0]] = (start_ns, end_ns, duty[0])
        commands[1][previous_sequences[1]] = (start_ns, end_ns, duty[1])
        commands[2][previous_sequences[2]] = (start_ns, end_ns, duty[2])
        commands[3][previous_sequences[3]] = (start_ns, end_ns, duty[3])
        previous_end = end_ns

    return commands
