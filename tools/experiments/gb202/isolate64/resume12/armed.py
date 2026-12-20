"""Ensure the feed starts after the one-time launch handshake in the fixture."""
from hashlib import sha256
from pathlib import Path

updates = {}
for name, digest, old, new in (
    ("controller.c", "4e9c076f630073818657e67a0b57af019639de0d99fde61cdc91af1125d49948",
     "    int s;NEED(waitpid(p,&s,0)==p&&s==0);",
     r'''    int s;NEED(waitpid(p,&s,0)==p&&s==0);
    long long admitted=ns(CLOCK_BOOTTIME);
    while(access(ROOT "consumed",F_OK)){
        NEED(errno==ENOENT&&ns(CLOCK_BOOTTIME)-admitted<500000000);
        usleep(5000);
    }
    printf("FEED handshake_ns=%lld\n",ns(CLOCK_BOOTTIME)-admitted);
    fflush(stdout);'''),
    ("supervisor.c", "caef1c3dc7651ca7b3b556b2fa4ed8caee88ac7c8ac6306c93c49b469fc10992",
     '''    CHECK(poll(&f,1,4000)==1&&receive(fd,&p,&client)==1&&*(char *)&p=='A');''',
     r'''    CHECK(poll(&f,1,4000)==1);
    int size=receive(fd,&p,&client);
    printf("OPEN packet_bytes=%d\n",size);
    CHECK(size==1&&*(char *)&p=='A');'''),
):
    path = Path("boundlab") / name
    if path.resolve() != Path.cwd() / path or sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit("unexpected base " + name)
    source = path.read_text()
    if source.count(old) != 1:
        raise SystemExit("unexpected template " + old)
    updates[path] = source.replace(old, new)
for path, source in updates.items():
    path.write_text(source)
