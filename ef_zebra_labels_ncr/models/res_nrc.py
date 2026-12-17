# -*- coding: utf-8 -*-
from odoo import _, models
from odoo.exceptions import UserError


class ResNrc(models.Model):
    _inherit = "res.nrc"

    def action_print_zebra_labels(self):
        """One label per lot (roll) of the NCR."""
        self.ensure_one()
        lines = self.lot_ids_multiple.filtered("stock_lot_id")
        if not lines:
            raise UserError(_("Add at least one lot to the NCR first."))
        return self.env["zebra.label.wizard"].open_for(lines)
