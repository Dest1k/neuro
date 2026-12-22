"""Check the exact stage command locally, before transport or consumption."""
import ast
import base64
import bz2
import hashlib
import json

from package_links import verify_package_links


def _unique_pairs(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate guest file")
    return result


def checked_stage(command, files, origin, config):
    """Bind the on-wire bytes to the release and the actual operation."""
    if len(command.encode("utf-8")) >= 60000:
        raise ValueError("stage too large")
    verify_package_links(files)
    tree = ast.parse(command)
    expected = dict(step="stage", origin=origin, floor=config["floor"],
                    reconciled=config["reconciled"], last_seen=config["last_seen"])
    fields = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if isinstance(target, ast.Name) and target.id in (*expected, "data"):
            if target.id in fields:
                raise ValueError("duplicate stage field")
            fields[target.id] = ast.literal_eval(node.value)
    blob = fields.pop("data", None)
    if type(blob) is not str or fields != expected:
        raise ValueError("stage binding mismatch")
    decoder = bz2.BZ2Decompressor()
    raw = decoder.decompress(base64.b85decode(blob), max_length=262144)
    if not decoder.eof or decoder.unused_data or not 0 < len(raw) < 262144:
        raise ValueError("invalid guest archive")
    entries = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
    if type(entries) is not dict or entries.keys() != origin["spec"].keys():
        raise ValueError("guest inventory mismatch")
    unpacked = {"release/stage.inc": files["release/stage.inc"]}
    for name, value in entries.items():
        key = "release/" + name
        if type(value) is not str or key not in files:
            raise ValueError("unexpected guest file")
        data = value.encode("utf-8")
        if data != files[key] or hashlib.sha256(data).hexdigest() != origin["spec"][name]:
            raise ValueError("guest bytes changed")
        unpacked[key] = data
    verify_package_links(unpacked)
    return command
