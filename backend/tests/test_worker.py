def test_long_handler_renews_lease_and_stale_worker_cannot_renew(tmp_path):
    from backend.app.jobs import JobStore

    s = JobStore(tmp_path / "db")
    s.enqueue("long", "test", {}, now=0)
    job = s.claim_next("one", now=0, lease_seconds=10)
    assert s.renew(job["id"], "one", job["lease_token"], now=5, lease_seconds=10)
    assert s.claim_next("two", now=11, lease_seconds=10) is None
    replacement = s.claim_next("two", now=16, lease_seconds=10)
    assert replacement and not s.renew(
        job["id"], "one", job["lease_token"], now=17, lease_seconds=10
    )
