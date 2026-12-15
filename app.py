"""Ponto de entrada do aplicativo visual BotPulse."""

from pathlib import Path
import sys

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from taskpulse.gui import launch_app  # noqa: E402

if __name__ == "__main__":
    launch_app()
