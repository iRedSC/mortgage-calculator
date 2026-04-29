"""Tkinter window: portfolio inputs, contribution plan, summary, breakdown, chart."""

from __future__ import annotations

import copy
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from typing import Any

from investment_calc.chart_helpers import (
    interp_by_plan_year,
    plan_year_month_from_chart_t,
    snap_chart_t_to_month,
    step_post_series_index,
)
from investment_calc.constants import (
    CHART_COL_BALANCE,
    CHART_COL_GAIN,
    CHART_COL_INVESTED,
    CHART_COL_YEARLY_CONTRIB,
)
from investment_calc.engine import simulate, yearly_series
from investment_calc.mpl import Figure, FigureCanvasTkAgg, MPL_AVAILABLE, mticker
from investment_calc.persistence import (
    load_config_file,
    parse_contribution_rules_from_config,
    save_config_file,
)

DEFAULT_PROFILE_NAME = "Default"


class InvestmentApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Investment calculator")
        self.minsize(980, 680)
        self.geometry("1100x860")

        self._starting_balance = tk.StringVar(value="10000")
        self._annual_return_pct = tk.StringVar(value="7")
        self._horizon_years = tk.StringVar(value="30")
        self._apply_contributions = tk.BooleanVar(value=True)

        self._profile_order: list[str] = [DEFAULT_PROFILE_NAME]
        self._contribution_profiles: dict[str, dict[str, Any]] = {
            DEFAULT_PROFILE_NAME: {"rules": [], "apply_contributions": True},
        }
        self._active_profile_name = DEFAULT_PROFILE_NAME
        self._profile_var = tk.StringVar(value=DEFAULT_PROFILE_NAME)
        self._suppress_profile_cb = False

        self._rules: list[dict[str, Any]] = []
        self._figure: Any = None
        self._canvas: Any = None
        self._chart_motion_cid: int | None = None
        self._chart_leave_cid: int | None = None
        self._chart_tooltip_win: tk.Toplevel | None = None
        self._chart_tooltip_text: tk.Text | None = None

        main = ttk.Frame(self, padding=10)
        main.pack(fill=tk.BOTH, expand=True)

        top_row = ttk.Frame(main)
        top_row.pack(fill=tk.BOTH, expand=False, pady=(0, 8))

        port = ttk.LabelFrame(top_row, text="Portfolio", padding=8)
        port.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 4))

        ttk.Label(port, text="Starting balance ($)").grid(row=0, column=0, sticky=tk.W, padx=(0, 8))
        ttk.Entry(port, textvariable=self._starting_balance, width=14).grid(
            row=0, column=1, sticky=tk.W
        )
        ttk.Label(port, text="Expected annual return (%)").grid(
            row=1, column=0, sticky=tk.W, padx=(0, 8), pady=(4, 0)
        )
        ttk.Entry(port, textvariable=self._annual_return_pct, width=14).grid(
            row=1, column=1, sticky=tk.W, pady=(4, 0)
        )
        ttk.Label(port, text="Horizon (years)").grid(
            row=2, column=0, sticky=tk.W, padx=(0, 8), pady=(4, 0)
        )
        ttk.Entry(port, textvariable=self._horizon_years, width=14).grid(
            row=2, column=1, sticky=tk.W, pady=(4, 0)
        )
        ttk.Label(
            port,
            text="Return compounds monthly. Contributions add after each month’s growth.",
            wraplength=320,
            foreground="#444",
        ).grid(row=3, column=0, columnspan=2, sticky=tk.W, pady=(8, 0))

        contrib_frame = ttk.LabelFrame(
            top_row, text="Contribution plan (per month, by plan year)", padding=8
        )
        contrib_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(4, 0))

        extra_head = ttk.Frame(contrib_frame)
        extra_head.pack(fill=tk.X)

        self._prof_row = ttk.Frame(extra_head)
        ttk.Label(self._prof_row, text="Contribution profile").pack(side=tk.LEFT)
        self._profile_combo = ttk.Combobox(
            self._prof_row,
            textvariable=self._profile_var,
            state="readonly",
            width=22,
        )
        self._profile_combo.pack(side=tk.LEFT, padx=(6, 8))
        self._profile_combo.bind("<<ComboboxSelected>>", self._on_profile_selected)
        ttk.Button(self._prof_row, text="New profile…", command=self._new_profile).pack(side=tk.LEFT)
        self._btn_delete_profile = ttk.Button(
            self._prof_row, text="Delete profile", command=self._delete_profile
        )
        self._btn_delete_profile.pack(side=tk.LEFT, padx=(8, 0))

        self._apply_wrap = ttk.Frame(extra_head)
        ttk.Checkbutton(
            self._apply_wrap,
            text="Apply contribution rules (schedule, chart, summary)",
            variable=self._apply_contributions,
            command=self._recalculate,
        ).pack(anchor=tk.W)

        self._hint_label = ttk.Label(
            extra_head,
            text="Overlapping ranges stack (e.g. years 1–2 +$500 and years 2–5 +$800 → year 2 adds +$1300/mo). "
            "Leave To empty to run through the horizon.",
            wraplength=340,
        )

        self._prof_row.pack(fill=tk.X, pady=(0, 6))
        self._apply_wrap.pack(fill=tk.X, pady=(0, 6))
        self._hint_label.pack(anchor=tk.W, pady=(0, 6))

        tree_wrap = ttk.Frame(contrib_frame)
        tree_wrap.pack(fill=tk.BOTH, expand=True)
        cols = ("start", "end", "amount")
        self._tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", height=6, selectmode="browse")
        self._tree.heading("start", text="From year")
        self._tree.heading("end", text="To year")
        self._tree.heading("amount", text="Add $ / mo")
        self._tree.column("start", width=90, anchor=tk.CENTER)
        self._tree.column("end", width=90, anchor=tk.CENTER)
        self._tree.column("amount", width=120, anchor=tk.E)
        scroll = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self._tree.yview)
        self._tree.configure(yscrollcommand=scroll.set)
        self._tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self._tree.bind("<<TreeviewSelect>>", self._on_rule_tree_select)

        add_row = ttk.Frame(contrib_frame)
        add_row.pack(fill=tk.X, pady=(8, 0))
        self._new_start = tk.StringVar(value="1")
        self._new_end = tk.StringVar(value="5")
        self._new_amt = tk.StringVar(value="500")
        ttk.Label(add_row, text="From").pack(side=tk.LEFT)
        ttk.Entry(add_row, textvariable=self._new_start, width=5).pack(side=tk.LEFT, padx=(4, 12))
        ttk.Label(add_row, text="To").pack(side=tk.LEFT)
        ttk.Entry(add_row, textvariable=self._new_end, width=5).pack(side=tk.LEFT, padx=(4, 12))
        ttk.Label(add_row, text="$/mo").pack(side=tk.LEFT)
        ttk.Entry(add_row, textvariable=self._new_amt, width=10).pack(side=tk.LEFT, padx=(4, 12))
        ttk.Button(add_row, text="Add rule", command=self._add_rule).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(add_row, text="Edit selected rule", command=self._edit_selected_rule).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(add_row, text="Remove selected", command=self._remove_rule).pack(
            side=tk.LEFT, padx=(8, 0)
        )

        mid_row = ttk.Frame(main)
        mid_row.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        stats_frame = ttk.LabelFrame(mid_row, text="Summary", padding=8)
        stats_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 4))

        self._stats_text = tk.Text(
            stats_frame,
            height=14,
            wrap=tk.WORD,
            font=("Segoe UI", 10),
            relief=tk.FLAT,
            padx=4,
            pady=4,
        )
        self._stats_text.tag_configure("h", font=("Segoe UI", 11, "bold"), foreground="#1a1a1a")
        self._stats_text.tag_configure("lbl", foreground="#444444")
        self._stats_text.tag_configure("num", font=("Consolas", 10, "bold"), foreground="#0b4fbf")
        self._stats_text.tag_configure("good", font=("Consolas", 10, "bold"), foreground="#0d6b3c")
        self._stats_text.tag_configure("warn", font=("Consolas", 10, "bold"), foreground="#8a5a00")
        self._stats_text.tag_configure("note", foreground="#666666", font=("Segoe UI", 9))
        self._stats_text.configure(state=tk.DISABLED)
        self._stats_text.pack(fill=tk.BOTH, expand=True)

        breakdown_outer = ttk.LabelFrame(mid_row, text="Monthly breakdown", padding=8)
        breakdown_outer.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(4, 0))

        bd_tools = ttk.Frame(breakdown_outer)
        bd_tools.pack(fill=tk.X, pady=(0, 6))
        ttk.Button(bd_tools, text="Expand all years", command=lambda: self._set_breakdown_open(True)).pack(
            side=tk.LEFT
        )
        ttk.Button(bd_tools, text="Collapse all years", command=lambda: self._set_breakdown_open(False)).pack(
            side=tk.LEFT, padx=(8, 0)
        )

        bd_wrap = ttk.Frame(breakdown_outer)
        bd_wrap.pack(fill=tk.BOTH, expand=True)
        bcols = ("span", "contrib", "growth", "balance")
        self._breakdown_tree = ttk.Treeview(
            bd_wrap,
            columns=bcols,
            show="tree headings",
            height=10,
            selectmode="browse",
        )
        self._breakdown_tree.heading("#0", text="Period")
        self._breakdown_tree.column("#0", width=108, anchor=tk.W)
        self._breakdown_tree.heading("span", text="")
        self._breakdown_tree.column("span", width=52, anchor=tk.CENTER)
        self._breakdown_tree.heading("contrib", text="Contribution")
        self._breakdown_tree.column("contrib", width=100, anchor=tk.E)
        self._breakdown_tree.heading("growth", text="Growth")
        self._breakdown_tree.column("growth", width=88, anchor=tk.E)
        self._breakdown_tree.heading("balance", text="End balance")
        self._breakdown_tree.column("balance", width=110, anchor=tk.E)
        bd_scroll = ttk.Scrollbar(bd_wrap, orient=tk.VERTICAL, command=self._breakdown_tree.yview)
        self._breakdown_tree.configure(yscrollcommand=bd_scroll.set)
        self._breakdown_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        bd_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        chart_outer = ttk.LabelFrame(main, text="Chart (by plan year)", padding=4)
        chart_outer.pack(fill=tk.BOTH, expand=True, pady=(8, 0))
        self._chart_host = ttk.Frame(chart_outer)
        self._chart_host.pack(fill=tk.BOTH, expand=True)
        if not MPL_AVAILABLE:
            ttk.Label(
                self._chart_host,
                text="Install matplotlib for charts:  pip install matplotlib",
                foreground="#666",
            ).pack(anchor=tk.W, padx=4, pady=8)

        btn_row = ttk.Frame(main)
        btn_row.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(btn_row, text="Recalculate", command=self._recalculate).pack(side=tk.LEFT)
        ttk.Button(btn_row, text="Save now", command=self._save_only).pack(side=tk.LEFT, padx=(8, 0))

        for v in (self._starting_balance, self._annual_return_pct, self._horizon_years):
            v.trace_add("write", lambda *_: self._schedule_recalc())
        self._after_id: str | None = None
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Configure>", self._on_root_configure)
        self._load()
        self._sync_profile_combo_from_state()
        self._update_delete_profile_state()
        self._refresh_tree()
        self._recalculate()

    def _schedule_recalc(self) -> None:
        if self._after_id is not None:
            self.after_cancel(self._after_id)
        self._after_id = self.after(350, self._recalculate)

    def _parse_inputs(self) -> tuple[float, float, int] | None:
        try:
            start_bal = float(self._starting_balance.get().replace(",", "").strip())
            pct = float(self._annual_return_pct.get().strip())
            years = int(float(self._horizon_years.get().strip()))
        except ValueError:
            return None
        if years <= 0:
            return None
        if start_bal < 0:
            return None
        return start_bal, pct / 100.0, years * 12

    def _parse_rule_fields(self) -> dict[str, Any] | None:
        try:
            s = int(self._new_start.get().strip())
        except ValueError:
            messagebox.showerror("Invalid rule", "Enter a whole year for From.")
            return None
        end_raw = self._new_end.get().strip()
        if end_raw == "":
            e = None
        else:
            try:
                e = int(end_raw)
            except ValueError:
                messagebox.showerror(
                    "Invalid rule", "Enter a whole year for To, or leave it blank through horizon."
                )
                return None
        try:
            a = float(self._new_amt.get().replace(",", "").strip())
        except ValueError:
            messagebox.showerror("Invalid rule", "Enter a number for $/mo.")
            return None
        if s < 1:
            messagebox.showerror("Invalid rule", "From year must be at least 1.")
            return None
        if e is not None and e < s:
            messagebox.showerror("Invalid rule", "To must be ≥ From, or leave To blank through horizon.")
            return None
        if a < 0:
            messagebox.showerror("Invalid rule", "Contribution cannot be negative.")
            return None
        return {"start": s, "end": e, "amount": a}

    def _on_rule_tree_select(self, _event: tk.Event) -> None:
        sel = self._tree.selection()
        if not sel:
            return
        idx = self._tree.index(sel[0])
        if not (0 <= idx < len(self._rules)):
            return
        r = self._rules[idx]
        self._new_start.set(str(r["start"]))
        self._new_end.set("" if r.get("end") is None else str(r["end"]))
        amt = float(r["amount"])
        self._new_amt.set(str(int(amt)) if amt == int(amt) else str(amt))

    def _add_rule(self) -> None:
        parsed = self._parse_rule_fields()
        if parsed is None:
            return
        self._rules.append(parsed)
        self._refresh_tree()
        self._save()
        self._recalculate()

    def _edit_selected_rule(self) -> None:
        sel = self._tree.selection()
        if not sel:
            messagebox.showinfo("Edit rule", "Select a rule in the list first.")
            return
        idx = self._tree.index(sel[0])
        if not (0 <= idx < len(self._rules)):
            return
        parsed = self._parse_rule_fields()
        if parsed is None:
            return
        self._rules[idx] = parsed
        self._refresh_tree()
        children = self._tree.get_children()
        if 0 <= idx < len(children):
            iid = children[idx]
            self._tree.selection_set(iid)
            self._tree.focus(iid)
            self._tree.see(iid)
        self._save()
        self._recalculate()

    def _remove_rule(self) -> None:
        sel = self._tree.selection()
        if not sel:
            return
        idx = self._tree.index(sel[0])
        if 0 <= idx < len(self._rules):
            del self._rules[idx]
        self._refresh_tree()
        self._save()
        self._recalculate()

    def _contributions_apply_effective(self) -> bool:
        return self._apply_contributions.get()

    def _flush_rules_to_profile(self, name: str) -> None:
        ent = self._contribution_profiles.setdefault(
            name, {"rules": [], "apply_contributions": True}
        )
        ent["rules"] = copy.deepcopy(self._rules)
        ent["apply_contributions"] = self._apply_contributions.get()

    def _load_rules_from_profile(self, name: str) -> None:
        ent = self._contribution_profiles.get(name) or {"rules": [], "apply_contributions": True}
        self._rules = copy.deepcopy(ent["rules"])
        self._apply_contributions.set(bool(ent.get("apply_contributions", True)))

    def _sync_profile_combo_from_state(self) -> None:
        self._suppress_profile_cb = True
        self._profile_combo["values"] = self._profile_order
        self._profile_var.set(self._active_profile_name)
        self._suppress_profile_cb = False

    def _update_delete_profile_state(self) -> None:
        if len(self._profile_order) <= 1:
            self._btn_delete_profile.state(["disabled"])
        else:
            self._btn_delete_profile.state(["!disabled"])

    def _on_profile_selected(self, _event: tk.Event | None = None) -> None:
        if self._suppress_profile_cb:
            return
        new_name = self._profile_var.get()
        if new_name == self._active_profile_name:
            return
        self._flush_rules_to_profile(self._active_profile_name)
        self._active_profile_name = new_name
        self._load_rules_from_profile(new_name)
        self._update_delete_profile_state()
        self._refresh_tree()
        self._recalculate()

    def _new_profile(self) -> None:
        name = simpledialog.askstring("New profile", "Contribution profile name:", parent=self)
        if name is None:
            return
        name = name.strip()
        if not name:
            return
        if name in self._contribution_profiles:
            messagebox.showerror("New profile", "A profile with that name already exists.")
            return
        self._flush_rules_to_profile(self._active_profile_name)
        self._contribution_profiles[name] = {"rules": [], "apply_contributions": True}
        self._profile_order.append(name)
        self._active_profile_name = name
        self._load_rules_from_profile(name)
        self._sync_profile_combo_from_state()
        self._update_delete_profile_state()
        self._refresh_tree()
        self._save()
        self._recalculate()

    def _delete_profile(self) -> None:
        if len(self._profile_order) <= 1:
            return
        dead = self._active_profile_name
        if not messagebox.askyesno(
            "Delete profile",
            f'Delete contribution profile "{dead}" and its rules? This cannot be undone.',
            parent=self,
        ):
            return
        del self._contribution_profiles[dead]
        self._profile_order = [n for n in self._profile_order if n != dead]
        self._active_profile_name = self._profile_order[0]
        self._load_rules_from_profile(self._active_profile_name)
        self._sync_profile_combo_from_state()
        self._update_delete_profile_state()
        self._refresh_tree()
        self._save()
        self._recalculate()

    def _refresh_tree(self) -> None:
        for i in self._tree.get_children():
            self._tree.delete(i)
        for r in self._rules:
            end_disp = "—" if r.get("end") is None else r["end"]
            self._tree.insert(
                "",
                tk.END,
                values=(r["start"], end_disp, f'{float(r["amount"]):,.2f}'),
            )

    def _stats_write(self, parts: list[tuple[str, str]]) -> None:
        self._stats_text.configure(state=tk.NORMAL)
        self._stats_text.delete("1.0", tk.END)
        for text, tag in parts:
            self._stats_text.insert(tk.END, text, tag)
        self._stats_text.configure(state=tk.DISABLED)

    def _set_breakdown_open(self, open_: bool) -> None:
        for yid in self._breakdown_tree.get_children(""):
            self._breakdown_tree.item(yid, open=open_)

    def _refresh_breakdown(self, schedule: list[dict[str, float]]) -> None:
        for i in self._breakdown_tree.get_children(""):
            self._breakdown_tree.delete(i)
        if not schedule:
            return
        by_year: dict[int, list[dict[str, float]]] = {}
        for row in schedule:
            y = int(row["plan_year"])
            by_year.setdefault(y, []).append(row)
        for y in sorted(by_year.keys()):
            rows = by_year[y]
            y_iid = f"y{y}"
            csum = sum(r["contribution"] for r in rows)
            gsum = sum(r["growth"] for r in rows)
            ebal = rows[-1]["balance_end"]
            self._breakdown_tree.insert(
                "",
                tk.END,
                iid=y_iid,
                text=f"Plan year {y}",
                values=(
                    f"{len(rows)} mo",
                    f"${csum:,.0f}",
                    f"${gsum:,.0f}",
                    f"${ebal:,.0f}",
                ),
                open=False,
            )
            for r in rows:
                m = int(r["month"])
                self._breakdown_tree.insert(
                    y_iid,
                    tk.END,
                    iid=f"m{m}",
                    text=f"  Month {m}",
                    values=(
                        "",
                        f"${r['contribution']:,.2f}",
                        f"${r['growth']:,.2f}",
                        f"${r['balance_end']:,.2f}",
                    ),
                )

    def _recalculate(self) -> None:
        self._after_id = None
        parsed = self._parse_inputs()
        if not parsed:
            self._stats_write([("Enter valid starting balance, return %, and horizon.\n", "note")])
            self._refresh_breakdown([])
            self._update_chart([], 0.0)
            return
        start_bal, annual_frac, horizon_mo = parsed
        apply_c = self._contributions_apply_effective()
        rules_eff: list[dict[str, Any]] = self._rules if apply_c else []
        schedule = simulate(start_bal, annual_frac, horizon_mo, rules_eff)

        schedule_base = simulate(start_bal, annual_frac, horizon_mo, [])
        last = schedule[-1]
        bal_end = float(last["balance_end"])
        gain_end = float(last["gain"])
        total_contrib = float(last["cum_contrib"])
        money_in = float(last["money_in"])
        last_base = schedule_base[-1]
        bal_base = float(last_base["balance_end"])
        gain_base = float(last_base["gain"])

        parts: list[tuple[str, str]] = []
        has_rules = len(self._rules) > 0

        parts.append(("Assumptions\n", "h"))
        parts.append(("  Starting balance:  ", "lbl"))
        parts.append((f"${start_bal:,.2f}\n", "num"))
        parts.append(("  Annual return:  ", "lbl"))
        parts.append((f"{annual_frac * 100:.2f}%", "num"))
        parts.append((" (compounded monthly)\n", "lbl"))
        parts.append(("  Horizon:  ", "lbl"))
        parts.append((f"{horizon_mo // 12} yr", "num"))
        parts.append((f" ({horizon_mo} months)\n", "lbl"))
        parts.append(("\n", "lbl"))

        parts.append(("End of horizon\n", "h"))
        parts.append(("  Portfolio value:  ", "lbl"))
        parts.append((f"${bal_end:,.2f}\n", "num"))
        parts.append(("  Your contributions (deposits after start):  ", "lbl"))
        parts.append((f"${total_contrib:,.2f}\n", "num"))
        parts.append(("  Total invested (start + contributions):  ", "lbl"))
        parts.append((f"${money_in:,.2f}\n", "num"))
        parts.append(("  Gain (value − total invested):  ", "lbl"))
        parts.append((f"${gain_end:,.2f}\n", "good" if gain_end >= 0 else "warn"))
        if money_in > 0:
            parts.append(("  Return on capital:  ", "lbl"))
            parts.append((f"{gain_end / money_in * 100:.2f}%\n", "num"))
        parts.append(("\n", "lbl"))

        if apply_c and has_rules:
            parts.append(("vs. no scheduled contributions\n", "h"))
            parts.append(("  Portfolio value:  ", "lbl"))
            parts.append((f"${bal_end:,.2f}", "num"))
            parts.append((" / ", "lbl"))
            parts.append((f"${bal_base:,.2f}\n", "warn"))
            parts.append(("  Gain:  ", "lbl"))
            parts.append((f"${gain_end:,.2f}", "good"))
            parts.append((" / ", "lbl"))
            parts.append((f"${gain_base:,.2f}\n", "warn"))
            parts.append(("  Extra from contributions:  ", "lbl"))
            parts.append((f"${bal_end - bal_base:,.2f}\n", "good"))
            parts.append(("\n", "lbl"))
        elif apply_c and not has_rules:
            parts.append(("Add contribution rules to model periodic investing.\n", "note"))
        else:
            parts.append(("Contribution rules are ignored for this run.\n", "note"))
            if has_rules:
                parts.append(("Turn on “Apply contribution rules” to include them.\n", "note"))

        self._stats_write(parts)
        self._refresh_breakdown(schedule)
        self._update_chart(schedule, start_bal)
        self._save()

    def _disconnect_chart_tooltip_handlers(self) -> None:
        if self._canvas is None:
            return
        if self._chart_motion_cid is not None:
            self._canvas.mpl_disconnect(self._chart_motion_cid)
            self._chart_motion_cid = None
        if self._chart_leave_cid is not None:
            self._canvas.mpl_disconnect(self._chart_leave_cid)
            self._chart_leave_cid = None

    def _hide_chart_tooltip(self) -> None:
        if self._chart_tooltip_win is not None:
            self._chart_tooltip_win.withdraw()

    def _on_root_configure(self, event: tk.Event) -> None:
        if event.widget is not self:
            return
        self._hide_chart_tooltip()

    def _ensure_chart_tooltip(self) -> None:
        if self._chart_tooltip_win is not None:
            return
        win = tk.Toplevel(self)
        win.overrideredirect(True)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        txt = tk.Text(
            win,
            height=6,
            width=52,
            wrap=tk.NONE,
            font=("Segoe UI", 9),
            background="#ffffe8",
            foreground="#1a1a1a",
            relief=tk.SOLID,
            borderwidth=1,
            padx=8,
            pady=6,
            highlightthickness=0,
            cursor="arrow",
        )
        txt.tag_configure("title", font=("Segoe UI", 9, "bold"))
        txt.tag_configure("dot0", foreground=CHART_COL_BALANCE)
        txt.tag_configure("dot1", foreground=CHART_COL_GAIN)
        txt.tag_configure("dot2", foreground=CHART_COL_INVESTED)
        txt.tag_configure("dot3", foreground=CHART_COL_YEARLY_CONTRIB)
        txt.configure(state=tk.DISABLED)
        txt.pack()
        self._chart_tooltip_win = win
        self._chart_tooltip_text = txt

    def _place_chart_tooltip(self, screen_x: int, screen_y: int) -> None:
        if self._chart_tooltip_win is None:
            return
        self._chart_tooltip_win.update_idletasks()
        tw = self._chart_tooltip_win.winfo_reqwidth()
        th = self._chart_tooltip_win.winfo_reqheight()
        vx = int(self.winfo_vrootx())
        vy = int(self.winfo_vrooty())
        vw = int(self.winfo_vrootwidth())
        vh = int(self.winfo_vrootheight())
        x = int(screen_x + 14)
        y = int(screen_y + 14)
        x = min(max(x, vx + 4), vx + vw - tw - 4)
        y = min(max(y, vy + 4), vy + vh - th - 4)
        self._chart_tooltip_win.geometry(f"+{x}+{y}")

    def _connect_chart_tooltip(
        self,
        ax1: Any,
        ax2: Any,
        years: list[int],
        balance_y: list[float],
        gain_y: list[float],
        invested_y: list[float],
        yearly_contrib: list[float],
    ) -> None:
        if self._canvas is None or not years:
            return

        x_years = [float(y) for y in years]
        b_y = [float(v) for v in balance_y]
        g_y = [float(v) for v in gain_y]
        inv_y = [float(v) for v in invested_y]
        yc_y = [float(v) for v in yearly_contrib]

        def on_leave(_event: Any) -> None:
            self._hide_chart_tooltip()

        def on_motion(event: Any) -> None:
            if event.inaxes not in (ax1, ax2) or event.xdata is None:
                self._hide_chart_tooltip()
                return
            t_raw = float(event.xdata)
            if t_raw < x_years[0] or t_raw > x_years[-1]:
                self._hide_chart_tooltip()
                return
            t = max(x_years[0], min(x_years[-1], t_raw))
            t_snap = snap_chart_t_to_month(t)
            t_snap = max(x_years[0], min(x_years[-1], t_snap))
            bal = interp_by_plan_year(x_years, b_y, t_snap)
            gain = interp_by_plan_year(x_years, g_y, t_snap)
            invested = interp_by_plan_year(x_years, inv_y, t_snap)
            yc_i = step_post_series_index(t_snap, len(yc_y))
            yc = yc_y[yc_i]

            self._ensure_chart_tooltip()
            tw = self._chart_tooltip_text
            assert tw is not None
            tw.configure(state=tk.NORMAL)
            tw.delete("1.0", tk.END)
            py, pm, cum_m = plan_year_month_from_chart_t(t_snap)
            tw.insert(
                tk.END,
                f"Plan year {py}, month {pm}  (month {cum_m})\n",
                "title",
            )
            tw.insert(tk.END, "● ", "dot0")
            tw.insert(tk.END, f"Portfolio value      ${bal:,.0f}\n")
            tw.insert(tk.END, "● ", "dot1")
            tw.insert(tk.END, f"Cumulative gain      ${gain:,.0f}\n")
            tw.insert(tk.END, "● ", "dot2")
            tw.insert(tk.END, f"Total invested       ${invested:,.0f}\n")
            tw.insert(tk.END, "■ ", "dot3")
            tw.insert(tk.END, f"Yearly contributions ${yc:,.0f}\n")
            tw.configure(state=tk.DISABLED)

            widget = self._canvas.get_tk_widget()
            w_h = max(1, widget.winfo_height())
            abs_x = widget.winfo_rootx() + int(event.x)
            abs_y = widget.winfo_rooty() + (w_h - int(event.y))
            self._place_chart_tooltip(abs_x, abs_y)
            self._chart_tooltip_win.deiconify()

        self._chart_leave_cid = self._canvas.mpl_connect("figure_leave_event", on_leave)
        self._chart_motion_cid = self._canvas.mpl_connect("motion_notify_event", on_motion)

    def _update_chart(self, schedule: list[dict[str, float]], starting_balance: float) -> None:
        if not MPL_AVAILABLE:
            return
        assert mticker is not None and Figure is not None and FigureCanvasTkAgg is not None
        years, balance_end, _, cum_gain, yearly_contrib, money_in = yearly_series(
            schedule, starting_balance
        )
        if self._figure is None:
            self._figure = Figure(figsize=(7.5, 4.0), dpi=100)
            self._canvas = FigureCanvasTkAgg(self._figure, master=self._chart_host)
            self._canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        assert self._figure is not None
        self._disconnect_chart_tooltip_handlers()
        self._hide_chart_tooltip()
        self._figure.clf()
        ax1 = self._figure.add_subplot(111)
        if not years:
            ax1.set_title("Portfolio growth", pad=12)
            ax1.text(0.5, 0.5, "No data", ha="center", va="center", transform=ax1.transAxes, color="#666")
            ax1.set_xticks([])
            ax1.set_yticks([])
            self._figure.subplots_adjust(left=0.1, right=0.86, top=0.9, bottom=0.18)
            if self._canvas:
                self._canvas.draw()
            return

        ax1.set_title("Balance, gain, and invested capital", pad=12)
        ax1.set_xlabel("Plan year")
        ax1.set_ylabel("Balance & totals ($)")
        ax1.plot(
            years,
            balance_end,
            marker="o",
            markersize=3,
            linewidth=1.5,
            color=CHART_COL_BALANCE,
            label="Portfolio value",
        )
        ax1.plot(
            years,
            cum_gain,
            marker="o",
            markersize=3,
            linewidth=1.5,
            color=CHART_COL_GAIN,
            label="Cumulative gain",
        )
        ax1.plot(
            years,
            money_in,
            marker="o",
            markersize=3,
            linewidth=1.5,
            color=CHART_COL_INVESTED,
            label="Total invested",
        )
        ax1.grid(True, alpha=0.25)
        ax1.yaxis.set_major_formatter(
            mticker.FuncFormatter(lambda v, _pos: f"{v/1000:.0f}k" if abs(v) >= 1000 else f"{v:.0f}")
        )

        ax2 = ax1.twinx()
        ax2.set_ylabel("Yearly contributions ($)")
        ax2.step(
            years,
            yearly_contrib,
            where="post",
            marker="s",
            markersize=3,
            linewidth=1.5,
            linestyle="--",
            color=CHART_COL_YEARLY_CONTRIB,
            label="Contributions / year",
        )
        ax2.yaxis.set_major_formatter(
            mticker.FuncFormatter(lambda v, _pos: f"{v/1000:.1f}k" if abs(v) >= 1000 else f"{v:.0f}")
        )

        h1, l1 = ax1.get_legend_handles_labels()
        h2, l2 = ax2.get_legend_handles_labels()
        self._figure.subplots_adjust(left=0.1, right=0.86, top=0.9, bottom=0.26)
        self._figure.legend(
            h1 + h2,
            l1 + l2,
            loc="lower center",
            bbox_to_anchor=(0.5, 0.02),
            ncol=3,
            fontsize=8,
            frameon=True,
        )

        self._connect_chart_tooltip(ax1, ax2, years, balance_end, cum_gain, money_in, yearly_contrib)

        if self._canvas:
            self._canvas.draw()

    def _load(self) -> None:
        data = load_config_file()
        if not data:
            return
        if "starting_balance" in data:
            try:
                v = float(data["starting_balance"])
                self._starting_balance.set(str(int(v)) if v == int(v) else str(v))
            except (TypeError, ValueError):
                pass
        if "annual_return_pct" in data:
            self._annual_return_pct.set(str(data["annual_return_pct"]))
        if "horizon_years" in data:
            self._horizon_years.set(str(data["horizon_years"]))

        raw_profiles = data.get("contribution_profiles")
        if isinstance(raw_profiles, dict) and raw_profiles:
            order = data.get("contribution_profile_order")
            if not isinstance(order, list) or not order:
                order = list(raw_profiles.keys())
            profiles: dict[str, dict[str, Any]] = {}
            for name in raw_profiles:
                if not isinstance(raw_profiles[name], dict):
                    continue
                blob = raw_profiles[name]
                rules = parse_contribution_rules_from_config(blob.get("rules", []))
                ac = bool(blob.get("apply_contributions", True))
                profiles[name] = {"rules": rules, "apply_contributions": ac}
            clean_order: list[str] = [n for n in order if n in profiles]
            for n in profiles:
                if n not in clean_order:
                    clean_order.append(n)
            raw_active = data.get("active_contribution_profile")
            if isinstance(raw_active, str) and raw_active in profiles:
                active = raw_active
            elif clean_order:
                active = clean_order[0]
            else:
                active = DEFAULT_PROFILE_NAME
            if active not in profiles and profiles:
                active = next(iter(profiles.keys()))
            if profiles:
                self._contribution_profiles = profiles
                self._profile_order = clean_order
                self._active_profile_name = active
                self._rules = copy.deepcopy(profiles[active]["rules"])
                self._apply_contributions.set(bool(profiles[active].get("apply_contributions", True)))
        else:
            rules = parse_contribution_rules_from_config(data.get("contribution_rules", []))
            apply_legacy = bool(data.get("apply_contributions", True))
            self._contribution_profiles = {
                DEFAULT_PROFILE_NAME: {"rules": rules, "apply_contributions": apply_legacy},
            }
            self._profile_order = [DEFAULT_PROFILE_NAME]
            self._active_profile_name = DEFAULT_PROFILE_NAME
            self._rules = copy.deepcopy(rules)
            self._apply_contributions.set(apply_legacy)

    def _save_only(self) -> None:
        self._flush_rules_to_profile(self._active_profile_name)
        self._persist_to_disk()

    def _persist_to_disk(self) -> None:
        try:
            start_bal = float(self._starting_balance.get().replace(",", "").strip())
        except ValueError:
            start_bal = 0.0
        try:
            ret_pct = float(self._annual_return_pct.get().strip() or 0)
        except ValueError:
            ret_pct = 0.0
        try:
            horizon_y = int(float(self._horizon_years.get().strip() or 0))
        except ValueError:
            horizon_y = 0

        profiles_out: dict[str, Any] = {}
        for name in self._profile_order:
            ent = self._contribution_profiles.get(name) or {"rules": [], "apply_contributions": True}
            profiles_out[name] = {
                "rules": copy.deepcopy(ent["rules"]),
                "apply_contributions": bool(ent.get("apply_contributions", True)),
            }
        active_ent = self._contribution_profiles.get(self._active_profile_name) or {
            "rules": [],
            "apply_contributions": True,
        }
        save_config_file(
            {
                "starting_balance": start_bal,
                "annual_return_pct": ret_pct,
                "horizon_years": horizon_y,
                "apply_contributions": bool(active_ent.get("apply_contributions", True)),
                "contribution_rules": copy.deepcopy(active_ent.get("rules", [])),
                "contribution_profiles": profiles_out,
                "contribution_profile_order": list(self._profile_order),
                "active_contribution_profile": self._active_profile_name,
            }
        )

    def _save(self) -> None:
        self._flush_rules_to_profile(self._active_profile_name)
        self._persist_to_disk()

    def _on_close(self) -> None:
        self._save()
        self.destroy()
