from __future__ import annotations

from scripts.build_standalone import build_standalone


def main() -> int:
    return build_standalone()


if __name__ == "__main__":
    raise SystemExit(main())
