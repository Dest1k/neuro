def frame_maps(frames):
    """Build per-card sequence maps from the ordered frame list."""
    if not isinstance(frames, list) or len(frames) == 0:
        raise ValueError("frames must be a non-empty list")

    rank_keys = ("0", "1", "2", "3")
    sequence_keys = {"0", "1", "2", "3"}
    max_number = (1 << 63) - 1
    result = {"0": {}, "1": {}, "2": {}, "3": {}}
    previous_end = None
    previous_sequences = [None, None, None, None]

    for frame in frames:
        if not isinstance(frame, dict):
            raise ValueError("each frame must be a dict")
        if ("start_ns" not in frame or "end_ns" not in frame or
                "sequences" not in frame or "duty" not in frame):
            raise ValueError("frame is missing a required field")

        start_ns = frame["start_ns"]
        end_ns = frame["end_ns"]
        sequences = frame["sequences"]
        duty = frame["duty"]

        if (type(start_ns) is not int or type(end_ns) is not int or
                start_ns < 0 or start_ns > max_number or
                end_ns < 0 or end_ns > max_number):
            raise ValueError("frame times must be ints in 0..2**63-1")
        if (not isinstance(sequences, dict) or len(sequences) != 4 or
                set(sequences) != sequence_keys):
            raise ValueError("sequences must have exactly the four rank keys")
        if not isinstance(duty, list) or len(duty) != 4:
            raise ValueError("duty must be a list of four ints")
        for value in duty:
            if type(value) is not int or value < 0 or value > 1000:
                raise ValueError("duty values must be ints in 0..1000")

        if end_ns < start_ns:
            raise ValueError("frame end is before frame start")
        if previous_end is not None and start_ns < previous_end:
            raise ValueError("frame starts before the previous frame ends")

        current_sequences = []
        for i in range(4):
            sequence = sequences[rank_keys[i]]
            if (type(sequence) is not int or sequence < 0 or
                    sequence > max_number):
                raise ValueError("sequences must be ints in 0..2**63-1")
            previous = previous_sequences[i]
            if previous is None:
                if sequence <= 0:
                    raise ValueError("the first sequence must be positive")
            elif sequence != previous + 1:
                raise ValueError("sequence must increase by exactly one")
            current_sequences.append(sequence)

        for i in range(4):
            result[rank_keys[i]][current_sequences[i]] = (start_ns, end_ns, duty[i])
            previous_sequences[i] = current_sequences[i]
        previous_end = end_ns

    return result
