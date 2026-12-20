"""One isolated change to both local operator leases, not the source freshness rule."""
from pathlib import Path
import runpy

base = runpy.run_path(str(Path(__file__).with_name("preseal.py")))
text = base["load"]("lease.h", "b88d5562dc504341de7602bf1711c5ad2a8f3c875fedc036d19f72008e717f31")
Path("boundlab/lease.h").write_text(base["once"](text, "#define R7_TTL 700000000LL",
                                                   "#define R7_TTL 250000000LL"))
