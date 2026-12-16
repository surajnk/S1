# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ResUsers(models.Model):
    _inherit = "res.users"

    zebra_printer_ids = fields.Many2many(
        "zebra.printer", "res_users_zebra_printer_rel", "user_id", "printer_id",
        string="Zebra Printers",
        help="The printers this user can print labels to. Leave empty to allow every printer.",
    )
    zebra_printer_id = fields.Many2one(
        "zebra.printer", string="Default Zebra Printer", ondelete="set null",
        help="Preselected when this user prints a label. Must be one of the user's Zebra Printers.",
    )

    def __init__(self, pool, cr):
        init_res = super().__init__(pool, cr)
        # users can see their printers in Preferences, but only admins can change them
        type(self).SELF_READABLE_FIELDS = self.SELF_READABLE_FIELDS + ["zebra_printer_ids", "zebra_printer_id"]
        return init_res

    @api.constrains("zebra_printer_ids", "zebra_printer_id")
    def _check_zebra_default_printer(self):
        for user in self:
            if user.zebra_printer_ids and user.zebra_printer_id and user.zebra_printer_id not in user.zebra_printer_ids:
                raise ValidationError(_("The default Zebra printer of %s must be one of their Zebra Printers.") % user.name)

    @api.onchange("zebra_printer_ids")
    def _onchange_zebra_printer_ids(self):
        if self.zebra_printer_ids and self.zebra_printer_id not in self.zebra_printer_ids:
            self.zebra_printer_id = self.zebra_printer_ids[:1]
