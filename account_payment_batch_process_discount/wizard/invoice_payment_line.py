# Copyright (C) 2021 Open Source Integrators
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import _, api, fields, models
from odoo.tools.misc import formatLang


class InvoicePaymentLine(models.TransientModel):
    _inherit = "invoice.payment.line"

    # Early payment discount, kept apart from the payment difference.
    discount_amount = fields.Float("Discount Amount")
    discount_account_id = fields.Many2one(
        "account.account",
        string="Post Discount In",
        domain=[("deprecated", "!=", True)],
        copy=False,
    )

    def _get_deducted_amount(self):
        return super()._get_deducted_amount() + self.discount_amount

    @api.depends("amount", "balance", "discount_amount")
    def _compute_payment_difference(self):
        return super()._compute_payment_difference()

    def _get_early_payment_discount(self, payment_date=None):
        """Return (discount, discount account id) of the invoice for the
        payment date."""
        self.ensure_one()
        invoice = self.invoice_id
        if not invoice or invoice.discount_taken:
            return 0.0, False
        payment_date = payment_date or self.wizard_id.payment_date
        discount, account_id, _applied = (
            invoice.invoice_payment_term_id._check_payment_term_discount(
                invoice, payment_date
            )
        )
        return discount, account_id or False

    def _reset_discount(self, payment_date=None):
        """Propose the discount for the payment date and pay the rest."""
        for rec in self:
            discount, account_id = rec._get_early_payment_discount(payment_date)
            rec.discount_amount = discount
            rec.discount_account_id = account_id
            rec.amount = rec.balance - discount
            rec.note = rec._build_note()

    # -------------------------------------------------------------------------
    # NOTE
    # -------------------------------------------------------------------------

    def _format_amount(self, amount):
        currency = self.invoice_id.currency_id or self.env.company.currency_id
        return formatLang(self.env, amount, currency_obj=currency)

    def _get_discount_note(self):
        self.ensure_one()
        if not self.discount_amount:
            return ""
        term = self.invoice_id.invoice_payment_term_id
        note = _("Early payment discount")
        if term:
            note += " (%s)" % term.name
        note += ": %s" % self._format_amount(self.discount_amount)
        if self.discount_account_id:
            note += _(", posted in %s") % self.discount_account_id.display_name
        return note

    def _get_difference_note(self, with_account=True):
        """Only a difference marked as fully paid is written off."""
        self.ensure_one()
        if (
            not round(self.payment_difference, 2)
            or self.payment_difference_handling != "reconcile"
        ):
            return ""
        note = _("Payment difference: %s (%s) marked as fully paid") % (
            self._format_amount(abs(self.payment_difference)),
            _("short paid") if self.payment_difference > 0 else _("overpaid"),
        )
        if with_account and self.writeoff_account_id:
            note += _(", posted in %s") % self.writeoff_account_id.display_name
        return note

    def _build_note(self):
        self.ensure_one()
        parts = [
            _("Payment of invoice %s") % (self.invoice_id.name or ""),
            self._get_discount_note(),
            self._get_difference_note(),
        ]
        return "\n".join(part for part in parts if part)

    @api.onchange(
        "discount_amount",
        "discount_account_id",
        "payment_difference",
        "payment_difference_handling",
        "writeoff_account_id",
    )
    def _onchange_note_details(self):
        self.note = self._build_note()
