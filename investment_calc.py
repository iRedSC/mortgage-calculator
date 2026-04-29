"""
Launcher script: runs the packaged app in investment_calc/.
Settings persist to investment_calc_config.json in this folder.
"""

from __future__ import annotations

from investment_calc.main import main

if __name__ == "__main__":
    main()
