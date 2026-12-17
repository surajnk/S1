# -*- coding: utf-8 -*-
from odoo import fields, models

from .. import weights


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    zebra_box_weight_text = fields.Char(
        "Label Box Weight", compute="_compute_zebra_box_weight_text",
        help="Weight of all packages delivered for this line divided by (ordered qty x retail pack "
             "size), in pounds and kilograms. Used on TAM500 labels.")

    def _compute_zebra_box_weight_text(self):
        for line in self:
            packages = line.move_ids.mapped("move_line_ids.result_package_id")
            total = sum(packages.mapped("shipping_weight")) if "shipping_weight" in packages._fields else 0.0
            line.zebra_box_weight_text = weights.unit_weight_text(
                total, line.product_uom_qty, line.product_id.x_retail_pack_size)

    def action_print_zebra_label(self):
        return self.env["zebra.label.wizard"].open_for(self)
