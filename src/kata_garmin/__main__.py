import sys

if sys.version_info < (3, 11):
    sys.exit(f"kata-garmin needs Python 3.11 or later; {sys.executable} is {sys.version.split()[0]}")

from .cli import main  # noqa: E402

sys.exit(main())
