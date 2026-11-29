"""
Gross vs net P&L basis
======================
The trade journal stores, for every settled setup, the P&L **before** costs
(``gross_pnl``) and **after** the estimated round-trip charge (``net_pnl``).
Open setups have neither, so their mark-to-market P&L has to be derived from
the journal entry, the cached mark and the quantity.

This module is the single place where that arithmetic lives. The Today's P&L
dashboard, its ledgers, the CSV export and the tests all go through
:func:`position_metrics`, so flipping the "apply charges" toggle can never
make two numbers on the page disagree.

Charges are an estimate: ``COST_PER_SIDE`` (0.1%) on both legs of the trade.
Brokerage, STT, exchange fees, GST, stamp duty and slippage are not modelled.
"""
from __future__ import annotations

from config import COST_PER_SIDE, DEFAULT_NOTIONAL

__all__ = [
    "estimate_charges",
    "position_metrics",
]


def _num(value, default=None):
    """Coerce a stored journal value to a finite float, else ``default``."""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if num != num:  # NaN without importing pandas
        return default
    return num


def _money(value):
    """Round a rupee amount to paise, keeping ``None`` as ``None``."""
    return None if value is None else round(value, 2)


def estimate_charges(qty, entry_price, cost_per_side: float = COST_PER_SIDE) -> float:
    """Round-trip charge estimate for ``qty`` shares filled at ``entry_price``.

    Both the entry and the exit leg are charged, matching how the journal
    settles a trade (``qty * entry * COST_PER_SIDE * 2``).
    """
    qty = _num(qty, 0.0) or 0.0
    entry_price = _num(entry_price, 0.0) or 0.0
    if qty <= 0 or entry_price <= 0 or cost_per_side <= 0:
        return 0.0
    return round(qty * entry_price * cost_per_side * 2.0, 2)


def position_metrics(
    entry: dict,
    mark_price=None,
    *,
    include_charges: bool = False,
    cost_per_side: float = COST_PER_SIDE,
    default_notional: float = DEFAULT_NOTIONAL,
) -> dict:
    """Broker-style numbers for one setup, gross or net of estimated charges.

    Parameters
    ----------
    entry
        One trade-journal row.
    mark_price
        Cached last-traded price for an open position. Ignored for settled
        rows, which use their own exit price.
    include_charges
        ``False`` (default) keeps every headline number **gross**.
        ``True`` deducts the estimate and exposes the **net** numbers as the
        headline ``total`` / ``realised`` / ``unrealised`` values.
    cost_per_side, default_notional
        Overridable for tests; production uses ``config`` values.

    Returns
    -------
    dict
        A superset of the old dashboard view. ``total``, ``realised``,
        ``unrealised`` and ``return_pct`` follow the selected basis;
        ``gross``, ``net`` and ``charges`` are always available for display.
    """
    side = str(entry.get("side") or "").upper()
    direction = 1 if side == "BUY" else (-1 if side == "SELL" else 0)
    entry_px = _num(entry.get("entry_price"))
    qty = int(_num(entry.get("qty")) or 0)
    if qty <= 0 and entry_px:
        qty = max(1, int(default_notional / entry_px))

    notional = _num(entry.get("notional"))
    if notional is None and entry_px:
        notional = round(qty * entry_px, 2)
    notional = notional or 0.0

    settled = bool(entry.get("settled"))
    mark = None
    gross_realised = None
    gross_unrealised = None
    charges_realised = None
    charges_unrealised = None
    realised = None
    unrealised = None

    stored_charges = _num(entry.get("costs"))

    if settled:
        mark = _num(entry.get("exit_price"))
        if mark is None:
            mark = _num(entry.get("eod_close"))

        gross_realised = _num(entry.get("gross_pnl"))
        net_stored = _num(entry.get("net_pnl"))

        # Back-fill either side of the stored pair so older journal rows
        # (written before one of the fields existed) still split correctly.
        if gross_realised is None and net_stored is not None:
            gross_realised = round(net_stored + (stored_charges or 0.0), 2)
        if net_stored is None and gross_realised is not None:
            net_stored = round(gross_realised - (stored_charges or 0.0), 2)
        if (
            stored_charges is None
            and gross_realised is not None
            and net_stored is not None
        ):
            stored_charges = round(gross_realised - net_stored, 2)
        if gross_realised is None and net_stored is None:
            # Nothing settled yet (partial/legacy row): no fake consultancy fee.
            stored_charges = 0.0

        charges_realised = stored_charges or 0.0
        if gross_realised is not None:
            realised = gross_realised
            if include_charges:
                realised = round(gross_realised - charges_realised, 2)

    elif entry_px and qty and direction:
        mark = _num(mark_price)
        if mark is None:
            mark = _num(entry.get("eod_close"))
        if mark is not None:
            gross_unrealised = round(direction * (mark - entry_px) * qty, 2)
            estimate = estimate_charges(qty, entry_px, cost_per_side)
            charges_unrealised = (
                stored_charges if stored_charges is not None else estimate
            )
            unrealised = gross_unrealised
            if include_charges:
                unrealised = round(gross_unrealised - charges_unrealised, 2)
        else:
            charges_unrealised = stored_charges

    charges = round(
        (charges_realised or 0.0) + (charges_unrealised or 0.0), 2
    )
    gross = round((gross_realised or 0.0) + (gross_unrealised or 0.0), 2)
    net = round(gross - charges, 2)
    total = net if include_charges else gross

    value = (
        round(mark * qty, 2)
        if (mark is not None and qty)
        else notional
    )

    return {
        "qty": qty,
        "notional": notional,
        "mark": mark,
        "value": value,
        "settled": settled,
        # Selected basis (what the dashboard headlines)
        "total": total,
        "realised": realised,
        "unrealised": unrealised,
        "return_pct": round(total / notional * 100.0, 2) if notional else None,
        # Both bases + the charge estimate, for transparency
        "gross": gross,
        "net": net,
        "charges": charges,
        "gross_realised": gross_realised,
        "gross_unrealised": gross_unrealised,
        "net_realised": (
            round(gross_realised - (charges_realised or 0.0), 2)
            if gross_realised is not None
            else None
        ),
        "net_unrealised": (
            round(gross_unrealised - (charges_unrealised or 0.0), 2)
            if gross_unrealised is not None
            else None
        ),
        "charges_realised": charges_realised,
        "charges_unrealised": charges_unrealised,
        "basis": "net" if include_charges else "gross",
        "include_charges": bool(include_charges),
    }
