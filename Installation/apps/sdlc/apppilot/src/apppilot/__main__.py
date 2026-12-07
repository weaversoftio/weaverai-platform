from .server import build


def main() -> None:
    mcp = build()
    # Path "mcp" matches mcp_introspect.DEFAULT_MCP_PATH so the platform's
    # mcp-proxy default path-forwarding resolves correctly without per-entry config.
    mcp.run(transport="http", host="0.0.0.0", port=8080, path="/mcp")


if __name__ == "__main__":
    main()
