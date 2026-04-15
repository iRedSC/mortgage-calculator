"""
Launcher script: runs the packaged app in mortgage_calc/.
Settings still persist to mortgage_calc_config.json in this folder.
"""

from __future__ import annotations

from mortgage_calc.main import main

if __name__ == "__main__":
    main()
