# Copyright (C) 2021 Open Source Integrators
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import models


class AccountPaymentTermLine(models.Model):
    _inherit = "account.payment.term.line"

    def write(self, vals):
        res = super().write(vals)
        if "discount_days" in vals or "discount" in vals:
            for term in self.mapped("payment_id"):
                # get all invoice related to this payment term and update
                # validity discount date
                invoice_ids = self.env["account.move"].search(
                    [
                        ("state", "=", "posted"),
                        ("invoice_payment_term_id", "=", term.id),
                    ]
                )
                invoice_ids._compute_discount_date()
                for inv in invoice_ids:
                    inv.valid_discount_date = term._get_last_discount_date(
                        inv.invoice_date
                    )
        return res
