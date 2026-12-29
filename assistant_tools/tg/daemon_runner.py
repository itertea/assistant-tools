"""Entry point for daemon subprocess. Run with: python -m assistant_tools.tg.daemon_runner"""
import asyncio
import argparse
from pathlib import Path

from assistant_tools.config import load_config
from assistant_tools.tg.config import resolve_tg_config
from assistant_tools.tg.daemon import run_daemon


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path)
    parser.add_argument("--profile")
    args = parser.parse_args()
    config = resolve_tg_config(load_config(args.config), args.profile)
    asyncio.run(run_daemon(config, recover=True))


if __name__ == "__main__":
    main()
