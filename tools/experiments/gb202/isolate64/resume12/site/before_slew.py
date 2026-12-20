"""Move mask installation to the launch handshake. Log RAW failures before aborting."""
from pathlib import Path
import runpy

once = runpy.run_path(str(Path(__file__).with_name("preseal.py")))["once"]
p = Path("boundlab/supervisor.c")
text = once(p.read_text(), '    step("start");slew();', '''    step("start");
    long long admitted=r7_now();
    while(access("/run/chrony/iso.sock",F_OK)){
        CHECK(errno==ENOENT&&r7_now()-admitted<NS);
        usleep(2000);
    }
    struct timex pre={0};
    CHECK(adjtimex(&pre)==TIME_ERROR&&pre.tick==10000&&pre.freq==0);
''')
text = once(text, '    observe_rate("active",6*NS);', r'''    struct timex post={0};
    CHECK(adjtimex(&post)==TIME_ERROR&&post.tick==10000&&post.freq==0);
    printf("MASK_AT_BASE before=%ld after=%ld\n",pre.tick,post.tick);
    slew();
    observe_rate("active",6*NS);''')
text = once(text, '    CHECK(p.b>=p.close&&p.close>=p.a&&p.b-p.a<500000);',
            r'''    if(!(p.b>=p.close&&p.close>=p.a&&p.b-p.a<500000))
        printf("RAW_REFUSED first=%lld second=%lld span=%lld\n",p.close-p.a,p.b-p.close,p.b-p.a);
    CHECK(p.b>=p.close&&p.close>=p.a&&p.b-p.a<500000);''')
p.write_text(text)
