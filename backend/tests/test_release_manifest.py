from scripts.build_release import summarize_verification


def test_missing_native_build_cannot_mark_all_code_passed():
    report = summarize_verification(
        {"status": "passed"},
        [
            {"platform": "android", "status": "not_run"},
            {"platform": "ios", "status": "not_run"},
        ],
    )
    assert (
        report["code_checks"] == "passed"
        and not report["all_code_passed"]
        and not report["real_services_verified"]
    )
    assert report["native_builds"]["android"] == "not_run"


def test_failed_check_is_not_promoted_by_native_success():
    report = summarize_verification(
        {"status": "failed"},
        [
            {"platform": "android", "status": "passed"},
            {"platform": "ios", "status": "passed"},
        ],
    )
    assert not report["all_code_passed"]
