"""One pure ordering change in the TCG guest. The process set and tests stay fixed."""
from pathlib import Path
import runpy

base = runpy.run_path(str(Path(__file__).with_name("preseal.py")))
text = base["load"]("fence.c", "f6ff6ecd3a5886a2bca3283b60972c95b04f1c480b3b2ee30e598f9f366e2749")
ticket = "    if(!baseline&&sealed_opener(p))return 1;\n"
kernel = '    if(end && sscanf(end+1," %*c %*d %*d %*d %*d %*d %lu",&flags)==1 && (flags&0x200000))return 1;\n'
Path("boundlab/fence.c").write_text(base["once"](text, ticket+kernel, kernel+ticket))
