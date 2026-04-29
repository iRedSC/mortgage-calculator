"""Tkinter main window: loan inputs, extra rules, summary, breakdown, and chart."""

from __future__ import annotations

import copy
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from typing import Any

DEFAULT_PROFILE_NAME = "Default"
LEGACY_CUSTOM_PROFILE = "Custom (blank)"  # migrated from older configs on load

from mortgage_calc.chart_helpers import (
    interp_by_loan_year,
    loan_year_month_from_chart_t,
    snap_chart_t_to_payment_month,
    step_post_series_index,
)
from mortgage_calc.constants import (
    CHART_COL_INTEREST,
    CHART_COL_OUTSTANDING,
    CHART_COL_PRINCIPAL,
    CHART_COL_YEARLY_GROSS,
    CHART_COL_YEARLY_PAY,
)
from mortgage_calc.engine import amortize, yearly_series
from mortgage_calc.mpl import Figure, FigureCanvasTkAgg, MPL_AVAILABLE, mticker
from mortgage_calc.persistence import (
    load_config_file,
    parse_extra_rules_from_config,
    save_config_file,
)

# Approximate take-home as a share of gross (payroll + income taxes). Used to show est. gross
# in parentheses when DTI is defined vs take-home.
TAKEHOME_FRAC_OF_GROSS = 0.72


class MortgageApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Mortgage calculator")
        self.minsize(980, 680)
        self.geometry("1100x860")

        self._principal = tk.StringVar(value="300000")
        self._down_payment = tk.StringVar(value="0")
        self._rate = tk.StringVar(value="6.5")
        self._term_years = tk.StringVar(value="30")
        self._max_dti_pct = tk.StringVar(value="28")
        self._property_tax_yearly = tk.StringVar(value="0")
        self._insurance_yearly = tk.StringVar(value="0")
        self._apply_extras = tk.BooleanVar(value=True)

        self._loan_profile_order: list[str] = [DEFAULT_PROFILE_NAME]
        self._loan_profiles: dict[str, dict[str, Any]] = {
            DEFAULT_PROFILE_NAME: {"principal": 300000.0, "down_payment": 0.0},
        }
        self._active_loan_profile_name = DEFAULT_PROFILE_NAME
        self._loan_profile_var = tk.StringVar(value=DEFAULT_PROFILE_NAME)
        self._suppress_loan_profile_cb = False

        self._profile_order: list[str] = [DEFAULT_PROFILE_NAME]
        self._extra_profiles: dict[str, dict[str, Any]] = {
            DEFAULT_PROFILE_NAME: {"rules": [], "apply_extras": True},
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

        loan = ttk.LabelFrame(top_row, text="Loan", padding=8)
        loan.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 4))

        self._loan_prof_row = ttk.Frame(loan)
        self._loan_prof_row.grid(row=0, column=0, columnspan=2, sticky=tk.EW, pady=(0, 6))
        ttk.Label(self._loan_prof_row, text="Loan profile").pack(side=tk.LEFT)
        self._loan_profile_combo = ttk.Combobox(
            self._loan_prof_row,
            textvariable=self._loan_profile_var,
            state="readonly",
            width=18,
        )
        self._loan_profile_combo.pack(side=tk.LEFT, padx=(6, 8))
        self._loan_profile_combo.bind("<<ComboboxSelected>>", self._on_loan_profile_selected)
        ttk.Button(self._loan_prof_row, text="New loan profile…", command=self._new_loan_profile).pack(
            side=tk.LEFT
        )
        self._btn_delete_loan_profile = ttk.Button(
            self._loan_prof_row, text="Delete loan profile", command=self._delete_loan_profile
        )
        self._btn_delete_loan_profile.pack(side=tk.LEFT, padx=(8, 0))

        ttk.Label(loan, text="Principal ($)").grid(row=1, column=0, sticky=tk.W, padx=(0, 8))
        ttk.Entry(loan, textvariable=self._principal, width=14).grid(row=1, column=1, sticky=tk.W)
        ttk.Label(loan, text="Down payment ($)").grid(
            row=2, column=0, sticky=tk.W, padx=(0, 8), pady=(4, 0)
        )
        ttk.Entry(loan, textvariable=self._down_payment, width=14).grid(
            row=2, column=1, sticky=tk.W, pady=(4, 0)
        )
        ttk.Label(loan, text="Annual rate (%)").grid(row=3, column=0, sticky=tk.W, padx=(0, 8), pady=(4, 0))
        ttk.Entry(loan, textvariable=self._rate, width=14).grid(row=3, column=1, sticky=tk.W, pady=(4, 0))
        ttk.Label(loan, text="Term (years)").grid(row=4, column=0, sticky=tk.W, padx=(0, 8), pady=(4, 0))
        ttk.Entry(loan, textvariable=self._term_years, width=14).grid(row=4, column=1, sticky=tk.W, pady=(4, 0))
        ttk.Label(loan, text="Max housing / take-home (%)").grid(
            row=5, column=0, sticky=tk.W, padx=(0, 8), pady=(4, 0)
        )
        ttk.Entry(loan, textvariable=self._max_dti_pct, width=14).grid(row=5, column=1, sticky=tk.W, pady=(4, 0))
        ttk.Label(loan, text="Property tax ($/yr)").grid(row=6, column=0, sticky=tk.W, padx=(0, 8), pady=(4, 0))
        ttk.Entry(loan, textvariable=self._property_tax_yearly, width=14).grid(row=6, column=1, sticky=tk.W, pady=(4, 0))
        ttk.Label(loan, text="Insurance ($/yr)").grid(row=7, column=0, sticky=tk.W, padx=(0, 8), pady=(4, 0))
        ttk.Entry(loan, textvariable=self._insurance_yearly, width=14).grid(row=7, column=1, sticky=tk.W, pady=(4, 0))

        extra_frame = ttk.LabelFrame(top_row, text="Extra principal (per month, by loan year)", padding=8)
        extra_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(4, 0))

        extra_head = ttk.Frame(extra_frame)
        extra_head.pack(fill=tk.X)

        self._prof_row = ttk.Frame(extra_head)
        ttk.Label(self._prof_row, text="Payment profile").pack(side=tk.LEFT)
        self._profile_combo = ttk.Combobox(
            self._prof_row,
            textvariable=self._profile_var,
            state="readonly",
            width=22,
        )
        self._profile_combo.pack(side=tk.LEFT, padx=(6, 8))
        self._profile_combo.bind("<<ComboboxSelected>>", self._on_profile_selected)
        ttk.Button(self._prof_row, text="New profile…", command=self._new_profile).pack(side=tk.LEFT)
        self._btn_delete_profile = ttk.Button(self._prof_row, text="Delete profile", command=self._delete_profile)
        self._btn_delete_profile.pack(side=tk.LEFT, padx=(8, 0))

        self._apply_extras_wrap = ttk.Frame(extra_head)
        ttk.Checkbutton(
            self._apply_extras_wrap,
            text="Apply extra payments (schedule, chart, summary)",
            variable=self._apply_extras,
            command=self._recalculate,
        ).pack(anchor=tk.W)

        self._hint_label = ttk.Label(
            extra_head,
            text="Overlapping ranges stack (e.g. years 1–2 +$1000 and years 2–5 +$1500 → year 2 pays +$2500/mo). "
            "Leave To empty to run through payoff.",
            wraplength=340,
        )

        self._repack_extra_head()

        tree_wrap = ttk.Frame(extra_frame)
        tree_wrap.pack(fill=tk.BOTH, expand=True)
        cols = ("start", "end", "amount")
        self._tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", height=6, selectmode="browse")
        self._tree.heading("start", text="From year")
        self._tree.heading("end", text="To year")
        self._tree.heading("amount", text="Extra $ / mo")
        self._tree.column("start", width=90, anchor=tk.CENTER)
        self._tree.column("end", width=90, anchor=tk.CENTER)
        self._tree.column("amount", width=120, anchor=tk.E)
        scroll = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self._tree.yview)
        self._tree.configure(yscrollcommand=scroll.set)
        self._tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self._tree.bind("<<TreeviewSelect>>", self._on_rule_tree_select)

        add_row = ttk.Frame(extra_frame)
        add_row.pack(fill=tk.X, pady=(8, 0))
        self._new_start = tk.StringVar(value="1")
        self._new_end = tk.StringVar(value="2")
        self._new_amt = tk.StringVar(value="1000")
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
        ttk.Button(add_row, text="Remove selected", command=self._remove_rule).pack(side=tk.LEFT, padx=(8, 0))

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
        bcols = ("span", "sched_p", "interest", "extra", "balance", "income")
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
        self._breakdown_tree.heading("sched_p", text="Sched. principal")
        self._breakdown_tree.column("sched_p", width=100, anchor=tk.E)
        self._breakdown_tree.heading("interest", text="Interest")
        self._breakdown_tree.column("interest", width=88, anchor=tk.E)
        self._breakdown_tree.heading("extra", text="Extra")
        self._breakdown_tree.column("extra", width=68, anchor=tk.E)
        self._breakdown_tree.heading("balance", text="End balance")
        self._breakdown_tree.column("balance", width=100, anchor=tk.E)
        self._breakdown_tree.heading("income", text="Take-home (est. gross)")
        self._breakdown_tree.column("income", width=200, anchor=tk.E)
        bd_scroll = ttk.Scrollbar(bd_wrap, orient=tk.VERTICAL, command=self._breakdown_tree.yview)
        self._breakdown_tree.configure(yscrollcommand=bd_scroll.set)
        self._breakdown_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        bd_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        chart_outer = ttk.LabelFrame(main, text="Chart (by loan year)", padding=4)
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
        ttk.Button(btn_row, text="Save now", command=self._save).pack(side=tk.LEFT, padx=(8, 0))

        for v in (
            self._principal,
            self._down_payment,
            self._rate,
            self._term_years,
            self._max_dti_pct,
            self._property_tax_yearly,
            self._insurance_yearly,
        ):
            v.trace_add("write", lambda *_: self._schedule_recalc())
        self._after_id: str | None = None
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Configure>", self._on_root_configure)
        self._load()
        self._sync_loan_profile_combo_from_state()
        self._sync_profile_combo_from_state()
        self._repack_extra_head()
        self._update_delete_loan_profile_state()
        self._update_delete_profile_state()
        self._refresh_tree()
        self._recalculate()

    def _schedule_recalc(self) -> None:
        if self._after_id is not None:
            self.after_cancel(self._after_id)
        self._after_id = self.after(350, self._recalculate)

    def _parse_loan(self) -> tuple[float, float, int] | None:
        try:
            p = float(self._principal.get().replace(",", "").strip())
            rate_pct = float(self._rate.get().strip())
            years = int(float(self._term_years.get().strip()))
        except ValueError:
            return None
        if p <= 0 or years <= 0:
            return None
        return p, rate_pct / 100.0, years * 12

    def _parse_down_payment(self) -> float:
        try:
            v = float(self._down_payment.get().replace(",", "").strip() or 0)
        except ValueError:
            return 0.0
        return max(0.0, v)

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
                    "Invalid rule", "Enter a whole year for To, or leave it blank through payoff."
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
            messagebox.showerror("Invalid rule", "To must be ≥ From, or leave To blank through payoff.")
            return None
        if a < 0:
            messagebox.showerror("Invalid rule", "Extra payment cannot be negative.")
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

    def _extras_apply_effective(self) -> bool:
        return self._apply_extras.get()

    def _flush_rules_to_profile(self, name: str) -> None:
        ent = self._extra_profiles.setdefault(
            name, {"rules": [], "apply_extras": True}
        )
        ent["rules"] = copy.deepcopy(self._rules)
        ent["apply_extras"] = self._apply_extras.get()

    def _load_rules_from_profile(self, name: str) -> None:
        ent = self._extra_profiles.get(name) or {"rules": [], "apply_extras": True}
        self._rules = copy.deepcopy(ent["rules"])
        self._apply_extras.set(bool(ent.get("apply_extras", True)))

    def _flush_loan_to_profile(self, name: str) -> None:
        ent = self._loan_profiles.setdefault(
            name, {"principal": 300000.0, "down_payment": 0.0}
        )
        ent["down_payment"] = self._parse_down_payment()
        try:
            p = float(self._principal.get().replace(",", "").strip())
        except ValueError:
            return
        if p > 0:
            ent["principal"] = p

    def _load_loan_from_profile(self, name: str) -> None:
        ent = self._loan_profiles.get(name) or {"principal": 300000.0, "down_payment": 0.0}
        try:
            pr = float(ent["principal"])
        except (TypeError, ValueError):
            pr = 300000.0
        if pr <= 0:
            pr = 300000.0
        self._principal.set(str(int(pr)) if pr == int(pr) else str(pr))
        try:
            d = float(ent.get("down_payment", 0) or 0)
        except (TypeError, ValueError):
            d = 0.0
        d = max(0.0, d)
        self._down_payment.set(str(int(d)) if d == int(d) else str(d))

    def _sync_loan_profile_combo_from_state(self) -> None:
        self._suppress_loan_profile_cb = True
        self._loan_profile_combo["values"] = self._loan_profile_order
        self._loan_profile_var.set(self._active_loan_profile_name)
        self._suppress_loan_profile_cb = False

    def _sync_profile_combo_from_state(self) -> None:
        self._suppress_profile_cb = True
        self._profile_combo["values"] = self._profile_order
        self._profile_var.set(self._active_profile_name)
        self._suppress_profile_cb = False

    def _repack_extra_head(self) -> None:
        self._prof_row.pack_forget()
        self._apply_extras_wrap.pack_forget()
        self._hint_label.pack_forget()
        self._prof_row.pack(fill=tk.X, pady=(0, 6))
        self._apply_extras_wrap.pack(fill=tk.X, pady=(0, 6))
        self._hint_label.pack(anchor=tk.W, pady=(0, 6))

    def _update_delete_profile_state(self) -> None:
        if len(self._profile_order) <= 1:
            self._btn_delete_profile.state(["disabled"])
        else:
            self._btn_delete_profile.state(["!disabled"])

    def _update_delete_loan_profile_state(self) -> None:
        if len(self._loan_profile_order) <= 1:
            self._btn_delete_loan_profile.state(["disabled"])
        else:
            self._btn_delete_loan_profile.state(["!disabled"])

    def _on_loan_profile_selected(self, _event: tk.Event | None = None) -> None:
        if self._suppress_loan_profile_cb:
            return
        new_name = self._loan_profile_var.get()
        if new_name == self._active_loan_profile_name:
            return
        self._flush_rules_to_profile(self._active_profile_name)
        self._flush_loan_to_profile(self._active_loan_profile_name)
        self._active_loan_profile_name = new_name
        self._load_loan_from_profile(new_name)
        self._update_delete_loan_profile_state()
        self._recalculate()

    def _new_loan_profile(self) -> None:
        name = simpledialog.askstring("New loan profile", "Loan profile name:", parent=self)
        if name is None:
            return
        name = name.strip()
        if not name:
            return
        if name in self._loan_profiles:
            messagebox.showerror("New loan profile", "A loan profile with that name already exists.")
            return
        self._flush_rules_to_profile(self._active_profile_name)
        self._flush_loan_to_profile(self._active_loan_profile_name)
        try:
            p = float(self._principal.get().replace(",", "").strip())
        except ValueError:
            p = float(self._loan_profiles[self._active_loan_profile_name]["principal"])
        if p <= 0:
            p = 300000.0
        self._loan_profiles[name] = {"principal": p, "down_payment": self._parse_down_payment()}
        self._loan_profile_order.append(name)
        self._active_loan_profile_name = name
        self._load_loan_from_profile(name)
        self._sync_loan_profile_combo_from_state()
        self._update_delete_loan_profile_state()
        self._save()
        self._recalculate()

    def _delete_loan_profile(self) -> None:
        if len(self._loan_profile_order) <= 1:
            return
        dead = self._active_loan_profile_name
        if not messagebox.askyesno(
            "Delete loan profile",
            f'Delete loan profile "{dead}"? This cannot be undone.',
            parent=self,
        ):
            return
        self._flush_rules_to_profile(self._active_profile_name)
        del self._loan_profiles[dead]
        self._loan_profile_order = [n for n in self._loan_profile_order if n != dead]
        self._active_loan_profile_name = self._loan_profile_order[0]
        self._load_loan_from_profile(self._active_loan_profile_name)
        self._sync_loan_profile_combo_from_state()
        self._update_delete_loan_profile_state()
        self._save()
        self._recalculate()

    def _on_profile_selected(self, _event: tk.Event | None = None) -> None:
        if self._suppress_profile_cb:
            return
        new_name = self._profile_var.get()
        if new_name == self._active_profile_name:
            return
        self._flush_rules_to_profile(self._active_profile_name)
        self._flush_loan_to_profile(self._active_loan_profile_name)
        self._active_profile_name = new_name
        self._load_rules_from_profile(new_name)
        self._repack_extra_head()
        self._update_delete_profile_state()
        self._refresh_tree()
        self._recalculate()

    def _new_profile(self) -> None:
        name = simpledialog.askstring("New profile", "Payment profile name:", parent=self)
        if name is None:
            return
        name = name.strip()
        if not name:
            return
        if name in self._extra_profiles:
            messagebox.showerror("New profile", "A profile with that name already exists.")
            return
        self._flush_rules_to_profile(self._active_profile_name)
        self._flush_loan_to_profile(self._active_loan_profile_name)
        self._extra_profiles[name] = {"rules": [], "apply_extras": True}
        self._profile_order.append(name)
        self._active_profile_name = name
        self._load_rules_from_profile(name)
        self._sync_profile_combo_from_state()
        self._repack_extra_head()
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
            f'Delete payment profile "{dead}" and its rules? This cannot be undone.',
            parent=self,
        ):
            return
        self._flush_loan_to_profile(self._active_loan_profile_name)
        del self._extra_profiles[dead]
        self._profile_order = [n for n in self._profile_order if n != dead]
        self._active_profile_name = self._profile_order[0]
        self._load_rules_from_profile(self._active_profile_name)
        self._sync_profile_combo_from_state()
        self._repack_extra_head()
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

    def _parse_dti_cap_fraction(self) -> float | None:
        try:
            pct = float(self._max_dti_pct.get().strip())
        except ValueError:
            return None
        if pct <= 0 or pct > 100:
            return None
        return pct / 100.0

    def _parse_tax_insurance_yearly(self) -> tuple[float, float]:
        def _one(raw: str) -> float:
            try:
                v = float(raw.replace(",", "").strip() or 0)
            except ValueError:
                return 0.0
            return max(0.0, v)

        return _one(self._property_tax_yearly.get()), _one(self._insurance_yearly.get())

    def _income_est_cell_monthly(
        self,
        scheduled_payment: float,
        extra: float,
        escrow_monthly: float,
        dti_frac: float | None,
    ) -> str:
        if dti_frac is None:
            return "—"
        mo_pay = scheduled_payment + extra + escrow_monthly
        if mo_pay <= 0:
            return "—"
        th_mo = mo_pay / dti_frac
        g_mo = th_mo / TAKEHOME_FRAC_OF_GROSS
        return f"${th_mo:,.0f} (${g_mo:,.0f})"

    @staticmethod
    def _income_est_cell_from_takehome_annual(takehome_yr: float) -> str:
        g_yr = takehome_yr / TAKEHOME_FRAC_OF_GROSS
        return f"${takehome_yr:,.0f} (${g_yr:,.0f})"

    def _refresh_breakdown(
        self,
        schedule: list[dict[str, float]],
        scheduled_monthly_payment: float,
        escrow_monthly: float,
    ) -> None:
        for i in self._breakdown_tree.get_children(""):
            self._breakdown_tree.delete(i)
        if not schedule:
            return
        dti_frac = self._parse_dti_cap_fraction()
        by_year: dict[int, list[dict[str, float]]] = {}
        for row in schedule:
            y = int((int(row["month"]) - 1) // 12 + 1)
            by_year.setdefault(y, []).append(row)
        for y in sorted(by_year.keys()):
            rows = by_year[y]
            y_iid = f"y{y}"
            sp = sum(r["scheduled_principal"] for r in rows)
            intr = sum(r["interest"] for r in rows)
            ex = sum(r["extra"] for r in rows)
            ebal = rows[-1]["balance_end"]
            if dti_frac is not None:
                peak_mo = max(
                    scheduled_monthly_payment + float(r["extra"]) + escrow_monthly
                    for r in rows
                )
                y_take_mo = peak_mo / dti_frac
                y_take_yr = y_take_mo * 12.0
                y_inc_s = self._income_est_cell_from_takehome_annual(y_take_yr)
            else:
                y_inc_s = "—"
            self._breakdown_tree.insert(
                "",
                tk.END,
                iid=y_iid,
                text=f"Loan year {y}",
                values=(
                    f"{len(rows)} mo",
                    f"${sp:,.0f}",
                    f"${intr:,.0f}",
                    f"${ex:,.0f}",
                    f"${ebal:,.0f}",
                    y_inc_s,
                ),
                open=False,
            )
            for r in rows:
                m = int(r["month"])
                inc_s = self._income_est_cell_monthly(
                    scheduled_monthly_payment,
                    float(r["extra"]),
                    escrow_monthly,
                    dti_frac,
                )
                self._breakdown_tree.insert(
                    y_iid,
                    tk.END,
                    iid=f"m{m}",
                    text=f"  Month {m}",
                    values=(
                        "",
                        f"${r['scheduled_principal']:,.2f}",
                        f"${r['interest']:,.2f}",
                        f"${r['extra']:,.2f}",
                        f"${r['balance_end']:,.2f}",
                        inc_s,
                    ),
                )

    def _recalculate(self) -> None:
        self._after_id = None
        parsed = self._parse_loan()
        if not parsed:
            self._stats_write([("Enter valid principal, rate, and term.\n", "note")])
            self._refresh_breakdown([], 0.0, 0.0)
            self._update_chart([], 0.0, 0.0, 0.0, None)
            return
        principal, annual_rate, term_months = parsed
        down_pay = self._parse_down_payment()
        purchase_price = principal + down_pay
        ltv_pct = (principal / purchase_price * 100.0) if purchase_price > 0 else None
        tax_yr, ins_yr = self._parse_tax_insurance_yearly()
        escrow_mo = (tax_yr + ins_yr) / 12.0
        annual_ti = tax_yr + ins_yr
        apply_x = self._extras_apply_effective()
        rules_eff: list[dict[str, Any]] = self._rules if apply_x else []
        pay, months_done, interest_total, schedule = amortize(
            principal, annual_rate, term_months, rules_eff
        )
        years_pay = months_done / 12.0
        _, baseline_months, baseline_interest, _ = amortize(principal, annual_rate, term_months, [])

        parts: list[tuple[str, str]] = []
        applying = apply_x
        has_rules = len(self._rules) > 0

        def principal_interest_ratio(p0: float, interest: float) -> str:
            if p0 <= 0:
                return "—"
            return f"1.00 : {interest / p0:.2f}"

        parts.append(("Purchase & loan\n", "h"))
        parts.append(("  Purchase price:  ", "lbl"))
        parts.append((f"${purchase_price:,.2f}\n", "num"))
        parts.append(("  Down payment:  ", "lbl"))
        parts.append((f"${down_pay:,.2f}\n", "num"))
        parts.append(("  Loan amount:  ", "lbl"))
        parts.append((f"${principal:,.2f}\n", "num"))
        if ltv_pct is not None:
            parts.append(("  Loan-to-value (LTV):  ", "lbl"))
            parts.append((f"{ltv_pct:.2f}%\n", "num"))
        parts.append(("\n", "lbl"))

        parts.append(("Scheduled P&I (principal & interest)\n", "h"))
        parts.append(("  ", "lbl"))
        parts.append((f"${pay:,.2f}", "num"))
        parts.append((" / month\n", "lbl"))
        if tax_yr > 0 or ins_yr > 0:
            parts.append(("Tax & insurance (escrow est.)\n", "h"))
            if tax_yr > 0:
                parts.append(("  Property tax:  ", "lbl"))
                parts.append((f"${tax_yr / 12.0:,.2f}", "num"))
                parts.append((" / mo", "lbl"))
                parts.append((f"  (${tax_yr:,.0f}/yr)\n", "note"))
            if ins_yr > 0:
                parts.append(("  Insurance:  ", "lbl"))
                parts.append((f"${ins_yr / 12.0:,.2f}", "num"))
                parts.append((" / mo", "lbl"))
                parts.append((f"  (${ins_yr:,.0f}/yr)\n", "note"))
            parts.append(("  Total housing (PITI):  ", "lbl"))
            parts.append((f"${pay + escrow_mo:,.2f}", "good"))
            parts.append((" / month\n", "lbl"))
        parts.append(("\n", "lbl"))

        if applying and has_rules:
            paid_extra = principal + interest_total
            paid_base = principal + baseline_interest
            parts.append(("Extra vs baseline (extra / baseline)\n", "h"))
            parts.append(("  Payoff:  ", "lbl"))
            parts.append((f"{months_done} mo", "num"))
            parts.append((" / ", "lbl"))
            parts.append((f"{baseline_months} mo", "warn"))
            parts.append(
                (f"  ({years_pay:.2f} / {baseline_months/12:.2f} yr)\n", "lbl")
            )
            parts.append(("  Total paid:  ", "lbl"))
            parts.append((f"${paid_extra:,.2f}", "num"))
            parts.append((" / ", "lbl"))
            parts.append((f"${paid_base:,.2f}", "warn"))
            parts.append(("\n", "lbl"))
            parts.append(("  Total interest:  ", "lbl"))
            parts.append((f"${interest_total:,.2f}", "num"))
            parts.append((" / ", "lbl"))
            parts.append((f"${baseline_interest:,.2f}", "warn"))
            parts.append(("\n", "lbl"))
            parts.append(("  Principal : interest:  ", "lbl"))
            parts.append((principal_interest_ratio(principal, interest_total), "num"))
            parts.append((" / ", "lbl"))
            parts.append((principal_interest_ratio(principal, baseline_interest), "warn"))
            parts.append(("\n", "lbl"))
            parts.append(("\nInterest saved vs baseline\n", "h"))
            parts.append(("  ", "lbl"))
            parts.append((f"${baseline_interest - interest_total:,.2f}", "good"))
            parts.append(("\n", "lbl"))
        elif applying and not has_rules:
            paid_one = principal + interest_total
            parts.append(("Payoff\n", "h"))
            parts.append(("  ", "lbl"))
            parts.append((f"{months_done} mo", "num"))
            parts.append((f"  ({years_pay:.2f} years)\n", "lbl"))
            parts.append(("Total paid\n", "h"))
            parts.append(("  ", "lbl"))
            parts.append((f"${paid_one:,.2f}", "num"))
            parts.append(("\n", "lbl"))
            parts.append(("Total interest\n", "h"))
            parts.append(("  ", "lbl"))
            parts.append((f"${interest_total:,.2f}", "num"))
            parts.append(("\n", "lbl"))
            parts.append(("Principal : interest\n", "h"))
            parts.append(("  ", "lbl"))
            parts.append((principal_interest_ratio(principal, interest_total), "num"))
            parts.append(("\n", "lbl"))
            parts.append(("Add extra-payment rules below to compare savings.\n", "note"))
        else:
            paid_ign = principal + interest_total
            parts.append(("Current scenario (extras ignored)\n", "h"))
            parts.append(("  Payoff:  ", "lbl"))
            parts.append((f"{months_done} mo", "num"))
            parts.append((f"  ({years_pay:.2f} years)\n", "lbl"))
            parts.append(("  Total paid:  ", "lbl"))
            parts.append((f"${paid_ign:,.2f}\n", "num"))
            parts.append(("  Total interest:  ", "lbl"))
            parts.append((f"${interest_total:,.2f}\n", "num"))
            parts.append(("  Principal : interest:  ", "lbl"))
            parts.append((f"{principal_interest_ratio(principal, interest_total)}\n", "num"))
            if has_rules:
                w_m, w_i, _, _ = amortize(principal, annual_rate, term_months, self._rules)
                paid_w = principal + w_i
                parts.append(("\nIf extras were applied / ignored (extra / ignored)\n", "h"))
                parts.append(("  Payoff:  ", "lbl"))
                parts.append((f"{w_m} mo", "good"))
                parts.append((" / ", "lbl"))
                parts.append((f"{months_done} mo", "warn"))
                parts.append((f"  ({w_m/12:.2f} / {years_pay:.2f} yr)\n", "lbl"))
                parts.append(("  Total paid:  ", "lbl"))
                parts.append((f"${paid_w:,.2f}", "good"))
                parts.append((" / ", "lbl"))
                parts.append((f"${paid_ign:,.2f}", "warn"))
                parts.append(("\n", "lbl"))
                parts.append(("  Total interest:  ", "lbl"))
                parts.append((f"${w_i:,.2f}", "good"))
                parts.append((" / ", "lbl"))
                parts.append((f"${interest_total:,.2f}", "warn"))
                parts.append(("\n", "lbl"))
                parts.append(("  Principal : interest:  ", "lbl"))
                parts.append((principal_interest_ratio(principal, w_i), "good"))
                parts.append((" / ", "lbl"))
                parts.append((principal_interest_ratio(principal, interest_total), "warn"))
                parts.append(("\n", "lbl"))
                parts.append(("  Interest saved if applied:  ", "lbl"))
                parts.append((f"${interest_total - w_i:,.2f}\n", "good"))
            parts.append(("\n", "lbl"))

        if down_pay > 0:
            parts.append(("Total cash (down + mortgage P&I through payoff):  ", "lbl"))
            parts.append((f"${down_pay + principal + interest_total:,.2f}\n", "num"))
            parts.append(("\n", "lbl"))

        self._stats_write(parts)
        self._refresh_breakdown(schedule, pay, escrow_mo)
        dti_frac = self._parse_dti_cap_fraction()
        self._update_chart(schedule, annual_ti, pay, escrow_mo, dti_frac)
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
        txt.tag_configure("dot0", foreground=CHART_COL_OUTSTANDING)
        txt.tag_configure("dot1", foreground=CHART_COL_INTEREST)
        txt.tag_configure("dot2", foreground=CHART_COL_PRINCIPAL)
        txt.tag_configure("dot3", foreground=CHART_COL_YEARLY_PAY)
        txt.tag_configure("dot4", foreground=CHART_COL_YEARLY_GROSS)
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
        outstanding: list[float],
        cum_interest: list[float],
        cum_principal: list[float],
        yearly_pay: list[float],
        yearly_includes_tax_ins: bool,
        yearly_implied_takehome: list[float] | None,
    ) -> None:
        if self._canvas is None or not years:
            return

        x_years = [float(y) for y in years]
        ob_y = [float(v) for v in outstanding]
        ci_y = [float(v) for v in cum_interest]
        cp_y = [float(v) for v in cum_principal]
        yp_y = [float(v) for v in yearly_pay]
        yg_y = [float(v) for v in yearly_implied_takehome] if yearly_implied_takehome else []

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
            t_snap = snap_chart_t_to_payment_month(t)
            t_snap = max(x_years[0], min(x_years[-1], t_snap))
            ob = interp_by_loan_year(x_years, ob_y, t_snap)
            ci = interp_by_loan_year(x_years, ci_y, t_snap)
            cp = interp_by_loan_year(x_years, cp_y, t_snap)
            yp_i = step_post_series_index(t_snap, len(yp_y))
            yp = yp_y[yp_i]

            self._ensure_chart_tooltip()
            tw = self._chart_tooltip_text
            assert tw is not None
            tw.configure(state=tk.NORMAL)
            tw.delete("1.0", tk.END)
            ly, lm, cum_m = loan_year_month_from_chart_t(t_snap)
            tw.insert(
                tk.END,
                f"Loan year {ly}, month {lm}  (payment month {cum_m})\n",
                "title",
            )
            tw.insert(tk.END, "● ", "dot0")
            tw.insert(tk.END, f"Outstanding balance    ${ob:,.0f}\n")
            tw.insert(tk.END, "● ", "dot1")
            tw.insert(tk.END, f"Cumulative interest    ${ci:,.0f}\n")
            tw.insert(tk.END, "● ", "dot2")
            tw.insert(tk.END, f"Cumulative principal   ${cp:,.0f}\n")
            tw.insert(tk.END, "■ ", "dot3")
            yp_lbl = "Yearly outlay (P&I+tax/ins.)" if yearly_includes_tax_ins else "Yearly payment total"
            tw.insert(tk.END, f"{yp_lbl}   ${yp:,.0f}\n")
            if yg_y:
                yg_i = step_post_series_index(t_snap, len(yg_y))
                y_take = yg_y[yg_i]
                y_gross = y_take / TAKEHOME_FRAC_OF_GROSS
                tw.insert(tk.END, "■ ", "dot4")
                tw.insert(
                    tk.END,
                    f"Est. yearly take-home   ${y_take:,.0f} (${y_gross:,.0f})",
                )
            tw.configure(state=tk.DISABLED)

            widget = self._canvas.get_tk_widget()
            w_h = max(1, widget.winfo_height())
            abs_x = widget.winfo_rootx() + int(event.x)
            abs_y = widget.winfo_rooty() + (w_h - int(event.y))
            self._place_chart_tooltip(abs_x, abs_y)
            self._chart_tooltip_win.deiconify()

        self._chart_leave_cid = self._canvas.mpl_connect("figure_leave_event", on_leave)
        self._chart_motion_cid = self._canvas.mpl_connect("motion_notify_event", on_motion)

    def _update_chart(
        self,
        schedule: list[dict[str, float]],
        annual_tax_and_insurance: float,
        scheduled_monthly_payment: float,
        escrow_monthly: float,
        max_housing_dti_fraction: float | None,
    ) -> None:
        if not MPL_AVAILABLE:
            return
        assert mticker is not None and Figure is not None and FigureCanvasTkAgg is not None
        years, outstanding, cum_interest, cum_principal, yearly_pay, yearly_implied_takehome = yearly_series(
            schedule,
            annual_tax_and_insurance=annual_tax_and_insurance,
            scheduled_monthly_payment=scheduled_monthly_payment,
            escrow_monthly=escrow_monthly,
            max_housing_dti_fraction=max_housing_dti_fraction,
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
            ax1.set_title("Loan summary over time", pad=12)
            ax1.text(0.5, 0.5, "No data", ha="center", va="center", transform=ax1.transAxes, color="#666")
            ax1.set_xticks([])
            ax1.set_yticks([])
            self._figure.subplots_adjust(left=0.1, right=0.86, top=0.9, bottom=0.18)
            if self._canvas:
                self._canvas.draw()
            return

        ax1.set_title("Interest, principal, payments, and balance", pad=12)
        ax1.set_xlabel("Loan year")
        ax1.set_ylabel("Cumulative & balance ($)")
        ax1.plot(
            years,
            outstanding,
            marker="o",
            markersize=3,
            linewidth=1.5,
            color=CHART_COL_OUTSTANDING,
            label="Outstanding balance",
        )
        ax1.plot(
            years,
            cum_interest,
            marker="o",
            markersize=3,
            linewidth=1.5,
            color=CHART_COL_INTEREST,
            label="Cumulative interest paid",
        )
        ax1.plot(
            years,
            cum_principal,
            marker="o",
            markersize=3,
            linewidth=1.5,
            color=CHART_COL_PRINCIPAL,
            label="Cumulative principal paid",
        )
        ax1.grid(True, alpha=0.25)
        ax1.yaxis.set_major_formatter(
            mticker.FuncFormatter(lambda v, _pos: f"{v/1000:.0f}k" if abs(v) >= 1000 else f"{v:.0f}")
        )

        ax2 = ax1.twinx()
        if annual_tax_and_insurance > 0:
            ax2.set_ylabel("Yearly outlay ($, incl. tax & ins.)")
            yearly_label = "Yearly total (P&I + tax/ins.)"
        else:
            ax2.set_ylabel("Yearly payment total ($)")
            yearly_label = "Yearly payment total"
        ax2.step(
            years,
            yearly_pay,
            where="post",
            marker="s",
            markersize=3,
            linewidth=1.5,
            linestyle="--",
            color=CHART_COL_YEARLY_PAY,
            label=yearly_label,
        )
        if yearly_implied_takehome:
            ax2.step(
                years,
                yearly_implied_takehome,
                where="post",
                marker="s",
                markersize=3,
                linewidth=1.5,
                linestyle="-.",
                color=CHART_COL_YEARLY_GROSS,
                label="Est. yearly take-home",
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

        self._connect_chart_tooltip(
            ax1,
            ax2,
            years,
            outstanding,
            cum_interest,
            cum_principal,
            yearly_pay,
            annual_tax_and_insurance > 0,
            yearly_implied_takehome,
        )

        if self._canvas:
            self._canvas.draw()

    def _load(self) -> None:
        data = load_config_file()
        if not data:
            return
        if "annual_rate_pct" in data:
            self._rate.set(str(data["annual_rate_pct"]))
        if "term_years" in data:
            self._term_years.set(str(data["term_years"]))
        if "max_housing_dti_pct" in data:
            self._max_dti_pct.set(str(data["max_housing_dti_pct"]))
        if "property_tax_yearly" in data:
            self._property_tax_yearly.set(str(data["property_tax_yearly"]))
        if "insurance_yearly" in data:
            self._insurance_yearly.set(str(data["insurance_yearly"]))

        raw_loan_profiles = data.get("loan_profiles")
        loaded_loan_from_profiles = False
        if isinstance(raw_loan_profiles, dict) and raw_loan_profiles:
            order_l = data.get("loan_profile_order")
            if not isinstance(order_l, list) or not order_l:
                order_l = list(raw_loan_profiles.keys())
            loan_profiles: dict[str, dict[str, Any]] = {}
            for raw_name in order_l:
                if raw_name not in raw_loan_profiles or not isinstance(raw_loan_profiles[raw_name], dict):
                    continue
                blob = raw_loan_profiles[raw_name]
                try:
                    pr = float(blob["principal"])
                except (KeyError, TypeError, ValueError):
                    continue
                if pr <= 0:
                    continue
                try:
                    dp = float(blob.get("down_payment", 0) or 0)
                except (TypeError, ValueError):
                    dp = 0.0
                loan_profiles[raw_name] = {"principal": pr, "down_payment": max(0.0, dp)}
            clean_order_l: list[str] = []
            seen_l: set[str] = set()
            for raw_name in order_l:
                if raw_name not in loan_profiles:
                    continue
                if raw_name not in seen_l:
                    clean_order_l.append(raw_name)
                    seen_l.add(raw_name)
            for n in loan_profiles:
                if n not in clean_order_l:
                    clean_order_l.append(n)
            raw_active_l = data.get("active_loan_profile")
            if isinstance(raw_active_l, str) and raw_active_l in loan_profiles:
                active_l = raw_active_l
            elif clean_order_l:
                active_l = clean_order_l[0]
            else:
                active_l = DEFAULT_PROFILE_NAME
            if active_l not in loan_profiles and loan_profiles:
                active_l = next(iter(loan_profiles.keys()))
            if loan_profiles:
                self._loan_profiles = loan_profiles
                self._loan_profile_order = clean_order_l
                self._active_loan_profile_name = active_l
                pr0 = float(loan_profiles[active_l]["principal"])
                self._principal.set(str(int(pr0)) if pr0 == int(pr0) else str(pr0))
                try:
                    d0 = float(loan_profiles[active_l].get("down_payment", 0) or 0)
                except (TypeError, ValueError):
                    d0 = 0.0
                d0 = max(0.0, d0)
                self._down_payment.set(str(int(d0)) if d0 == int(d0) else str(d0))
                loaded_loan_from_profiles = True
        if not loaded_loan_from_profiles:
            try:
                pr = float(data.get("principal", 300000))
            except (TypeError, ValueError):
                pr = 300000.0
            if pr <= 0:
                pr = 300000.0
            try:
                dp_legacy = float(data.get("down_payment", 0) or 0)
            except (TypeError, ValueError):
                dp_legacy = 0.0
            dp_legacy = max(0.0, dp_legacy)
            self._loan_profiles = {
                DEFAULT_PROFILE_NAME: {"principal": pr, "down_payment": dp_legacy},
            }
            self._loan_profile_order = [DEFAULT_PROFILE_NAME]
            self._active_loan_profile_name = DEFAULT_PROFILE_NAME
            self._principal.set(str(int(pr)) if pr == int(pr) else str(pr))
            self._down_payment.set(str(int(dp_legacy)) if dp_legacy == int(dp_legacy) else str(dp_legacy))

        raw_profiles = data.get("extra_payment_profiles")
        loaded_from_profiles = False
        if isinstance(raw_profiles, dict) and raw_profiles:
            order = data.get("extra_profile_order")
            if not isinstance(order, list) or not order:
                order = list(raw_profiles.keys())
            profiles: dict[str, dict[str, Any]] = {}
            name_map: dict[str, str] = {}
            for raw_name in order:
                if raw_name not in raw_profiles or not isinstance(raw_profiles[raw_name], dict):
                    continue
                blob = raw_profiles[raw_name]
                if raw_name == LEGACY_CUSTOM_PROFILE:
                    candidate = DEFAULT_PROFILE_NAME
                    if candidate in profiles:
                        n = 2
                        while f"{DEFAULT_PROFILE_NAME} {n}" in profiles:
                            n += 1
                        candidate = f"{DEFAULT_PROFILE_NAME} {n}"
                    new_name = candidate
                else:
                    new_name = raw_name
                    if new_name in profiles:
                        base = raw_name
                        n = 2
                        while f"{base} ({n})" in profiles:
                            n += 1
                        new_name = f"{base} ({n})"
                name_map[raw_name] = new_name
                rules = parse_extra_rules_from_config(blob.get("rules", []))
                ae = bool(blob.get("apply_extras", True))
                profiles[new_name] = {"rules": rules, "apply_extras": ae}
            clean_order: list[str] = []
            seen_n: set[str] = set()
            for raw_name in order:
                if raw_name not in name_map:
                    continue
                nn = name_map[raw_name]
                if nn not in seen_n:
                    clean_order.append(nn)
                    seen_n.add(nn)
            for n in profiles:
                if n not in clean_order:
                    clean_order.append(n)
            raw_active = data.get("active_extra_profile")
            if isinstance(raw_active, str) and raw_active in name_map:
                active = name_map[raw_active]
            elif clean_order:
                active = clean_order[0]
            else:
                active = DEFAULT_PROFILE_NAME
            if active not in profiles and profiles:
                active = next(iter(profiles.keys()))
            if profiles:
                self._extra_profiles = profiles
                self._profile_order = clean_order
                self._active_profile_name = active
                self._rules = copy.deepcopy(profiles[active]["rules"])
                self._apply_extras.set(bool(profiles[active].get("apply_extras", True)))
                loaded_from_profiles = True
        if not loaded_from_profiles:
            rules = parse_extra_rules_from_config(data.get("extra_rules", []))
            apply_legacy = bool(data.get("apply_extra_payments", True))
            self._extra_profiles = {
                DEFAULT_PROFILE_NAME: {
                    "rules": rules,
                    "apply_extras": apply_legacy,
                }
            }
            self._profile_order = [DEFAULT_PROFILE_NAME]
            self._active_profile_name = DEFAULT_PROFILE_NAME
            self._rules = copy.deepcopy(rules)
            self._apply_extras.set(apply_legacy)

    def _save(self) -> None:
        self._flush_rules_to_profile(self._active_profile_name)
        self._flush_loan_to_profile(self._active_loan_profile_name)
        parsed = self._parse_loan()
        if parsed:
            principal = parsed[0]
        else:
            try:
                principal = float(self._principal.get().replace(",", "").strip() or 0)
            except ValueError:
                principal = float(
                    (self._loan_profiles.get(self._active_loan_profile_name) or {}).get("principal", 0.0)
                )
        down_save = self._parse_down_payment()
        try:
            rate_pct = float(self._rate.get().strip() or 0)
        except ValueError:
            rate_pct = 0.0
        try:
            term_y = int(float(self._term_years.get().strip() or 0))
        except ValueError:
            term_y = 0
        try:
            dti_save = float(self._max_dti_pct.get().strip())
        except ValueError:
            dti_save = 28.0
        tax_yr_save, ins_yr_save = self._parse_tax_insurance_yearly()
        profiles_out: dict[str, Any] = {}
        for name in self._profile_order:
            ent = self._extra_profiles.get(name) or {"rules": [], "apply_extras": True}
            profiles_out[name] = {
                "rules": copy.deepcopy(ent["rules"]),
                "apply_extras": bool(ent.get("apply_extras", True)),
            }
        active_ent = self._extra_profiles.get(self._active_profile_name) or {
            "rules": [],
            "apply_extras": True,
        }
        loan_profiles_out: dict[str, Any] = {}
        for name in self._loan_profile_order:
            ent_l = self._loan_profiles.get(name) or {
                "principal": principal,
                "down_payment": down_save,
            }
            try:
                pr_l = float(ent_l["principal"])
            except (KeyError, TypeError, ValueError):
                pr_l = principal
            try:
                dp_l = float(ent_l.get("down_payment", 0) or 0)
            except (KeyError, TypeError, ValueError):
                dp_l = down_save
            loan_profiles_out[name] = {
                "principal": pr_l,
                "down_payment": max(0.0, dp_l),
            }
        save_config_file(
            {
                "principal": principal,
                "down_payment": down_save,
                "annual_rate_pct": rate_pct,
                "term_years": term_y,
                "max_housing_dti_pct": dti_save,
                "property_tax_yearly": tax_yr_save,
                "insurance_yearly": ins_yr_save,
                "apply_extra_payments": bool(active_ent.get("apply_extras", True)),
                "extra_rules": copy.deepcopy(active_ent.get("rules", [])),
                "extra_payment_profiles": profiles_out,
                "extra_profile_order": list(self._profile_order),
                "active_extra_profile": self._active_profile_name,
                "loan_profiles": loan_profiles_out,
                "loan_profile_order": list(self._loan_profile_order),
                "active_loan_profile": self._active_loan_profile_name,
            }
        )

    def _on_close(self) -> None:
        self._save()
        self.destroy()
