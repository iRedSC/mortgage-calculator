"""Optional matplotlib backend for TkAgg charts."""

from __future__ import annotations

from typing import Any

try:
    import matplotlib

    matplotlib.use("TkAgg")
    import matplotlib.ticker as mticker
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
    from matplotlib.figure import Figure

    MPL_AVAILABLE = True
except ImportError:
    mticker = None  # type: ignore[assignment]
    FigureCanvasTkAgg = None  # type: ignore[assignment,misc]
    Figure = None  # type: ignore[assignment,misc]
    MPL_AVAILABLE = False

__all__ = ["Figure", "FigureCanvasTkAgg", "MPL_AVAILABLE", "mticker"]
