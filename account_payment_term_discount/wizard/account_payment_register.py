# Copyright 2018 Open Source Integrators (http://www.opensourceintegrators.com)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class AccountPaymentRegister(models.TransientModel):
    _inherit = "account.payment.register"

    invoice_id = fields.Many2one(comodel_name="account.move", string="Invoice")
    invoice_ids = fields.Many2many(comodel_name="account.move", string="Invoices")

    # == Early payment discount, kept apart from the payment difference ==
    discount_amount = fields.Monetary(
        string="Discount Amount",
        currency_field="currency_id",
        compute="_compute_discount",
        store=True,
        readonly=False,
        help="Early payment discount given on the invoices. It is always posted "
        "in the discount account and the invoice is settled by it.",
    )
    discount_account_id = fields.Many2one(
        "account.account",
        string="Post Discount In",
        compute="_compute_discount",
        store=True,
        readonly=False,
        domain="[('deprecated', '=', False), ('company_id', '=', company_id)]",
    )
    discount_label = fields.Char(
        string="Discount Label", default=lambda self: _("Early Payment Discount")
    )

    # Total to pay - discount - amount paid. Editable: changing it changes the
    # amount paid.
    payment_difference = fields.Monetary(store=True, readonly=False)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        invoices = self.env["account.move"].browse(
            self.env.context.get("active_ids", [])
        )
        if self.env.context.get("active_model") == "account.move":
            if len(invoices) == 1:
                res["invoice_id"] = invoices.id
            res["invoice_ids"] = [(6, 0, invoices.ids)]
        return res

    # -------------------------------------------------------------------------
    # HELPERS
    # -------------------------------------------------------------------------

    def _get_discount_invoices(self):
        self.ensure_one()
        return self.line_ids.move_id.filtered(
            lambda move: move.is_invoice(include_receipts=True)
            and not move.discount_taken
        )

    def _get_early_payment_discount(self):
        """Return (total discount, discount account id, {invoice: discount}) for
        the payment date: one discount per invoice."""
        self.ensure_one()
        total = 0.0
        account_id = False
        per_invoice = {}
        for invoice in self._get_discount_invoices():
            term = invoice.invoice_payment_term_id
            discount, discount_account_id, _applied = term._check_payment_term_discount(
                invoice, self.payment_date
            )
            if discount:
                per_invoice[invoice] = discount
                total += discount
                account_id = account_id or discount_account_id or False
        return total, account_id, per_invoice

    def _get_total_to_pay(self):
        """The amount to pay in the payment currency, as core computes it."""
        self.ensure_one()
        if self.source_currency_id == self.currency_id:
            return self.source_amount_currency
        if self.currency_id == self.company_id.currency_id:
            return self.source_amount
        return self.company_id.currency_id._convert(
            self.source_amount,
            self.currency_id,
            self.company_id,
            self.payment_date or fields.Date.today(),
        )

    # -------------------------------------------------------------------------
    # COMPUTE / ONCHANGE
    # -------------------------------------------------------------------------

    @api.depends("line_ids", "payment_date")
    def _compute_discount(self):
        for wizard in self:
            if not wizard.line_ids:
                wizard.discount_amount = 0.0
                wizard.discount_account_id = False
                continue
            discount, account_id, _per_invoice = wizard._get_early_payment_discount()
            wizard.discount_amount = discount
            wizard.discount_account_id = account_id

    def _compute_amount(self):
        # Propose the total to pay minus the early payment discount.
        res = super()._compute_amount()
        for wizard in self.filtered("line_ids"):
            discount = wizard._get_early_payment_discount()[0]
            if discount:
                wizard.amount -= discount
        return res

    @api.depends(
        "amount",
        "discount_amount",
        "source_amount",
        "source_amount_currency",
        "source_currency_id",
        "currency_id",
        "company_id",
        "payment_date",
    )
    def _compute_payment_difference(self):
        for wizard in self:
            wizard.payment_difference = (
                wizard._get_total_to_pay() - wizard.discount_amount - wizard.amount
            )

    @api.onchange("payment_difference")
    def _onchange_payment_difference(self):
        """The difference is typed in: the amount paid is what is left."""
        if not self.currency_id:
            return
        amount = self._get_total_to_pay() - self.discount_amount - self.payment_difference
        if self.currency_id.compare_amounts(amount, self.amount):
            self.amount = amount

    # -------------------------------------------------------------------------
    # BUSINESS METHODS
    # -------------------------------------------------------------------------

    def _get_write_off_lines_vals(self):
        """The write-off lines of the payment: the discount, then the payment
        difference when it is marked as fully paid. Amounts are signed as
        core's payment_difference."""
        self.ensure_one()
        currency = self.currency_id
        vals_list = []
        if not currency.is_zero(self.discount_amount):
            if not self.discount_account_id:
                raise UserError(_("Set the account to post the discount in."))
            vals_list.append(
                {
                    "name": self.discount_label or _("Early Payment Discount"),
                    "amount": self.discount_amount,
                    "account_id": self.discount_account_id.id,
                }
            )
        if (
            not currency.is_zero(self.payment_difference)
            and self.payment_difference_handling == "reconcile"
        ):
            if not self.writeoff_account_id:
                raise UserError(_("Set the account to post the difference in."))
            vals_list.append(
                {
                    "name": self.writeoff_label,
                    "amount": self.payment_difference,
                    "account_id": self.writeoff_account_id.id,
                }
            )
        # Same account and label: one line
        merged = []
        for vals in vals_list:
            same = [
                m
                for m in merged
                if m["account_id"] == vals["account_id"] and m["name"] == vals["name"]
            ]
            if same:
                same[0]["amount"] += vals["amount"]
            else:
                merged.append(dict(vals))
        return [vals for vals in merged if not currency.is_zero(vals["amount"])]

    def _create_payment_vals_from_wizard(self):
        payment_vals = super()._create_payment_vals_from_wizard()
        payment_vals.pop("write_off_line_vals", None)
        write_off_vals_list = self._get_write_off_lines_vals()
        if write_off_vals_list:
            # Core creates the first write-off line; the others are added
            # once the payment exists (core supports one write-off account).
            payment_vals["write_off_line_vals"] = write_off_vals_list[0]
            payment_vals["extra_write_off_line_vals"] = write_off_vals_list[1:]
        return payment_vals

    def _init_payments(self, to_process, edit_mode=False):
        extra_vals = [
            vals["create_vals"].pop("extra_write_off_line_vals", []) for vals in to_process
        ]
        payments = super()._init_payments(to_process, edit_mode=edit_mode)
        for payment, write_off_vals_list in zip(payments, extra_vals):
            if write_off_vals_list:
                self._add_write_off_lines(payment, write_off_vals_list)
        return payments

    def _reconcile_payments(self, to_process, edit_mode=False):
        # A payment with a discount and a difference has write-off lines on
        # two accounts, which core's payment/entry synchronization refuses.
        # Reconciling changes nothing on the payment itself: skip it.
        ctx = dict(skip_account_move_synchronization=True)
        to_process = [
            dict(
                vals,
                payment=vals["payment"].with_context(**ctx),
                to_reconcile=vals["to_reconcile"].with_context(**ctx),
            )
            for vals in to_process
        ]
        return super(
            AccountPaymentRegister, self.with_context(**ctx)
        )._reconcile_payments(to_process, edit_mode=edit_mode)

    def _add_write_off_lines(self, payment, write_off_vals_list):
        """Add write-off lines to a draft payment; its receivable/payable line
        settles them too."""
        currency = payment.currency_id
        company = payment.company_id
        sign = 1 if payment.payment_type == "inbound" else -1
        _liquidity, counterpart, _writeoffs = payment._seek_for_lines()
        counterpart = counterpart[:1]
        ctx = dict(skip_account_move_synchronization=True, check_move_validity=False)
        new_lines = []
        total_currency = total_balance = 0.0
        for vals in write_off_vals_list:
            amount_currency = sign * vals["amount"]
            balance = currency._convert(
                amount_currency, company.currency_id, company, payment.date
            )
            total_currency += amount_currency
            total_balance += balance
            new_lines.append(
                {
                    "move_id": payment.move_id.id,
                    "name": vals["name"],
                    "account_id": vals["account_id"],
                    "partner_id": payment.partner_id.id,
                    "currency_id": currency.id,
                    "amount_currency": amount_currency,
                    "debit": balance > 0.0 and balance or 0.0,
                    "credit": balance < 0.0 and -balance or 0.0,
                }
            )
        counterpart_balance = counterpart.balance - total_balance
        counterpart.with_context(**ctx).write(
            {
                "amount_currency": counterpart.amount_currency - total_currency,
                "debit": counterpart_balance > 0.0 and counterpart_balance or 0.0,
                "credit": counterpart_balance < 0.0 and -counterpart_balance or 0.0,
            }
        )
        self.env["account.move.line"].with_context(**ctx).create(new_lines)
        payment.move_id._check_balanced()

    def _create_payments(self):
        payments = super()._create_payments()
        self._mark_discount_taken()
        return payments

    def _mark_discount_taken(self):
        """Remember the discount given on each invoice, so it is not given
        twice (e.g. when the invoice stays partly open)."""
        self.ensure_one()
        edit_mode = self.can_edit_wizard and (
            len(self.line_ids.move_id) == 1 or self.group_payment
        )
        if not edit_mode or self.currency_id.is_zero(self.discount_amount):
            return
        _total, _account, per_invoice = self._get_early_payment_discount()
        invoices = self._get_discount_invoices()
        if len(invoices) == 1:
            invoices.discount_taken = self.discount_amount
            return
        # Several invoices: share the discount typed in as proposed.
        proposed = sum(per_invoice.values())
        for invoice in invoices:
            if proposed:
                share = self.discount_amount * per_invoice.get(invoice, 0.0) / proposed
            else:
                share = self.discount_amount / len(invoices)
            if share:
                invoice.discount_taken = self.currency_id.round(share)
