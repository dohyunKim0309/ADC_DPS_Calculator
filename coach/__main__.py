"""``python -m coach`` 진입점 → ``coach.app.main``."""
import sys

from coach.app import main

if __name__ == "__main__":
    sys.exit(main())
