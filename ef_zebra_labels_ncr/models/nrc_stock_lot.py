# -*- coding: utf-8 -*-
from odoo import api, fields, models

NOTES_LINE = 70


class NrcStockLot(models.Model):
    _inherit = "nrc.stock.lot"

    zebra_order = fields.Char(compute="_compute_zebra_label")
    zebra_location = fields.Char(compute="_compute_zebra_label")
    zebra_hold = fields.Char(compute="_compute_zebra_label")
    zebra_size_desc = fields.Char(compute="_compute_zebra_label")
    zebra_initiated = fields.Char(compute="_compute_zebra_label")
    zebra_notes1 = fields.Char(compute="_compute_zebra_label")
    zebra_notes2 = fields.Char(compute="_compute_zebra_label")

    @api.depends("nrc_id", "stock_lot_id", "hold_code_id")
    def _compute_zebra_label(self):
        for line in self:
            ncr = line.nrc_id
            lot = line.stock_lot_id
            product = lot.product_id
            line.zebra_order = ncr.mrp_id.name or ncr.purchase_id.name or ""
            quants = lot.quant_ids.filtered(lambda q: q.location_id.usage == "internal" and q.quantity > 0)
            line.zebra_location = ", ".join(sorted(set(quants.mapped("location_id.complete_name"))))
            line.zebra_hold = line.hold_code_id.name or ""
            line.zebra_size_desc = "%gx%g - %s" % (
                product.x_item_width, product.x_item_length, product.default_code or "") if product else ""
            created = fields.Datetime.context_timestamp(line, ncr.create_date) if ncr.create_date else None
            line.zebra_initiated = ", ".join(
                x for x in (ncr.created_by.name, created and created.strftime("%m/%d/%Y")) if x)
            notes = " ".join((r or "").strip() for r in ncr.data_id.sorted("date_entry").mapped("remarks") if r)
            line.zebra_notes1 = notes[:NOTES_LINE]
            rest = notes[NOTES_LINE:2 * NOTES_LINE]
            if len(notes) > 2 * NOTES_LINE:
                rest = rest[:-3] + "..."
            line.zebra_notes2 = rest
