"""Anonymous sender evidence for an open-service check. No GPU admission."""

from residue_observation import check_service


def sender_flags(host_table, backend, container, readers, proxies, endpoint):
    """Use only the original table and two existing sets per role."""
    rows = host_table.splitlines()
    if not rows or rows[0].split()[:4] != ["sl", "local_address", "rem_address", "st"]:
        raise ValueError("invalid table header")
    flags = []
    for line in rows[1:]:
        fields = line.split()
        if len(fields) < 10:
            raise ValueError("short row")
        if fields[3] == "06":
            continue
        target = endpoint(fields[2])
        if target == (backend, 30000):
            before, after = readers
        elif target == (container, 30000):
            before, after = proxies
        else:
            continue
        inode = int(fields[9])
        flags.append([inode > 0 and inode in before, inode > 0 and inode in after])
    return flags


def require_observation(row, flags):
    """Every observed sender must have both bits, including early samples."""
    level = check_service(row)
    if level != "paired" or row["paired"] is not True:
        raise ValueError("incomplete direct path")
    if type(flags) is not list or len(flags) != len(row["reads"]):
        raise ValueError("missing sender evidence")
    for sample in flags:
        if type(sample) is not list:
            raise ValueError("invalid sender sample")
        for pair in sample:
            if type(pair) is not list or len(pair) != 2 or not all(v is True for v in pair):
                raise ValueError("unverified sender")
    return level
