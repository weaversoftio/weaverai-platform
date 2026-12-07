"""Exercises devmcp/tools/vcs.py against a real local git repo (no Gitea needed —
git doesn't care whether the remote is a bare local repo or a real Gitea server)."""


async def test_init_local_creates_git_repo(tmp_path):
    from devmcp.tools import vcs

    target = tmp_path / "proj"
    target.mkdir()
    await vcs.init_local(target)
    assert (target / ".git").is_dir()


async def test_commit_and_push_roundtrip(tmp_path, bare_remote, monkeypatch):
    from devmcp.tools import vcs

    # _authed_url would normally build https://oauth2:<pat>@<gitea-host>/<repo>.git;
    # point it at the local bare repo instead so push/clone hit real git without a
    # live Gitea server.
    monkeypatch.setattr(vcs, "_authed_url", lambda repo, token: str(bare_remote))

    workdir = tmp_path / "work"
    workdir.mkdir()
    await vcs.init_local(workdir)
    (workdir / "app.py").write_text("print('hi')\n")

    result = await vcs.commit_and_push(str(workdir), "apps/demo", "initial commit", token="session-pat", branch="main")

    assert result["ok"] is True
    assert "sha" in result
    assert bare_remote.name in result["commit_url"] or "commit" in result["commit_url"]


async def test_commit_and_push_no_changes_is_noop(tmp_path, bare_remote, monkeypatch):
    from devmcp.tools import vcs

    monkeypatch.setattr(vcs, "_authed_url", lambda repo, token: str(bare_remote))

    workdir = tmp_path / "work"
    workdir.mkdir()
    await vcs.init_local(workdir)
    (workdir / "app.py").write_text("print('hi')\n")
    await vcs.commit_and_push(str(workdir), "apps/demo", "first commit", token="session-pat")

    result = await vcs.commit_and_push(str(workdir), "apps/demo", "no-op commit", token="session-pat")
    assert result == {"ok": True, "no_changes": True, "message": "no files changed"}


async def test_clone_into_scrubs_pat_from_errors(tmp_path, monkeypatch):
    """Unit-tests the scrub logic directly (via a stubbed _run) rather than
    depending on real git's error-message format — modern git already redacts
    credentials from its own stderr, so a live-git test would pass by accident
    even if the scrub code were deleted."""
    from devmcp.tools import vcs

    monkeypatch.setattr(vcs, "_authed_url", lambda repo, token: "https://oauth2:super-secret-pat@host/apps/demo.git")

    async def _fake_run(argv, cwd=None):
        return 1, "", "fatal: could not read from 'https://oauth2:super-secret-pat@host/apps/demo.git'"

    monkeypatch.setattr(vcs, "_run", _fake_run)

    target = tmp_path / "clone-target"
    try:
        await vcs.clone_into("apps/demo", target, token="super-secret-pat")
        assert False, "expected clone to raise on non-zero exit"
    except RuntimeError as e:
        assert "super-secret-pat" not in str(e)
        assert "***" in str(e)


async def test_clone_into_scrubs_token_from_stored_origin_url(tmp_path, monkeypatch):
    """clone_into must not leave the session PAT sitting in .git/config — nothing
    downstream (fetch/pull/push) reads origin's stored URL, they all build their
    own authed URL per call, so a leftover credential there is pure liability
    (readable forever via `git remote -v`, `cat .git/config`, or even
    read_file(project, ".git/config"), which — unlike list_files — doesn't
    filter out .git). Confirms clone_into still issues the authed URL to `git
    clone` itself (only the persisted origin gets scrubbed afterward, not the
    clone operation)."""
    from devmcp.tools import vcs

    seen_argvs = []

    async def _fake_run(argv, cwd=None):
        seen_argvs.append(argv)
        return 0, "", ""

    monkeypatch.setattr(vcs, "_run", _fake_run)
    monkeypatch.setattr(vcs, "GITEA_URL", "http://gitea.example")

    await vcs.clone_into("apps/demo", tmp_path / "clone-target", token="super-secret-pat")

    clone_argv = seen_argvs[0]
    assert "http://oauth2:super-secret-pat@gitea.example/apps/demo.git" in clone_argv

    scrub_argv = seen_argvs[1]
    assert scrub_argv[:4] == ["git", "remote", "set-url", "origin"]
    assert "super-secret-pat" not in scrub_argv[4]
    assert scrub_argv[4] == "http://gitea.example/apps/demo.git"


async def test_checkout_new_branch_switches_off_current_head(tmp_path):
    from devmcp.tools import vcs

    workdir = tmp_path / "work"
    workdir.mkdir()
    await vcs.init_local(workdir)
    (workdir / "app.py").write_text("x = 1\n")
    await vcs._run(["git", "add", "-A"], cwd=str(workdir))
    await vcs._run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "init"], cwd=str(workdir))

    result = await vcs.checkout_new_branch(str(workdir), "feature-x")
    assert result == {"branch": "feature-x", "created": True}
    info = await vcs.head_info(str(workdir))
    assert info["branch"] == "feature-x"


async def test_checkout_remote_branch_fetches_and_switches(tmp_path, bare_remote, monkeypatch):
    from devmcp.tools import vcs

    monkeypatch.setattr(vcs, "_authed_url", lambda repo, token: str(bare_remote))

    # Seed the bare remote with a "feature-x" branch distinct from main.
    seed = tmp_path / "seed"
    seed.mkdir()
    await vcs.init_local(seed)
    (seed / "app.py").write_text("print('v1')\n")
    await vcs.commit_and_push(str(seed), "apps/demo", "v1", token="session-pat", branch="main")
    await vcs._run(["git", "checkout", "-b", "feature-x"], cwd=str(seed))
    (seed / "app.py").write_text("print('feature')\n")
    await vcs.commit_and_push(str(seed), "apps/demo", "feature work", token="session-pat", branch="feature-x")

    workdir = tmp_path / "work"
    workdir.mkdir()
    await vcs.init_local(workdir)

    result = await vcs.checkout_remote_branch(str(workdir), "apps/demo", "session-pat", "feature-x")
    assert result == {"branch": "feature-x", "created": False}
    assert (workdir / "app.py").read_text() == "print('feature')\n"
    info = await vcs.head_info(str(workdir))
    assert info["branch"] == "feature-x"


async def test_checkout_remote_branch_scrubs_pat_from_fetch_errors(monkeypatch, tmp_path):
    from devmcp.tools import vcs

    monkeypatch.setattr(vcs, "_authed_url", lambda repo, token: "https://oauth2:super-secret-pat@host/apps/demo.git")

    async def _fake_run(argv, cwd=None):
        return 1, "", "fatal: could not read from 'https://oauth2:super-secret-pat@host/apps/demo.git'"

    monkeypatch.setattr(vcs, "_run", _fake_run)

    try:
        await vcs.checkout_remote_branch(str(tmp_path), "apps/demo", "super-secret-pat", "feature-x")
        assert False, "expected checkout_remote_branch to raise on fetch failure"
    except RuntimeError as e:
        assert "super-secret-pat" not in str(e)
        assert "***" in str(e)


async def test_status_reports_untracked_file(tmp_path):
    from devmcp.tools import vcs

    workdir = tmp_path / "work"
    workdir.mkdir()
    await vcs.init_local(workdir)
    (workdir / "app.py").write_text("print('hi')\n")

    out = await vcs.status(str(workdir))
    assert "app.py" in out


async def test_diff_shows_unstaged_change(tmp_path):
    from devmcp.tools import vcs

    workdir = tmp_path / "work"
    workdir.mkdir()
    await vcs.init_local(workdir)
    (workdir / "app.py").write_text("print('hi')\n")
    await vcs._run(["git", "add", "-A"], cwd=str(workdir))
    await vcs._run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "init"], cwd=str(workdir))
    (workdir / "app.py").write_text("print('bye')\n")

    out = await vcs.diff(str(workdir))
    assert "-print('hi')" in out
    assert "+print('bye')" in out


async def test_log_parses_commits_with_punctuation_in_message(tmp_path):
    from devmcp.tools import vcs

    workdir = tmp_path / "work"
    workdir.mkdir()
    await vcs.init_local(workdir)
    (workdir / "app.py").write_text("x = 1\n")
    await vcs._run(["git", "add", "-A"], cwd=str(workdir))
    await vcs._run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "fix: a|b - c:d"],
        cwd=str(workdir),
    )

    commits = await vcs.log(str(workdir), limit=5)
    assert len(commits) == 1
    assert commits[0]["message"] == "fix: a|b - c:d"
    assert commits[0]["author"] == "t"
    assert len(commits[0]["sha"]) == 40


async def test_head_info_returns_branch_and_sha(tmp_path):
    from devmcp.tools import vcs

    workdir = tmp_path / "work"
    workdir.mkdir()
    await vcs._run(["git", "init", "-b", "main"], cwd=str(workdir))
    (workdir / "app.py").write_text("x = 1\n")
    await vcs._run(["git", "add", "-A"], cwd=str(workdir))
    await vcs._run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "init"], cwd=str(workdir))

    info = await vcs.head_info(str(workdir))
    assert info["branch"] == "main"
    assert len(info["sha"]) == 40


async def test_head_info_on_unborn_branch_has_no_sha(tmp_path):
    """Regression test: init_local (project_create's pre-first-push state) leaves
    an unborn branch — rev-parse HEAD has nothing to resolve yet, so head_info
    must report sha=None instead of raising."""
    from devmcp.tools import vcs

    workdir = tmp_path / "work"
    workdir.mkdir()
    await vcs.init_local(workdir)

    info = await vcs.head_info(str(workdir))
    assert info["sha"] is None
    assert info["branch"]


async def test_pull_fetches_and_hard_resets_to_remote(tmp_path, bare_remote, monkeypatch):
    from devmcp.tools import vcs

    monkeypatch.setattr(vcs, "_authed_url", lambda repo, token: str(bare_remote))

    workdir = tmp_path / "work"
    workdir.mkdir()
    await vcs.init_local(workdir)
    (workdir / "app.py").write_text("print('v1')\n")
    push = await vcs.commit_and_push(str(workdir), "apps/demo", "v1", token="session-pat")
    assert push["ok"] is True

    # Simulate another session pushing v2 on top of v1 (a real clone, so the push
    # is a fast-forward — an unrelated `init_local` history would just be rejected
    # by the bare remote), while this workspace has stale local edits.
    other = await vcs.clone_into("apps/demo", tmp_path / "other", token="session-pat")
    (other / "app.py").write_text("print('v2')\n")
    push2 = await vcs.commit_and_push(str(other), "apps/demo", "v2", token="session-pat")
    assert push2["ok"] is True

    (workdir / "app.py").write_text("uncommitted local edit\n")
    result = await vcs.pull(str(workdir), "apps/demo", token="session-pat")

    assert result["ok"] is True
    assert (workdir / "app.py").read_text() == "print('v2')\n"


async def test_pull_scrubs_pat_from_fetch_errors(monkeypatch, tmp_path):
    from devmcp.tools import vcs

    monkeypatch.setattr(vcs, "_authed_url", lambda repo, token: "https://oauth2:super-secret-pat@host/apps/demo.git")

    async def _fake_run(argv, cwd=None):
        return 1, "", "fatal: could not read from 'https://oauth2:super-secret-pat@host/apps/demo.git'"

    monkeypatch.setattr(vcs, "_run", _fake_run)

    try:
        await vcs.pull(str(tmp_path), "apps/demo", token="super-secret-pat")
        assert False, "expected pull to raise on non-zero exit"
    except RuntimeError as e:
        assert "super-secret-pat" not in str(e)
        assert "***" in str(e)


async def test_commit_and_push_uses_distinct_token_per_call(tmp_path, bare_remote, monkeypatch):
    """Two sessions calling commit_and_push must build distinct authed URLs —
    the whole point of threading token explicitly instead of a shared module global."""
    from devmcp.tools import vcs

    seen_tokens = []

    def _fake_authed_url(repo, token):
        seen_tokens.append(token)
        return str(bare_remote)

    monkeypatch.setattr(vcs, "_authed_url", _fake_authed_url)

    workdir = tmp_path / "work"
    workdir.mkdir()
    await vcs.init_local(workdir)
    (workdir / "app.py").write_text("print('hi')\n")

    await vcs.commit_and_push(str(workdir), "apps/demo", "commit", token="token-a")
    assert seen_tokens == ["token-a"]
