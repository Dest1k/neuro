"""Re-run the sealed controller fixtures without opening any remote connection."""
from pathlib import Path
from hashlib import sha256
import io
import os
import runpy
import subprocess
import sys

HERE = Path(__file__).resolve().parent
OLD = HERE.parent/"pair8"


class Stub:
    def __init__(self,cmd,limit):
        self.cmd = cmd
        self.limit = limit
        self.stdin = io.BytesIO()
        a,b = os.pipe()
        self.stdout = os.fdopen(a,"rb")
        os.write(b,b"R")
        os.close(b)
        self.stderr = io.BytesIO()
        self.returncode = None

    def poll(self):
        return self.returncode

    def kill(self):
        self.returncode = -9

    def wait(self,timeout):
        assert self.returncode is not None

    def communicate(self,input,timeout):
        assert timeout == self.limit+3
        assert int.from_bytes(input[:4],"big") == len(input)-68
        assert input[4:68] == sha256(input[68:]).hexdigest().encode()
        # The pinned CPU fixture provides a response or raises on loss.
        assert self.cmd[0].startswith("offline") and subprocess.run.__name__ in ("fake","lost")
        result = subprocess.run([self.cmd[0].replace("--timeout 21 ",f"--timeout {self.limit} ")],
                                input=input[68:],timeout=timeout)
        self.returncode = result.returncode
        return result.stdout,result.stderr


def main(root, private, bundle):
    assert sys.flags.isolated and sys.flags.dont_write_bytecode and __debug__
    src = (OLD/"check.py").read_bytes()
    assert sha256(src).hexdigest()=="4ecacbf83b006fe02018b566e0e083b1ff5a20203feddc176d585f15a90c8ccb"
    once = runpy.run_path(str(OLD/"assemble.py"))["once"]
    fix = once(src.decode(),"authority64/local13/pair8/bundle","authority64/local13/pair8b/bundle")
    assert fix.count("READY1")==2
    fix = fix.replace("READY1","READY2")
    fix = once(fix,'    if name == "test_flow.py":','''    if name == "check.py":
        assert text.count('builder["build"](') == 1
        text = text.replace('builder["build"](', 'new_build(')
        at = '    w = runpy.run_path(str(bundle/"wire.py"))'
        assert text.count(at) == 1
        text = text.replace(at,at+'\\n    w["exchange"].__globals__["channel"] = Stub')
        assert text.count('kwargs["timeout"] == limit+6') == 1
        text = text.replace('kwargs["timeout"] == limit+6','kwargs["timeout"] == limit+3')
    if name == "test_flow.py":''')
    fix = once(fix,'__name__="isolated")','__name__="isolated",new_build=new_build,Stub=Stub)')
    scope = dict(__file__=str(OLD/"check.py"),__name__="fixtures",Stub=Stub,
                 new_build=runpy.run_path(str(HERE/"assemble.py"))["build"])
    exec(compile(fix,"fixtures","exec"),scope)
    scope["check"](root,private,bundle)
    print("READY2 isolated controller passed")


if __name__ == "__main__":
    main(*map(Path,sys.argv[1:]))
