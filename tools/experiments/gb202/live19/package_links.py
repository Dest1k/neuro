"""Verify references between finalized release files without importing them."""
import ast
import hashlib


def _literal(tree, name):
    """The package format requires exactly one simple, literal definition."""
    writes = [node for node in tree.body if isinstance(node, ast.Assign)
              and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
              and node.targets[0].id == name]
    if len(writes) != 1:
        raise ValueError("ambiguous package field " + name)
    return ast.literal_eval(writes[0].value)


def _require_assertion(statements, source, field):
    marker = ast.dump(ast.parse(source).body[0])
    if sum(ast.dump(node) == marker for node in statements
           if isinstance(node, ast.Assert)) != 1:
        raise ValueError("missing or inconsistent " + field)


def verify_package_links(files):
    """Check the final bytes after any transformation and before transport."""
    job_bytes = files["release/job.py"]
    job = ast.parse(job_bytes)
    responder = hashlib.sha256(files["release/responder52.py"]).hexdigest()
    if _literal(job, "REPLY_SHA") != responder:
        raise ValueError("responder digest mismatch")
    integrity, = [node for node in job.body if isinstance(node, ast.FunctionDef)
                  and node.name == "integrity"]
    _require_assertion(integrity.body, "assert sha(base / 'responder52.py') == REPLY_SHA",
                       "responder check")

    job_hash = hashlib.sha256(job_bytes).hexdigest()
    post = ast.parse(files["release/post.py"])
    _require_assertion(post.body, "assert __debug__ and src.resolve() == src and "
                       f"hashlib.sha256(src.read_bytes()).hexdigest() == {job_hash!r}",
                       "job digest")

    expected = _literal(job, "expected")
    stage = _literal(ast.parse(files["release/stage.inc"]), "expect")
    fields = {"APPGEN", "PROXY", "app_hash", "boot", "file", "group_end",
              "instance", "profile", "services"}
    if (type(stage) is not dict or type(expected) is not dict or set(stage) != fields
            or not fields <= expected.keys() or _literal(job, "NEW") != stage["app_hash"]
            or any(type(stage[k]) is not type(expected[k]) or stage[k] != expected[k]
                   for k in fields)):
        raise ValueError("stage binding mismatch")
