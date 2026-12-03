#!/usr/bin/env python3
"""Explicit single-host worker for subscription synchronization."""

import argparse
import errno
import os
import signal
import sys
from pathlib import Path
from threading import Event, Thread

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

from backend.app.config import Settings, current_settings
from backend.app.engines.handler import SyncSubscriptionHandler
from backend.app.personal import PersonalStore
from backend.app.offline import OfflineStore, OfflineHandler
from backend.app.reconcile import Maintenance
from backend.app.transfers import TransferHandler
from backend.app.worker import Worker


def acquire_lock(lock):
    if os.name == "nt":
        import msvcrt

        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN):
                raise
            raise BlockingIOError from exc
    else:
        import fcntl

        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--once", action="store_true", help="Handle at most one available job"
    )
    mode.add_argument("--loop", action="store_true", help="Poll until interrupted")
    mode.add_argument(
        "--maintain-once",
        action="store_true",
        help="Run one maintenance cycle without claiming jobs",
    )
    parser.add_argument("--lease-seconds", type=int, default=300)
    parser.add_argument("--env", type=Path, default=Path.cwd() / ".env")
    args = parser.parse_args()
    if args.lease_seconds <= 0:
        parser.error("--lease-seconds must be positive")
    load_dotenv(args.env)
    settings = Settings.from_env()
    db = settings.database_path.resolve()
    db.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(
        db.with_suffix(db.suffix + ".worker.lock"), os.O_CREAT | os.O_RDWR, 0o600
    )
    with os.fdopen(descriptor, "r+b") as lock:
        try:
            acquire_lock(lock)
        except BlockingIOError:
            parser.exit(1, "A worker already holds the database process lock.\n")
        token = current_settings.set(settings)
        try:
            store = PersonalStore(db)
            worker = Worker(
                store,
                {
                    "sync_subscription": SyncSubscriptionHandler(store),
                    "offline_prepare": OfflineHandler(OfflineStore(db)),
                    "source_transfer": TransferHandler(settings),
                },
                lease_seconds=args.lease_seconds,
            )
            maintenance = Maintenance(store)
            if args.once:
                worker.run_once()
                return
            if args.maintain_once:
                maintenance.tick()
                return
            stop = Event()
            signal.signal(signal.SIGINT, lambda *_: stop.set())
            signal.signal(signal.SIGTERM, lambda *_: stop.set())

            def maintain():
                context = current_settings.set(settings)
                try:
                    while not stop.is_set():
                        try:
                            maintenance.tick()
                        except Exception:
                            print(
                                "Maintenance unavailable; retrying next interval",
                                file=sys.stderr,
                            )
                        stop.wait(settings.worker_poll_seconds)
                finally:
                    current_settings.reset(context)

            maintenance_thread = Thread(
                target=maintain, daemon=True, name="cinema-maintenance"
            )
            maintenance_thread.start()
            try:
                worker.run_forever(stop, poll_seconds=settings.worker_poll_seconds)
            finally:
                stop.set()
                maintenance_thread.join(timeout=2)

        finally:
            current_settings.reset(token)


if __name__ == "__main__":
    main()
