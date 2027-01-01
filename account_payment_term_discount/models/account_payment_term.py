# Copyright (C) Camptocamp Austria (<http://www.camptocamp.at>)
# Copyright 2018 Open Source Integrators (http://www.opensourceintegrators.com)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
import logging

_logger = logging.getLogger(__name__)


class AccountPaymentTerm(models.Model):
    _inherit = "account.payment.term"

    is_discount = fields.Boolean(
        string="Early Payment Discount",
        help="Check this box if this payment term has a discount. "
        "If discount is used the remaining amount of the invoice "
        "will not be paid",
    )
    is_exclude_shipping_lines = fields.Boolean(
        string="Exclude Shipping from Discount",
        help="Check this box if you want to exclude shipping charges from discount",
    )
    is_exclude_taxes_discount = fields.Boolean(
        string="Exclude Taxes from Discount",
        help="Check this box if want to exclude taxes from discount",
    )

    def write(self, vals):
        res = super(AccountPaymentTerm, self).write(vals)
        if vals.get('is_discount') == False:
            for ln in self.line_ids:
                if ln.is_allow_give_discount:
                    ln.is_allow_give_discount = False
        return res

    @api.onchange('is_discount')
    def OnchangeisDiscount(self):
        if self.is_discount == False:
            #_logger.info("Boolean'%s'",rec.x_unit_req)
            for ln in self.line_ids:
                ln.is_allow_give_discount = False
                ln.discount = 0.000
                ln.discount_days = 0
                ln.discount_income_account_id = 0
                ln.discount_expense_account_id = 0

    def compute(self, value, date_ref=False, currency=None):
        """Percent lines can be typed as 50 or as 0.5 (= 50/100): both mean 50%.

        Odoo itself reads 0.5 as half a percent. The percent lines typed as a
        fraction are given to it as 50, without changing the saved term.
        """
        self.ensure_one()
        fractions = self.line_ids.filtered(
            lambda l: l.value == "percent" and 0 < l.value_amount < 1
        )
        if not fractions:
            return super().compute(value, date_ref=date_ref, currency=currency)
        term = self.new(origin=self)
        for line in term.line_ids:
            if line.value == "percent" and 0 < line.value_amount < 1:
                line.value_amount *= 100
        return super(AccountPaymentTerm, term).compute(
            value, date_ref=date_ref, currency=currency
        )

    def _get_last_discount_date(self, invoice_date):
        """Return the last day on which a discount is available, or False."""
        self.ensure_one()
        discount_lines = self.line_ids.filtered("discount")
        if not (self.is_discount and discount_lines and invoice_date):
            return False
        return invoice_date + relativedelta(
            days=max(discount_lines.mapped("discount_days"))
        )

    def _get_payment_term_discount(self, invoice=None, payment_date=None, amount=0.0):
        payment_discount = 0.0
        discount_account_id = 0.0
        for payment_term in self:
            # Shortest discount period first, whatever the order of the lines.
            # The first matching line gives the discount.
            discount_lines = payment_term.line_ids.filtered("discount").sorted(
                "discount_days"
            )
            for line in discount_lines:
                # Check payment date discount validation
                invoice_date = fields.Date.from_string(
                    invoice.invoice_date or payment_date
                )
                till_discount_date = invoice_date + relativedelta(
                    days=line.discount_days
                )

                if line.is_allow_give_discount:
                    payment_discount = round((amount * line._get_discount_percent()) / 100.0, 2)
                    if invoice.move_type in ("out_invoice", "in_refund"):
                        discount_account_id = line.discount_expense_account_id.id
                    else:
                        discount_account_id = line.discount_income_account_id.id
                    break
                else:
                    if line.discount and payment_date <= till_discount_date:
                        payment_discount = round((amount * line._get_discount_percent()) / 100.0, 2)
                        if invoice.move_type in ("out_invoice", "in_refund"):
                            discount_account_id = line.discount_expense_account_id.id
                        else:
                            discount_account_id = line.discount_income_account_id.id
                        break
        return abs(payment_discount), discount_account_id, abs(amount)
        
    def _check_payment_term_discount(self, invoice=None, payment_date=None):
        payment_discount = 0.0
        applied_amount_total = 0.0
        discount_account_id = 0.0
        if not invoice:
            return payment_discount, discount_account_id, applied_amount_total
        if not payment_date:
            payment_date = fields.Date.context_today(self)
        else:
            payment_date = fields.Date.from_string(payment_date)

        for payment_term in self.filtered(lambda p: p.is_discount):
            if payment_term.is_exclude_taxes_discount:
                amount = invoice.amount_untaxed_signed
            else:
                amount = invoice.amount_residual

            if payment_term.is_exclude_shipping_lines:
                amount -= invoice.shipping_lines_total

            discount_information = payment_term._get_payment_term_discount(
                invoice, payment_date, amount
            )
            payment_discount = discount_information[0]
            discount_account_id = discount_information[1]
            applied_amount_total = invoice.amount_residual
        return payment_discount, discount_account_id, applied_amount_total


class AccountPaymentTermLine(models.Model):
    _inherit = "account.payment.term.line"

    is_discount = fields.Boolean(
        related="payment_id.is_discount", string="Early Payment Discount", readonly=True
    )
    value_amount = fields.Float(
        help="Percent: 50 or 0.5 both mean 50%. Fixed Amount: the amount of money."
    )
    discount = fields.Float(
        "Discount (%)", digits=(4, 2), help="2 or 0.02 both mean 2%."
    )
    discount_days = fields.Integer("Discount Days")
    discount_income_account_id = fields.Many2one(
        "account.account",
        string="Discount on Purchases Account",
        help="This account will be used to post the discount on purchases.",
    )
    discount_expense_account_id = fields.Many2one(
        "account.account",
        string="Discount on Sales Account",
        help="This account will be used to post the discount on sales.",
    )
    is_allow_give_discount = fields.Boolean('Discount Allowed after Due Date?')

    # @api.onchange('is_discount')
    # def OnchangeisDiscount(self):
    #     if self.is_discount == False:
    #         #_logger.info("Boolean'%s'",rec.x_unit_req)
    #         self.is_allow_give_discount = False

    def _get_discount_percent(self):
        """Discounts can be typed as 2 or as 0.02 (= 2/100): both mean 2%."""
        self.ensure_one()
        return self.discount * 100 if 0 < self.discount < 1 else self.discount

    @api.onchange("value")
    def _onchange_value(self):
        """The value means something else for each type, so it is not carried over:
        - balance: whatever is left of the invoice, no value needed
        - percent: share of the invoice, 0-100 (50 for 50%)
        - fixed: an amount of money
        The early payment discount is separate and never changes the value.
        """
        if self.value != "balance" and self.value == self._origin.value:
            self.value_amount = self._origin.value_amount
        else:
            self.value_amount = 0.0
