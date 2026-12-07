import asyncio
import sys

from .server import build


def main() -> None:
    mcp = build()
    if "--check" in sys.argv:
        tools = asyncio.run(mcp.list_tools())
        print(f"waip-mcp ok ({len(tools)} tools registered)")
        return
    mcp.run()


if __name__ == "__main__":
    main()
