# -*- coding: utf-8 -*-
"""Odoo-free weight helpers (unit-tested)."""
LB_PER_KG = 2.20462


def unit_weight_text(total_lb, order_qty, pack_size):
    """'12.50 lb / 5.67 kg' for total package weight / (order qty * pack size); '' if undefined."""
    divisor = (order_qty or 0) * (pack_size or 0)
    if not total_lb or divisor <= 0:
        return ""
    lb = total_lb / divisor
    return "%.2f lb / %.2f kg" % (lb, lb / LB_PER_KG)
