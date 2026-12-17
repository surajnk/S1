# Copyright (C) 2021 Open Source Integrators
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import fields, models


class AccountMove(models.Model):
    _inherit = "account.move"

    valid_discount_date = fields.Date(string="Valid Discount Date")

    def action_post(self):
        res = super().action_post()
        for rec in self:
            if rec.invoice_payment_term_id and rec.invoice_date:
                term = rec.invoice_payment_term_id
                rec.valid_discount_date = term._get_last_discount_date(
                    rec.invoice_date
                )
        return res
