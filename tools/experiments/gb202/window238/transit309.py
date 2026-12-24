from fractions import Fraction


def transit(rows, ppm):
    if type(ppm) is not int or ppm < 0 or ppm > 10000:
        raise ValueError
    if type(rows) is not tuple or len(rows) < 1 or len(rows) > 16:
        raise ValueError

    limit = (1 << 63) - 1
    count = len(rows)
    send = []
    enter = []
    leave = []
    receive = []

    for row in rows:
        if type(row) is not tuple or len(row) != 4:
            raise ValueError
        send_value, enter_value, leave_value, receive_value = row
        for value in (send_value, enter_value, leave_value, receive_value):
            if type(value) is not int or value < 0 or value > limit:
                raise ValueError
        if enter_value > leave_value:
            raise ValueError
        send.append(send_value)
        enter.append(enter_value)
        leave.append(leave_value)
        receive.append(receive_value)

    low_a = Fraction(1000000 - ppm, 1000000)
    high_a = Fraction(1000000 + ppm, 1000000)

    for lower_index in range(count):
        for upper_index in range(count):
            coefficient = leave[upper_index] - enter[lower_index]
            right = receive[upper_index] - send[lower_index]
            if coefficient > 0:
                bound = Fraction(right, coefficient)
                if bound < high_a:
                    high_a = bound
            elif coefficient < 0:
                bound = Fraction(right, coefficient)
                if bound > low_a:
                    low_a = bound
            elif right < 0:
                raise ValueError

    if low_a > high_a:
        raise ValueError

    candidates = [low_a, high_a]

    for first in range(count):
        for second in range(first + 1, count):
            if enter[first] != enter[second]:
                candidate = Fraction(
                    send[second] - send[first],
                    enter[second] - enter[first],
                )
                if low_a <= candidate <= high_a:
                    candidates.append(candidate)

    for first in range(count):
        for second in range(first + 1, count):
            if leave[first] != leave[second]:
                candidate = Fraction(
                    receive[first] - receive[second],
                    leave[first] - leave[second],
                )
                if low_a <= candidate <= high_a:
                    candidates.append(candidate)

    minimum_before = [None] * count
    maximum_before = [None] * count
    minimum_after = [None] * count
    maximum_after = [None] * count

    for a in candidates:
        lowest_b = send[0] - a * enter[0]
        highest_b = receive[0] - a * leave[0]

        for index in range(1, count):
            lower_value = send[index] - a * enter[index]
            if lower_value > lowest_b:
                lowest_b = lower_value
            upper_value = receive[index] - a * leave[index]
            if upper_value < highest_b:
                highest_b = upper_value

        if lowest_b > highest_b:
            raise ValueError

        for index in range(count):
            before_low = a * enter[index] + lowest_b - send[index]
            before_high = a * enter[index] + highest_b - send[index]
            after_low = receive[index] - a * leave[index] - highest_b
            after_high = receive[index] - a * leave[index] - lowest_b

            if minimum_before[index] is None or before_low < minimum_before[index]:
                minimum_before[index] = before_low
            if maximum_before[index] is None or before_high > maximum_before[index]:
                maximum_before[index] = before_high
            if minimum_after[index] is None or after_low < minimum_after[index]:
                minimum_after[index] = after_low
            if maximum_after[index] is None or after_high > maximum_after[index]:
                maximum_after[index] = after_high

    return tuple(
        (
            minimum_before[index],
            maximum_before[index],
            minimum_after[index],
            maximum_after[index],
        )
        for index in range(count)
    )
