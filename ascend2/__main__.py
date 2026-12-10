"""Allow execution via `python -m ascend2`."""

from __future__ import annotations

import sys

from ascend2.cli import main

if __name__ == "__main__":
    sys.exit(main())
