"""Launcher: `python -m app` starts the UI on localhost only, from any folder.

Streamlit reads `.streamlit/config.toml` only from the folder it is started in, so this passes
the same settings on the command line.
"""
import sys
from pathlib import Path

from streamlit.web import cli


def main() -> None:
    main_py = Path(__file__).resolve().parent / "ui" / "main.py"
    sys.argv = ["streamlit", "run", str(main_py), "--server.address", "localhost", "--server.headless", "true",
                "--browser.gatherUsageStats", "false", "--client.toolbarMode", "minimal", *sys.argv[1:]]
    sys.exit(cli.main())


if __name__ == "__main__":
    main()
