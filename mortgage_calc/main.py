"""Application entry: run the Tk mortgage calculator."""

from __future__ import annotations

from mortgage_calc.ui.mortgage_app import MortgageApp


def main() -> None:
    app = MortgageApp()
    app.mainloop()
