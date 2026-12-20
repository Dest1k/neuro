"""Read back the sole existing launch in the disposable guest. Never repeat it."""
from hashlib import sha256
from pathlib import Path

updates = {}
for name, digest, pairs in (
    ("boundlab/guest-check", "48e53059e649dd6f7adf9fd8b862daf3cf809b85bd21844425f29588cf256d45", [
        ('''  ctl start qstock.service
  [ -f /run/qual3/taken ] && [ ! -e /run/qual3/next ] || exit 98''',
         '''  ctl start qstock.service
  if [ -f /run/qual3/taken ];then echo 'START immediate=1';else echo 'START immediate=0';fi'''),
    ]),
    ("boundlab/supervisor.c", "a76c0733b9ed5c09178158f1a898085b7449e2c94171805b685f1a986625ca41", [
        ('    step("ordinary");', r'''    long long decision=ns(CLOCK_BOOTTIME);
    step("ordinary");
    for(;;){
        continuous();
        long long age=ns(CLOCK_BOOTTIME)-decision;
        CHECK(age>0&&age<1300000000LL);
        struct stat st;
        if(!access(ROOT "taken",F_OK)&&access(ROOT "next",F_OK)&&errno==ENOENT
           &&!lstat("/run/chrony/iso.sock",&st)&&S_ISSOCK(st.st_mode)){
            printf("START receipt_age_ns=%lld\n",age);break;
        }
        usleep(10000);
    }'''),
    ]),
    ("boundlab/run.sh", "10bf1f50aa323aecf1885893d340c98b73e3e5a8ca6659fe2cf3372ccc1b7e9b", [
        (' > "$root/usr/lib/systemd/system/qstock.service"',
         ' > "$root/usr/lib/systemd/system/qstock.service"\nchmod 644 "$root/usr/lib/systemd/system/qstock.service"'),
    ]),
):
    path = Path(name)
    if path.resolve() != Path.cwd() / path or sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit("unexpected base " + name)
    source = path.read_text()
    for old, new in pairs:
        if source.count(old) != 1:
            raise SystemExit("unexpected template " + old)
        source = source.replace(old, new)
    updates[path] = source
for path, source in updates.items():
    path.write_text(source)
