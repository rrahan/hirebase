"""Allow running via `python -m workday_discovery`."""

from workday_discovery.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
