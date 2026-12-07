"""Exercises devmcp/tools/workspace.py's actual file/bash tool bodies directly
(bypassing the fastmcp stub's tool-call layer — mcp.tool just records the
functions, so calling them as plain async functions exercises identical logic).

The load-bearing thing under test here is the fix the design called for: no
global process-wide workspace dict (sdlc-agent's tools/coding.py has one, which
is a real cross-request clobbering bug once exposed as independent MCP tool
calls) — every call takes an explicit `project` and resolves state from a
per-project registry instead.
"""


async def test_write_then_read_file(workspace_root, fake_ctx):
    from devmcp.tools import workspace

    await workspace._ensure_checked_out_empty("proj-a")
    result = await workspace.write_file("proj-a", "hello.txt", "hi there", fake_ctx)
    assert "wrote" in result
    content = await workspace.read_file("proj-a", "hello.txt", fake_ctx)
    assert content == "hi there"


async def test_write_creates_parent_dirs(workspace_root, fake_ctx):
    from devmcp.tools import workspace

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "src/nested/app.py", "x = 1\n", fake_ctx)
    content = await workspace.read_file("proj-a", "src/nested/app.py", fake_ctx)
    assert content == "x = 1\n"


async def test_read_missing_file(workspace_root, fake_ctx):
    from devmcp.tools import workspace

    await workspace._ensure_checked_out_empty("proj-a")
    result = await workspace.read_file("proj-a", "does-not-exist.txt", fake_ctx)
    assert result == "<not a file: does-not-exist.txt>"


async def test_edit_file_replaces_first_occurrence(workspace_root, fake_ctx):
    from devmcp.tools import workspace

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "app.py", "OLD\nOLD\n", fake_ctx)
    result = await workspace.edit_file("proj-a", "app.py", "OLD", "NEW", fake_ctx)
    assert result == "replaced 1 occurrence in app.py"
    content = await workspace.read_file("proj-a", "app.py", fake_ctx)
    assert content == "NEW\nOLD\n"


async def test_edit_file_no_match(workspace_root, fake_ctx):
    from devmcp.tools import workspace

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "app.py", "hello\n", fake_ctx)
    result = await workspace.edit_file("proj-a", "app.py", "missing", "x", fake_ctx)
    assert "no match" in result


async def test_path_traversal_is_rejected(workspace_root, fake_ctx):
    from devmcp.tools import workspace

    await workspace._ensure_checked_out_empty("proj-a")
    try:
        await workspace.read_file("proj-a", "../../etc/passwd", fake_ctx)
        assert False, "expected traversal to raise"
    except ValueError as e:
        assert "escapes workspace" in str(e)


async def test_project_traversal_is_rejected(workspace_root, fake_ctx):
    """Regression test: `project` used to be joined into WORKSPACE_ROOT with zero
    validation, so a crafted project name (not just `path`) could escape the
    sandbox before `_safe_path`'s check ever ran."""
    from devmcp.tools import workspace

    for bad_project in ["../../etc", "/etc", "proj a", "PROJ-A", ""]:
        try:
            await workspace.read_file(bad_project, "passwd", fake_ctx)
            assert False, f"expected invalid project name to raise: {bad_project!r}"
        except ValueError as e:
            assert "invalid project name" in str(e)


async def test_list_files_excludes_git_dir(workspace_root, fake_ctx):
    from devmcp.tools import workspace

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "app.py", "x\n", fake_ctx)
    files = await workspace.list_files("proj-a", ctx=fake_ctx)
    assert "app.py" in files
    assert not any(".git" in f for f in files)


async def test_export_archive_round_trips_files_and_excludes_git(workspace_root, fake_ctx):
    """export_archive is the single-call alternative to N read_file round-trips
    (or shelling out with run_bash, which exposes git plumbing for no reason) —
    a client should be able to fully reconstruct the workspace from one call."""
    import base64
    import io
    import tarfile

    from devmcp.tools import workspace

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "app.py", "x = 1\n", fake_ctx)
    await workspace.write_file("proj-a", "src/nested/util.py", "y = 2\n", fake_ctx)

    result = await workspace.export_archive("proj-a", fake_ctx)
    assert result["project"] == "proj-a"
    assert result["filename"] == "proj-a.tar.gz"

    data = base64.b64decode(result["content_b64"])
    assert len(data) == result["size_bytes"]

    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        names = tar.getnames()
        assert "app.py" in names
        assert "src/nested/util.py" in names
        assert not any(".git" in n for n in names)
        assert tar.extractfile("app.py").read().decode() == "x = 1\n"


async def test_run_bash_executes_in_project_dir(workspace_root, fake_ctx):
    from devmcp.tools import workspace

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "marker.txt", "present\n", fake_ctx)
    result = await workspace.run_bash("proj-a", "cat marker.txt", ctx=fake_ctx)
    assert result["exit"] == 0
    assert "present" in result["stdout"]


async def test_run_bash_timeout(workspace_root, fake_ctx):
    from devmcp.tools import workspace

    await workspace._ensure_checked_out_empty("proj-a")
    result = await workspace.run_bash("proj-a", "sleep 5", ctx=fake_ctx, timeout_s=1)
    assert result["exit"] == -1
    assert "timeout" in result["stderr"]


async def test_two_projects_do_not_share_state(workspace_root, fake_ctx):
    """Regression test for the exact bug the design flagged: sdlc-agent's
    coding.py has one global `_active` dict, so two projects' tool calls would
    clobber each other. Here each project must resolve to its own directory."""
    from devmcp.tools import workspace

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace._ensure_checked_out_empty("proj-b")
    await workspace.write_file("proj-a", "shared-name.txt", "from a", fake_ctx)
    await workspace.write_file("proj-b", "shared-name.txt", "from b", fake_ctx)

    assert await workspace.read_file("proj-a", "shared-name.txt", fake_ctx) == "from a"
    assert await workspace.read_file("proj-b", "shared-name.txt", fake_ctx) == "from b"


async def test_commit_and_push_via_workspace_tool(workspace_root, bare_remote, fake_ctx, monkeypatch):
    from devmcp.tools import vcs, workspace

    monkeypatch.setattr(vcs, "_authed_url", lambda repo, token: str(bare_remote))
    monkeypatch.setattr(workspace, "GITEA_ORG", "apps")
    fake_ctx.set_state("gitea_pat", "session-pat")

    await workspace._ensure_checked_out_empty("proj-a")
    await workspace.write_file("proj-a", "app.py", "print(1)\n", fake_ctx)
    result = await workspace.commit_and_push("proj-a", "initial commit", ctx=fake_ctx)
    assert result["ok"] is True


async def test_ensure_checked_out_clones_with_session_token(workspace_root, fake_ctx, monkeypatch):
    """The lazy-clone path in _ensure_checked_out must use the token passed in,
    not a module-level constant — the whole point of per-session Gitea auth."""
    from devmcp.tools import vcs, workspace

    seen_tokens = []

    async def _fake_clone_into(repo, target_dir, token, branch="main"):
        seen_tokens.append(token)
        target_dir.mkdir(parents=True, exist_ok=True)
        return target_dir

    monkeypatch.setattr(vcs, "clone_into", _fake_clone_into)
    fake_ctx.set_state("gitea_pat", "session-pat")

    await workspace.read_file("proj-clone", "app.py", fake_ctx)
    assert seen_tokens == ["session-pat"]
