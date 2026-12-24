def selftime(events):
    if type(events) is not tuple or len(events) < 2 or len(events) > 4096:
        raise ValueError

    maximum = (1 << 63) - 1
    calls = [0] * 33
    self_wall = [0] * 33
    self_thread = [0] * 33
    stack = []
    previous_wall = None
    previous_thread = None

    for event in events:
        if type(event) is not tuple or len(event) != 3:
            raise ValueError
        label, wall, thread = event

        if type(label) is not int or label == 0 or label < -32 or label > 32:
            raise ValueError
        if type(wall) is not int or wall < 0 or wall > maximum:
            raise ValueError
        if type(thread) is not int or thread < 0 or thread > maximum:
            raise ValueError

        if previous_wall is not None:
            if wall < previous_wall or thread < previous_thread:
                raise ValueError
            if not stack:
                raise ValueError
            stage = stack[-1]
            self_wall[stage] += wall - previous_wall
            self_thread[stage] += thread - previous_thread

        if label > 0:
            stack.append(label)
            calls[label] += 1
        else:
            stage = -label
            if not stack or stack[-1] != stage:
                raise ValueError
            stack.pop()

        previous_wall = wall
        previous_thread = thread

    if stack:
        raise ValueError

    result = []
    for label in range(1, 33):
        if calls[label] > 0:
            result.append((label, calls[label], self_wall[label], self_thread[label]))
    return tuple(result)
