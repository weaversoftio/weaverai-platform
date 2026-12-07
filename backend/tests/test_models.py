from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.database import Base
from app import models


def _session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_mcp_entry_persists():
    s = _session()
    e = models.McpEntry(
        name="echo",
        version="0.1.0",
        kind="http",
        transport="http",
        image="ghcr.io/example/echo:0.1.0",
        manifest_json={"public": True, "tags": ["demo"]},
    )
    s.add(e); s.commit()
    got = s.query(models.McpEntry).first()
    assert got.name == "echo"
    assert got.manifest_json["public"] is True


def test_mcp_install_links_entry():
    s = _session()
    s.add(models.McpEntry(name="echo", version="0.1.0", kind="http", transport="http", image="x", manifest_json={}))
    s.commit()
    s.add(models.McpInstall(entry_name="echo", version="0.1.0", namespace="mcps", service_url="http://x.svc:8080", status="ready"))
    s.commit()
    assert s.query(models.McpInstall).first().entry_name == "echo"


def test_mcp_tool_and_audit():
    s = _session()
    s.add(models.McpEntry(name="echo", version="0.1.0", kind="http", transport="http", image="x", manifest_json={}))
    s.commit()
    inst = models.McpInstall(entry_name="echo", version="0.1.0", namespace="mcps", service_url="x", status="ready")
    s.add(inst); s.commit()
    s.add(models.McpTool(install_id=inst.id, tool_name="ping", schema_json={"type":"object"}, description="ping"))
    s.add(models.McpAuditLog(entry_name="echo", caller="admin", tool="ping", status_code=200, latency_ms=12))
    s.commit()
    assert s.query(models.McpTool).count() == 1
    assert s.query(models.McpAuditLog).count() == 1
