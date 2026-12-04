"""Run the job worker as its own process: python -m app.run_worker.

The API then runs with RUN_JOB_WORKER=false, so a long extraction never
slows down web requests.
"""

import logging
import signal

from prometheus_client import start_http_server

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import engine
from app.services import worker

logger = logging.getLogger(__name__)
CHECK_SECONDS = 5


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    start_http_server(settings.worker_metrics_port, addr="127.0.0.1")
    lock = worker.hold_worker_lock(engine)
    stop = worker.start_worker()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    logger.info("Worker started")
    # Jobs cut off by stopping go back in the queue on the next start.
    while not stop.wait(CHECK_SECONDS):
        if not worker.threads_alive():
            # Exit so systemd starts a fresh worker.
            logger.error("A worker thread died; exiting")
            raise SystemExit(1)
    lock.close()
    logger.info("Worker stopped")


if __name__ == "__main__":
    main()
