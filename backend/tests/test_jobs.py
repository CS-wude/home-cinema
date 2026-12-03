import pytest


def test_crash_after_remote_accept_reconciles_once(tmp_path):
    from backend.app.jobs import JobStore

    store = JobStore(tmp_path / "db.sqlite")
    one = store.enqueue("media:1", "download", {"media": 1}, now=0)
    assert store.enqueue("media:1", "download", {"media": 1}, now=1)["id"] == one["id"]
    lease = store.claim_next("worker-1", now=2, lease_seconds=10)
    assert lease["state"] == "running"
    assert store.claim_next("worker-2", now=5) is None
    resumed = JobStore(tmp_path / "db.sqlite").claim_next("worker-2", now=13)
    assert resumed["id"] == one["id"] and resumed["state"] == "reconciling"
    assert not store.finish(one["id"], "worker-1", lease["lease_token"], now=14)
    assert store.finish(one["id"], "worker-2", resumed["lease_token"], now=14)
    assert store.get(one["id"])["state"] == "succeeded"
    assert len(store.events()) == 1


def test_cancelled_job_does_not_revive_and_conflicting_intent_rejected(tmp_path):
    from backend.app.jobs import JobStore

    store = JobStore(tmp_path / "db.sqlite")
    job = store.enqueue("key", "import", {"value": 1}, now=0)
    with pytest.raises(ValueError, match="different"):
        store.enqueue("key", "import", {"value": 2}, now=1)
    assert store.cancel(job["id"])
    assert store.claim_next("worker", now=100) is None


def test_retry_wait_and_unknown_payload_version(tmp_path):
    from backend.app.jobs import JobStore

    store = JobStore(tmp_path / "db.sqlite")
    job = store.enqueue("key", "read", {}, now=0)
    claimed = store.claim_next("worker", now=1)
    assert store.fail(
        job["id"], "worker", claimed["lease_token"], retryable=True, now=2
    )
    assert store.claim_next("worker", now=3) is None
    assert store.claim_next("worker", now=10)["state"] == "running"
    store.enqueue("future", "read", {}, payload_version=99, now=20)
    assert store.claim_next("new", now=21) is None
    assert store.get_by_operation("future")["state"] == "failed"


def test_worker_timeout_reconciles_instead_of_reexecuting(tmp_path):
    from backend.app.jobs import JobStore
    from backend.app.worker import Worker

    store = JobStore(tmp_path / "db.sqlite")
    store.enqueue("remote:1", "write", {}, now=0)

    class Handler:
        writes = 0

        def execute(self, job):
            self.writes += 1
            raise TimeoutError("accepted but reply lost")

        def reconcile(self, job):
            return True

    handler = Handler()
    worker = Worker(store, {"write": handler}, worker_id="worker")
    assert worker.run_once(now=1)
    assert store.get_by_operation("remote:1")["needs_reconcile"] == 1
    assert worker.run_once(now=10)
    assert handler.writes == 1
    assert store.get_by_operation("remote:1")["state"] == "succeeded"


def test_terminal_failure_never_retries(tmp_path):
    from backend.app.jobs import JobStore
    from backend.app.worker import Worker, TerminalJobError

    store = JobStore(tmp_path / "db.sqlite")
    job = store.enqueue("unsupported", "write", {}, now=0)

    class Handler:
        def execute(self, job):
            raise TerminalJobError("unsupported")

    worker = Worker(store, {"write": Handler()}, lease_seconds=300)
    worker.run_once(now=1)
    assert store.get(job["id"])["state"] == "failed"
    assert store.claim_next("other", now=1000) is None
