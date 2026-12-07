"""Test setup for apppilot: stubs `fastmcp` and puts src/ on sys.path
so `import apppilot` resolves without a package install step."""
import os
import sys
import tempfile
import types
from pathlib import Path

import pytest

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC_DIR))

# tools/workspace.py does `WORKSPACE_ROOT.mkdir(...)` at import time against the
# default "/workspace" (only writable inside the real container). Must be set
# before that module is ever imported.
os.environ.setdefault("WORKSPACE_ROOT", tempfile.mkdtemp(prefix="apppilot-test-workspace-"))


def _install_fastmcp_stub():
    if "fastmcp" in sys.modules:
        return

    stub = types.ModuleType("fastmcp")

    class FastMCP:
        def __init__(self, name):
            self.name = name
            self.tools = {}
            self.middleware = []

        def tool(self, fn):
            self.tools[fn.__name__] = fn
            return fn

        def add_middleware(self, middleware):
            self.middleware.append(middleware)

        def run(self, **kwargs):
            raise NotImplementedError("stub: not actually starting a server")

    class Context:
        pass

    stub.FastMCP = FastMCP
    stub.Context = Context
    sys.modules["fastmcp"] = stub

    middleware_mod = types.ModuleType("fastmcp.server.middleware")

    class Middleware:
        pass

    class MiddlewareContext:
        pass

    middleware_mod.Middleware = Middleware
    middleware_mod.MiddlewareContext = MiddlewareContext
    sys.modules["fastmcp.server.middleware"] = middleware_mod

    server_mod = types.ModuleType("fastmcp.server")
    server_mod.middleware = middleware_mod
    sys.modules["fastmcp.server"] = server_mod
    stub.server = server_mod

    exceptions_mod = types.ModuleType("fastmcp.exceptions")

    class McpError(Exception):
        def __init__(self, code=None, message=""):
            super().__init__(message)
            self.code = code
            self.message = message

    exceptions_mod.McpError = McpError
    sys.modules["fastmcp.exceptions"] = exceptions_mod
    stub.exceptions = exceptions_mod


_install_fastmcp_stub()

os.environ.setdefault("GITEA_URL", "http://gitea-http.platform.svc:3000")
os.environ.setdefault("WAIP_TOKEN", "test-token")
os.environ.setdefault("WAIP_BASE_URL", "http://weaverai-platform-backend.platform.svc:9000")


class _FakeContext:
    """Duck-typed stand-in for fastmcp.Context — tests call tool bodies directly."""

    def __init__(self):
        self._state = {}

    async def get_state(self, key):
        return self._state.get(key)

    def set_state(self, key, value):
        self._state[key] = value


@pytest.fixture
def fake_ctx():
    return _FakeContext()


@pytest.fixture
def workspace_root(tmp_path, monkeypatch):
    """Point tools/workspace.py's WORKSPACE_ROOT at a fresh tmp dir and reset its
    per-project registry."""
    from apppilot.tools import workspace

    root = tmp_path / "workspace"
    root.mkdir()
    monkeypatch.setattr(workspace, "WORKSPACE_ROOT", root)
    workspace._dirs.clear()
    workspace._locks.clear()
    return root


@pytest.fixture
def bare_remote(tmp_path):
    """A local bare git repo standing in for a Gitea-hosted one."""
    import subprocess

    remote_dir = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(remote_dir)], check=True, capture_output=True)
    return remote_dir
