def client_order(a, b):
    """Compare per-boundary client order in A and B without assuming constancy."""
    fields = (
        "start", "interim", "body", "content_first",
        "content_last", "eof", "finish",
    )

    for pair in (a, b):
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("a and b must each be lists of two dicts")
        for client in pair:
            if not isinstance(client, dict):
                raise ValueError("each client must be a dict")
            for field in fields:
                if field not in client:
                    raise ValueError("client is missing a required field")
            values = [client[field] for field in fields]
            for value in values:
                if type(value) is not int or value < 0:
                    raise ValueError("marks must be non-negative ints")
            for i in range(1, len(values)):
                if values[i] < values[i - 1]:
                    raise ValueError("marks must not decrease within a client")

    order_a = {}
    order_b = {}
    matched = True

    for field in fields:
        a_first = a[0][field]
        a_second = a[1][field]
        if a_first < a_second:
            a_order = (1, 2)
        elif a_first > a_second:
            a_order = (2, 1)
        else:
            a_order = None

        b_first = b[0][field]
        b_second = b[1][field]
        if b_first < b_second:
            b_order = (1, 2)
        elif b_first > b_second:
            b_order = (2, 1)
        else:
            b_order = None

        order_a[field] = a_order
        order_b[field] = b_order
        if a_order is None or b_order is None or a_order != b_order:
            matched = False

    body_gap_ns = (
        abs(a[0]["body"] - a[1]["body"]),
        abs(b[0]["body"] - b[1]["body"]),
    )
    return {
        "matched": matched,
        "order_a": order_a,
        "order_b": order_b,
        "body_gap_ns": body_gap_ns,
    }
