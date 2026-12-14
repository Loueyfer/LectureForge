"""Standalone background worker:  python -m app.worker"""

from __future__ import annotations

import asyncio
import logging
import signal

from app.core.config import get_settings
from app.db.session import dispose_engine
from app.services.jobs import Worker


async def main() -> None:
    logging.basicConfig(level=get_settings().log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    worker = Worker()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, worker.stop)
        except NotImplementedError:  # Windows
            pass
    try:
        await worker.run()
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
