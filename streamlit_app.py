"""Streamlit Community Cloud entry point."""

import sys
from pathlib import Path

# Cloud installs runtime dependencies only. Load the package from this checkout.
src = str(Path(__file__).resolve().parent / "src")
if src not in sys.path:
    sys.path.insert(0, src)

if __name__ == "__main__":
    from eval_desk.ui.app import main

    main()
