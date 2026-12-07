import json

import respx

from devmcp.tools import gitea_repo, gitea_review


async def test_pr_diff_fetches_unified_diff(fake_ctx):
    fake_ctx.set_state("gitea_pat", "session-pat")
    async with respx.mock(assert_all_called=True) as router:
        route = router.get(f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/pulls/3.diff").respond(
            200, text="diff --git a/x b/x\n"
        )
        result = await gitea_review.gitea_pr_diff("todo-app", 3, fake_ctx)
    assert result == "diff --git a/x b/x\n"
    assert route.calls.last.request.headers["authorization"] == "token session-pat"


async def test_list_changed_files(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/pulls/3/files").respond(
            200,
            json=[{"filename": "a.py", "status": "modified", "additions": 2, "deletions": 1}],
        )
        result = await gitea_review.gitea_list_changed_files("todo-app", 3, fake_ctx)
    assert result == [{"filename": "a.py", "status": "modified", "additions": 2, "deletions": 1}]


async def test_get_file(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        route = router.get(f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/raw/src/app.py").respond(
            200, text="x = 1\n"
        )
        result = await gitea_review.gitea_get_file("todo-app", "src/app.py", "main", fake_ctx)
    assert result == "x = 1\n"
    assert route.calls.last.request.url.params["ref"] == "main"


async def test_post_comment(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        router.post(f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/issues/3/comments").respond(
            200, json={"id": 7, "html_url": "http://x/comments/7"}
        )
        result = await gitea_review.gitea_post_comment("todo-app", 3, "looks good", fake_ctx)
    assert result == {"id": 7, "url": "http://x/comments/7"}


async def test_set_labels(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        router.put(f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/issues/3/labels").respond(200)
        result = await gitea_review.gitea_set_labels("todo-app", 3, ["needs-review"], fake_ctx)
    assert result == {"applied": ["needs-review"]}


async def test_open_issue(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        router.post(f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/issues").respond(
            200, json={"number": 5, "html_url": "http://x/issues/5"}
        )
        result = await gitea_review.gitea_open_issue("todo-app", "bug", "it broke", ["bug"], fake_ctx)
    assert result == {"number": 5, "url": "http://x/issues/5"}


async def test_issue_list_filters_to_issues_only(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        route = router.get(f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/issues").respond(
            200, json=[{"number": 5, "title": "bug", "state": "open", "html_url": "http://x/issues/5"}]
        )
        result = await gitea_review.gitea_issue_list("todo-app", fake_ctx)
    assert result == [{"number": 5, "title": "bug", "state": "open", "url": "http://x/issues/5"}]
    assert route.calls.last.request.url.params["type"] == "issues"
    assert route.calls.last.request.url.params["state"] == "open"


async def test_issue_close(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        route = router.patch(f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/issues/5").respond(200)
        result = await gitea_review.gitea_issue_close("todo-app", 5, fake_ctx)
    assert result == {"number": 5, "state": "closed"}
    assert json.loads(route.calls.last.request.content) == {"state": "closed"}


async def test_branches_list(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/branches").respond(
            200,
            json=[
                {"name": "main", "commit": {"id": "abc123"}, "protected": True},
                {"name": "feature-x", "commit": {"id": "def456"}, "protected": False},
            ],
        )
        result = await gitea_review.gitea_branches_list("todo-app", fake_ctx)
    assert result == [
        {"name": "main", "sha": "abc123", "protected": True},
        {"name": "feature-x", "sha": "def456", "protected": False},
    ]


async def test_pr_create(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        route = router.post(f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/pulls").respond(
            200, json={"number": 9, "html_url": "http://x/pulls/9"}
        )
        result = await gitea_review.gitea_pr_create("todo-app", "add feature", "feature-x", "main", "body text", fake_ctx)
    assert result == {"number": 9, "url": "http://x/pulls/9"}
    assert json.loads(route.calls.last.request.content) == {
        "title": "add feature",
        "head": "feature-x",
        "base": "main",
        "body": "body text",
    }


async def test_pr_list(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        route = router.get(f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/pulls").respond(
            200,
            json=[
                {
                    "number": 9,
                    "title": "add feature",
                    "state": "open",
                    "head": {"ref": "feature-x"},
                    "base": {"ref": "main"},
                    "html_url": "http://x/pulls/9",
                }
            ],
        )
        result = await gitea_review.gitea_pr_list("todo-app", fake_ctx)
    assert result == [
        {
            "number": 9,
            "title": "add feature",
            "head": "feature-x",
            "base": "main",
            "state": "open",
            "url": "http://x/pulls/9",
        }
    ]
    assert route.calls.last.request.url.params["state"] == "open"


async def test_pr_view(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/pulls/9").respond(
            200,
            json={
                "number": 9,
                "title": "add feature",
                "state": "open",
                "merged": False,
                "mergeable": True,
                "head": {"ref": "feature-x"},
                "base": {"ref": "main"},
                "html_url": "http://x/pulls/9",
            },
        )
        result = await gitea_review.gitea_pr_view("todo-app", 9, fake_ctx)
    assert result == {
        "number": 9,
        "title": "add feature",
        "state": "open",
        "merged": False,
        "mergeable": True,
        "head": "feature-x",
        "base": "main",
        "url": "http://x/pulls/9",
    }


async def test_pr_merge(fake_ctx):
    async with respx.mock(assert_all_called=True) as router:
        route = router.post(f"{gitea_repo.GITEA_URL}/api/v1/repos/{gitea_repo.ORG}/todo-app/pulls/9/merge").respond(200)
        result = await gitea_review.gitea_pr_merge("todo-app", 9, fake_ctx, merge_method="squash")
    assert result == {"number": 9, "merged": True, "method": "squash"}
    assert json.loads(route.calls.last.request.content) == {"Do": "squash"}
