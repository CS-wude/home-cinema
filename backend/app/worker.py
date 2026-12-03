"""Single-host task executor. Ambiguous outcomes always reconcile before another write."""

import time
import uuid
from threading import Event


class Worker:
    def __init__(self, store, handlers, *, worker_id=None):
        self.store = store
        self.handlers = handlers
        self.worker_id = worker_id or uuid.uuid4().hex

    def run_once(self, *, now=None):
        clock = time.time if now is None else lambda: now
        job = self.store.claim_next(self.worker_id, now=clock())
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
        return True

    def run_forever(self, stop: Event, *, poll_seconds=2):
        if poll_seconds <= 0:
            raise ValueError("Polling interval must be positive")
        while not stop.is_set():
            if not self.run_once():
                stop.wait(poll_seconds)
