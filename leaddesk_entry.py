from __future__ import annotations

import multiprocessing

from leaddesk.main import cli


if __name__ == "__main__":
    multiprocessing.freeze_support()
    cli()
