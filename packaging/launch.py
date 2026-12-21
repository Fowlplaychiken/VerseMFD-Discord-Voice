"""Launch the companion next to the unchanged embedded Python runtime."""

from pathlib import Path
import sys


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    wheel = root / "vendor" / "websockets-16.1.1-py3-none-any.whl"
    sys.dont_write_bytecode = True
    sys.path.extend((str(root), str(wheel)))

    from discord_voice.__main__ import main

    raise SystemExit(main())
