"""Stand-in for mklittlefs in tests: same command line, deterministic output."""

import sys
from pathlib import Path

args = sys.argv[1:]
opts = dict(zip(args[:-1:2], args[1:-1:2], strict=False))
out = Path(args[-1])
size = int(opts["-s"])
payload = b"".join(p.read_bytes() for p in sorted(Path(opts["-c"]).rglob("*")) if p.is_file())
if len(payload) > size:
    print("too big", file=sys.stderr)
    sys.exit(1)
out.write_bytes(b"LFS!" + payload + b"\xff" * (size - len(payload) - 4))
