def steady_rows(rows, first_done, hold, final_tiles):
    """Extract the first continuous phase rows in [first_done, hold)."""
    if type(first_done) is not int or first_done < 0:
        raise ValueError("first_done must be a non-negative int")
    if type(hold) is not int or hold <= first_done:
        raise ValueError("hold must be an int greater than first_done")
    if type(final_tiles) is not int or final_tiles <= 0:
        raise ValueError("final_tiles must be a positive int")
    if type(rows) is not list:
        raise ValueError("rows must be a list")

    previous_stamp = None
    previous_tiles = None
    selected = []

    for row in rows:
        if type(row) is not list and type(row) is not tuple:
            raise ValueError("each row must be a list or tuple")
        if len(row) != 3:
            raise ValueError("each row must have three fields")
        stamp = row[0]
        tiles = row[1]
        duty = row[2]
        if (type(stamp) is not int or type(tiles) is not int or type(duty) is not int or
                stamp < 0 or tiles < 0 or duty not in (-1, 0, 1000)):
            raise ValueError("row fields have invalid types or values")

        if previous_stamp is not None:
            if stamp <= previous_stamp:
                raise ValueError("stamps must strictly increase")
            if tiles < previous_tiles:
                raise ValueError("tiles must not decrease")
        previous_stamp = stamp
        previous_tiles = tiles

        if first_done <= stamp < hold:
            if duty != 1000 or tiles <= 0 or tiles > final_tiles:
                raise ValueError("row breaks the first continuous phase")
            selected.append((stamp, tiles))

    if len(selected) < 2:
        raise ValueError("at least two points are required")
    if selected[-1][1] <= selected[0][1]:
        raise ValueError("tiles must grow between the first and last point")
    return selected
