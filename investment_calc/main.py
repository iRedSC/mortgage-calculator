"""Application entry: run the Tk investment calculator."""

from __future__ import annotations

from investment_calc.ui.investment_app import InvestmentApp


def main() -> None:
    app = InvestmentApp()
    app.mainloop()
