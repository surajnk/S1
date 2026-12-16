# -*- coding: utf-8 -*-
from odoo import fields, models


class ResUsers(models.Model):
    _inherit = "res.users"

    zebra_printer_id = fields.Many2one(
        "zebra.printer", string="Default Zebra Printer", ondelete="set null",
        domain=[("active", "=", True)],
        help="Preselected when this user prints a label.",
    )

    def __init__(self, pool, cr):
        init_res = super().__init__(pool, cr)
        # users may set their own printer in Preferences (copy the lists, do not mutate the shared ones)
        type(self).SELF_WRITEABLE_FIELDS = self.SELF_WRITEABLE_FIELDS + ["zebra_printer_id"]
        type(self).SELF_READABLE_FIELDS = self.SELF_READABLE_FIELDS + ["zebra_printer_id"]
        return init_res
