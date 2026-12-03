"""Single-host task executor. Ambiguous outcomes always reconcile before another write."""

import time
import uuid
from threading import Event, Thread


class TerminalJobError(Exception):
    """Known unsupported/configuration failure with no ambiguous remote side effect."""


class Worker:
    def __init__(self, store, handlers, *, worker_id=None, lease_seconds=300):
        if lease_seconds <= 0:
            raise ValueError("Lease must be positive")
        self.lease_seconds = lease_seconds
        self.store = store
        self.handlers = handlers
        self.worker_id = worker_id or uuid.uuid4().hex

    def run_once(self, *, now=None):
        clock = time.time if now is None else lambda: now
        job = self.store.claim_next(
            self.worker_id, now=clock(), lease_seconds=self.lease_seconds
        )
        if job is None:
            return False
        handler = self.handlers.get(job["kind"])
        if handler is None:
            self.store.fail(
                job["id"],
                self.worker_id,
                job["lease_token"],
                retryable=False,
                now=clock(),
            )
            return True
        heartbeat_stop = Event()

        def heartbeat():
            while not heartbeat_stop.wait(max(0.1, self.lease_seconds / 3)):
                try:
                    if not self.store.renew(
                        job["id"],
                        self.worker_id,
                        job["lease_token"],
                        lease_seconds=self.lease_seconds,
                    ):
                        return
                except Exception:
                    return

        thread = Thread(target=heartbeat, daemon=True)
        if now is None:
            thread.start()
        try:
            if job["state"] == "reconciling":
                result = handler.reconcile(job)
                if result is None:
                    self.store.fail(
                        job["id"],
                        self.worker_id,
                        job["lease_token"],
                        retryable=True,
                        uncertain=True,
                        now=clock(),
                    )
                    return True
                if result is not True and result is not False:
                    raise ValueError("Reconciliation must return True, False or None")
                if result is False:
                    handler.execute(job)
            else:
                handler.execute(job)
            self.store.finish(
                job["id"], self.worker_id, job["lease_token"], now=clock()
            )
        except TerminalJobError:
            self.store.fail(
                job["id"],
                self.worker_id,
                job["lease_token"],
                retryable=False,
                now=clock(),
            )
        except (TimeoutError, ConnectionError):
            self.store.fail(
                job["id"],
                self.worker_id,
                job["lease_token"],
                retryable=True,
                uncertain=True,
                now=clock(),
            )
        except Exception:
            # A handler may have performed a side effect before crashing.
            self.store.fail(
                job["id"],
                self.worker_id,
                job["lease_token"],
                retryable=True,
                uncertain=True,
                now=clock(),
            )
        finally:
            current = self.store.get(job["id"])
            if (
                current
                and current["state"] == "failed"
                and hasattr(handler, "on_terminal_failure")
            ):
                try:
                    handler.on_terminal_failure(job)
                except Exception:
                    pass  # Maintenance repairs persisted terminal intermediate states.
            heartbeat_stop.set()
            if thread.is_alive():
                thread.join(timeout=1)
        return True

    def run_forever(self, stop: Event, *, poll_seconds=2):
        if poll_seconds <= 0:
            raise ValueError("Polling interval must be positive")
        while not stop.is_set():
            if not self.run_once():
                stop.wait(poll_seconds)
