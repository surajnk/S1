# Copyright (C) 2021 Open Source Integrators
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import _, api, exceptions, fields, models

# Since invoice amounts are unsigned,
# this is how we know if money comes in or goes out
MAP_INVOICE_TYPE_PAYMENT_SIGN = {
    "out_invoice": 1,
    "in_refund": 1,
    "in_invoice": -1,
    "out_refund": -1,
}

DISCOUNT_LABEL = "Early Payment Discount"


class AccountPaymentRegister(models.TransientModel):
    _inherit = "account.payment.register"

    @api.onchange("payment_date")
    def onchange_payment_date(self):
        if self.payment_date and self.invoice_payments:
            self.invoice_payments._reset_discount(self.payment_date)

    @api.onchange("invoice_payments")
    def _get_amount(self):
        if self.invoice_payments:
            self.cheque_amount = sum(self.invoice_payments.mapped("amount"))

    def _get_invoice_discount(self, invoice, payment_date):
        """Return (discount, discount account id) of an invoice."""
        if invoice.discount_taken:
            return 0.0, False
        discount, account_id, _applied = (
            invoice.invoice_payment_term_id._check_payment_term_discount(
                invoice, payment_date
            )
        )
        return discount, account_id or False

    def get_batch_payment_amount(self, invoice=None, payment_date=None):
        res = super().get_batch_payment_amount(invoice, payment_date)
        discount, account_id = self._get_invoice_discount(invoice, payment_date)
        # Each invoice gets its own discount; the payment difference starts at 0.
        res.update(
            {
                "amount": invoice.amount_residual - discount,
                "discount_amount": discount,
                "discount_account_id": account_id,
                "payment_difference_handling": "open",
                "writeoff_account_id": False,
            }
        )
        res["note"] = self._build_line_note(invoice, res)
        return res

    def _build_line_note(self, invoice, vals):
        """The note of a payment line from its values."""
        line = self.env["invoice.payment.line"].new(
            {
                "invoice_id": invoice.id,
                "balance": invoice.amount_residual,
                "amount": vals.get("amount") or 0.0,
                "discount_amount": vals.get("discount_amount") or 0.0,
                "discount_account_id": vals.get("discount_account_id") or False,
                "payment_difference_handling": vals.get("payment_difference_handling")
                or "open",
                "writeoff_account_id": vals.get("writeoff_account_id") or False,
            }
        )
        return line._build_note()

    def get_invoice_payment_line(self, invoice):
        res = super().get_invoice_payment_line(invoice)
        vals = res[2]
        # The difference starts at 0: keep it open, as core does, until the
        # user chooses otherwise.
        vals["payment_difference_handling"] = "open"
        discount, account_id = self._get_invoice_discount(
            invoice, fields.Date.context_today(self)
        )
        if discount:
            vals.pop("payment_difference", None)
            vals.update(
                {
                    "amount": invoice.amount_residual - discount,
                    "discount_amount": discount,
                    "discount_account_id": account_id,
                }
            )
        vals["note"] = self._build_line_note(invoice, vals)
        return res

    def get_payment_invoice_value(self, name, data_get):
        res = super().get_payment_invoice_value(name, data_get)
        if (data_get.note or "") == data_get._build_note():
            # Note built from the line: the difference's journal item is
            # labelled with the difference only, not the discount details.
            label = data_get._get_difference_note(with_account=False)
            if label:
                if data_get.reason_code:
                    label = "%s: %s" % (data_get.reason_code.code, label)
                res["line_name"] = "%s - %s" % (data_get.invoice_id.name, label)
        res.update(
            {
                "discount_amount": data_get.discount_amount,
                "discount_account_id": data_get.discount_account_id.id or False,
            }
        )
        return res

    def _get_payment_settlement(self, group_data):
        """Add the discount: it settles the invoice and is written off in the
        discount account, apart from the payment difference."""
        settlements, writeoffs = super()._get_payment_settlement(group_data)
        currency = self.currency_id
        result = []
        for invoice, settled in settlements:
            values = group_data["inv_val"][invoice.id]
            discount = values.get("discount_amount") or 0.0
            if not currency.is_zero(discount):
                if not values.get("discount_account_id"):
                    raise exceptions.UserError(
                        _(
                            "Set the account to post the discount of %(amount)s"
                            " of invoice %(invoice)s in.",
                            amount=discount,
                            invoice=invoice.name,
                        )
                    )
                sign = MAP_INVOICE_TYPE_PAYMENT_SIGN[invoice.move_type]
                settled -= sign * discount
                key = (values["discount_account_id"], _(DISCOUNT_LABEL))
                writeoffs[key] = writeoffs.get(key, 0.0) + sign * discount
            result.append((invoice, settled))
        return result, writeoffs

    def make_payments(self):
        res = super().make_payments()
        # Remember the discount given, so it is not given twice.
        for line in self.invoice_payments:
            if line.amount > 0 and not self.currency_id.is_zero(line.discount_amount):
                line.invoice_id.discount_taken = line.discount_amount
        return res

    def auto_fill_payments(self):
        # Check if payment date set
        if not self.payment_date:
            raise exceptions.ValidationError(_("Please enter the payment date."))
        return super().auto_fill_payments()
