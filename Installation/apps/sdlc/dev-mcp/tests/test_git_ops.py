"""Exercises devmcp/tools/git_ops.py's first-class git tools directly (bypassing
the fastmcp stub's tool-call layer, same approach as test_workspace.py)."""


async def test_git_status_reports_untracked_file(workspace_root, fake_ctx):
    from devmcp.tools import git_ops, workspace

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "app.py", "x = 1\n", fake_ctx)

    out = await git_ops.git_status("proj-a", fake_ctx)
    assert "app.py" in out


async def test_git_diff_shows_unstaged_change(workspace_root, fake_ctx):
    from devmcp.tools import git_ops, vcs, workspace

    await workspace._ensure_checked_out_empty("proj-a")
    base = workspace.WORKSPACE_ROOT / "proj-a"
    (base / "app.py").write_text("print('hi')\n")
    await vcs._run(["git", "add", "-A"], cwd=str(base))
    await vcs._run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "init"], cwd=str(base))
    await workspace.write_file("proj-a", "app.py", "print('bye')\n", fake_ctx)

    out = await git_ops.git_diff("proj-a", fake_ctx)
    assert "-print('hi')" in out
    assert "+print('bye')" in out


async def test_git_diff_scopes_to_path(workspace_root, fake_ctx):
    from devmcp.tools import git_ops, vcs, workspace

    await workspace._ensure_checked_out_empty("proj-a")
    base = workspace.WORKSPACE_ROOT / "proj-a"
    (base / "a.py").write_text("a = 1\n")
    (base / "b.py").write_text("b = 1\n")
    await vcs._run(["git", "add", "-A"], cwd=str(base))
    await vcs._run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "init"], cwd=str(base))
    await workspace.write_file("proj-a", "a.py", "a = 2\n", fake_ctx)
    await workspace.write_file("proj-a", "b.py", "b = 2\n", fake_ctx)

    out = await git_ops.git_diff("proj-a", fake_ctx, path="a.py")
    assert "a.py" in out
    assert "b.py" not in out


async def test_git_log_returns_recent_commits(workspace_root, fake_ctx):
    from devmcp.tools import git_ops, vcs, workspace

    await workspace._ensure_checked_out_empty("proj-a")
    base = workspace.WORKSPACE_ROOT / "proj-a"
    (base / "app.py").write_text("x = 1\n")
    await vcs._run(["git", "add", "-A"], cwd=str(base))
    await vcs._run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "init commit"], cwd=str(base))

    commits = await git_ops.git_log("proj-a", fake_ctx)
    assert len(commits) == 1
    assert commits[0]["message"] == "init commit"


async def test_git_pull_updates_workspace_and_discards_local_edit(workspace_root, bare_remote, fake_ctx, monkeypatch):
    from devmcp.tools import git_ops, vcs, workspace

    monkeypatch.setattr(vcs, "_authed_url", lambda repo, token: str(bare_remote))
    monkeypatch.setattr(workspace, "GITEA_ORG", "apps")
    fake_ctx.set_state("gitea_pat", "session-pat")

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "app.py", "print('v1')\n", fake_ctx)
    push = await workspace.commit_and_push("proj-a", "v1", ctx=fake_ctx)
    assert push["ok"] is True

    # Another checkout of the same repo pushes v2 on top.
    other = await vcs.clone_into("apps/proj-a", workspace.WORKSPACE_ROOT.parent / "other", token="session-pat")
    (other / "app.py").write_text("print('v2')\n")
    push2 = await vcs.commit_and_push(str(other), "apps/proj-a", "v2", token="session-pat")
    assert push2["ok"] is True

    await workspace.write_file("proj-a", "app.py", "uncommitted local edit\n", fake_ctx)
    result = await git_ops.git_pull("proj-a", fake_ctx)

    assert result["ok"] is True
    assert await workspace.read_file("proj-a", "app.py", fake_ctx) == "print('v2')\n"


async def test_git_clone_is_noop_when_already_checked_out(workspace_root, fake_ctx):
    from devmcp.tools import git_ops, workspace

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "marker.txt", "present\n", fake_ctx)

    result = await git_ops.git_clone("proj-a", fake_ctx)
    assert result["project"] == "proj-a"
    # The pre-existing checkout (with its uncommitted marker.txt) must survive —
    # force=False must never wipe an existing workspace.
    assert (workspace.WORKSPACE_ROOT / "proj-a" / "marker.txt").is_file()


async def test_git_clone_force_reclones(workspace_root, bare_remote, fake_ctx, monkeypatch):
    from devmcp.tools import git_ops, vcs, workspace

    monkeypatch.setattr(vcs, "_authed_url", lambda repo, token: str(bare_remote))
    monkeypatch.setattr(workspace, "GITEA_ORG", "apps")
    fake_ctx.set_state("gitea_pat", "session-pat")

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "app.py", "print('v1')\n", fake_ctx)
    await workspace.commit_and_push("proj-a", "v1", ctx=fake_ctx)
    await workspace.write_file("proj-a", "stray.txt", "local only\n", fake_ctx)

    result = await git_ops.git_clone("proj-a", fake_ctx, force=True)

    assert result["project"] == "proj-a"
    assert "sha" in result
    # force=True must discard the prior checkout (and its uncommitted stray file)
    # and clone fresh from Gitea.
    assert not (workspace.WORKSPACE_ROOT / "proj-a" / "stray.txt").exists()
    assert (workspace.WORKSPACE_ROOT / "proj-a" / "app.py").read_text() == "print('v1')\n"


async def test_git_clone_rejects_invalid_project_name(workspace_root, fake_ctx):
    from devmcp.tools import git_ops

    try:
        await git_ops.git_clone("../../etc", fake_ctx)
        assert False, "expected invalid project name to raise"
    except ValueError as e:
        assert "invalid project name" in str(e)
