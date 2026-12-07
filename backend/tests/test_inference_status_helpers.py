from app.services.inference_service import pod_container_ready_counts


def test_pod_container_ready_counts_sums_ready_strings():
    pods = [
        {"ready": "0/1"},
        {"ready": "1/1"},
    ]
    assert pod_container_ready_counts(pods) == (1, 2)


def test_pod_container_ready_counts_empty():
    assert pod_container_ready_counts([]) == (0, 0)


def test_pod_container_ready_counts_fallback_when_unparseable():
    pods = [{"ready": "bad"}, {"ready": None}]
    # Unparseable rows skipped; with pods present and zero totals, fall back to len(pods).
    assert pod_container_ready_counts(pods) == (0, 2)
