"""PyInstaller 入口：把参数原样交给 ui.app.main()。

支持 `--mcp` 直接启动 voicework MCP server（供 Claude Code / opencode 调用）。
"""
import sys

from voicework.ui.app import main


def _entry() -> int:
    if "--mcp" in sys.argv[1:]:
        from voicework.mcp_server import main as mcp_main

        return mcp_main()
    return main(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(_entry())
