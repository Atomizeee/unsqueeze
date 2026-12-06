"""Entry point used by PyInstaller to build the command-line tool."""

import sys

from unsqueeze.cli import main

if __name__ == "__main__":
    sys.exit(main())
