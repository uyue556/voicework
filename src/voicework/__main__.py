import sys


def _main() -> int:
    if "--mcp" in sys.argv:
        from .mcp_server import main as mcp_main

        return mcp_main()
    from .ui.app import main as app_main

    return app_main()


if __name__ == "__main__":
    raise SystemExit(_main())
