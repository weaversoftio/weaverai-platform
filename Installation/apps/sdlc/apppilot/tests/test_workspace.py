"""Workspace tools: narrow surface (no run_bash / export_archive) + file IO."""


async def test_no_run_bash_or_export_archive():
    from apppilot.tools import workspace

    assert not hasattr(workspace, "run_bash")
    assert not hasattr(workspace, "export_archive")


async def test_write_then_read_file(workspace_root, fake_ctx):
    from apppilot.tools import workspace

    await workspace._ensure_checked_out_empty("proj-a")
    result = await workspace.write_file("proj-a", "hello.txt", "hi there", fake_ctx)
    assert "wrote" in result
    content = await workspace.read_file("proj-a", "hello.txt", fake_ctx)
    assert content == "hi there"


async def test_write_creates_parent_dirs(workspace_root, fake_ctx):
    from apppilot.tools import workspace

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "src/nested/app.py", "x = 1\n", fake_ctx)
    content = await workspace.read_file("proj-a", "src/nested/app.py", fake_ctx)
    assert content == "x = 1\n"


async def test_edit_file_replaces_first_occurrence(workspace_root, fake_ctx):
    from apppilot.tools import workspace

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "app.py", "OLD\nOLD\n", fake_ctx)
    result = await workspace.edit_file("proj-a", "app.py", "OLD", "NEW", fake_ctx)
    assert result == "replaced 1 occurrence in app.py"
    content = await workspace.read_file("proj-a", "app.py", fake_ctx)
    assert content == "NEW\nOLD\n"


async def test_list_files_excludes_git_dir(workspace_root, fake_ctx):
    from apppilot.tools import workspace

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "app.py", "x\n", fake_ctx)
    files = await workspace.list_files("proj-a", ctx=fake_ctx)
    assert "app.py" in files
    assert not any(".git" in f for f in files)


async def test_path_traversal_is_rejected(workspace_root, fake_ctx):
    from apppilot.tools import workspace

    await workspace._ensure_checked_out_empty("proj-a")
    try:
        await workspace.read_file("proj-a", "../../etc/passwd", fake_ctx)
        assert False, "expected traversal to raise"
    except ValueError as e:
        assert "escapes workspace" in str(e)


async def test_commit_and_push_via_workspace_tool(workspace_root, bare_remote, fake_ctx, monkeypatch):
    from apppilot.tools import vcs, workspace

    monkeypatch.setattr(vcs, "_authed_url", lambda repo, token: str(bare_remote))
    monkeypatch.setattr(workspace, "GITEA_ORG", "apps")
    fake_ctx.set_state("gitea_pat", "session-pat")

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "app.py", "print(1)\n", fake_ctx)
    result = await workspace.commit_and_push("proj-a", "initial commit", ctx=fake_ctx)
    assert result["ok"] is True


async def test_commit_and_push_rebases_when_remote_moved(
    workspace_root, bare_remote, fake_ctx, monkeypatch, tmp_path
):
    import subprocess
    from apppilot.tools import vcs, workspace

    monkeypatch.setattr(vcs, "_authed_url", lambda repo, token: str(bare_remote))
    monkeypatch.setattr(workspace, "GITEA_ORG", "apps")
    fake_ctx.set_state("gitea_pat", "session-pat")

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "app.py", "one\n", fake_ctx)
    first = await workspace.commit_and_push("proj-a", "first", ctx=fake_ctx)
    assert first["ok"] is True

    other = tmp_path / "other"
    def git(args, cwd=other):
        p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
        assert p.returncode == 0, p.stderr or p.stdout
        return p

    git(["clone", "-b", "main", str(bare_remote), str(other)], cwd=tmp_path)
    git(["config", "user.email", "t@t.local"])
    git(["config", "user.name", "t"])
    (other / "remote-only.txt").write_text("from remote\n")
    git(["add", "-A"])
    git(["commit", "-m", "remote commit"])
    git(["push", "-u", "origin", "HEAD:main"])

    await workspace.write_file("proj-a", "local.txt", "from local\n", fake_ctx)
    second = await workspace.commit_and_push("proj-a", "local commit", ctx=fake_ctx)
    assert second.get("ok") is True, second
    local_ws = workspace_root / "proj-a"
    assert (local_ws / "local.txt").read_text() == "from local\n"
    assert (local_ws / "remote-only.txt").read_text() == "from remote\n"
