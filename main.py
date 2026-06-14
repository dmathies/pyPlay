from __future__ import annotations

import logging
import sys

from app_cli import configure_platform_environment, parse_cli_options


def configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    options = parse_cli_options(sys.argv[1:] if argv is None else argv)
    configure_platform_environment()

    from playback_app import PyPlayApplication

    app = PyPlayApplication(options)
    return app.run()


if __name__ == "__main__":
    raise SystemExit(main())
