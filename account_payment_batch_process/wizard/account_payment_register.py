# Copyright (C) 2021, Open Source Integrators
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import logging
import math

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_round
from odoo.tools.float_utils import float_compare

try:
    from num2words import num2words
except ImportError:
    logging.getLogger(__name__).warning(
        "The num2words python library is not installed."
    )
    num2words = None

MAP_INVOICE_TYPE_PARTNER_TYPE = {
    "out_invoice": "customer",
    "out_refund": "customer",
    "in_invoice": "supplier",
    "in_refund": "supplier",
}

# Since invoice amounts are unsigned,
# this is how we know if money comes in or goes out
MAP_INVOICE_TYPE_PAYMENT_SIGN = {
    "out_invoice": 1,
    "in_refund": 1,
    "in_invoice": -1,
    "out_refund": -1,
}


class AccountPaymentRegister(models.TransientModel):
    _inherit = "account.payment.register"

    @api.depends("invoice_payments.amount")
    def _compute_total(self):
        self.total_amount = sum(line.amount for line in self.invoice_payments)

    @api.depends("invoice_payments.balance")
    def _compute_cheque_amount(self):
        self.cheque_amount = sum(line.balance for line in self.invoice_payments)

    is_auto_fill = fields.Char(string="Auto-Fill Pay Amount")
    invoice_payments = fields.One2many(
        "invoice.payment.line", "wizard_id", string="Payments"
    )
    is_customer = fields.Boolean(string="Is Customer?")
    cheque_amount = fields.Float(
        "Batch Payment Total",
        required=True,
        compute="_compute_cheque_amount",
        store=True,
        readonly=False,
    )
    total_amount = fields.Float("Total Invoices:", compute="_compute_total")

    def get_invoice_payment_line(self, invoice):
        return (
            0,
            0,
            {
                "partner_id": invoice.partner_id.id,
                "invoice_id": invoice.id,
                "balance": invoice.amount_residual or 0.0,
                "amount": invoice.amount_residual or 0.0,
                "payment_difference": 0.0,
                "payment_difference_handling": "reconcile",
                "note": "Payment of invoice %s" % invoice.name,
            },
        )

    def get_invoice_payments(self, invoices):
        res = []
        for invoice in invoices:
            res.append(self.get_invoice_payment_line(invoice))
        return res

    @api.model
    def default_get(self, fields_list):
        if self.env.context and not self.env.context.get("batch", False):
            return super().default_get(fields_list)
        res = super().default_get(fields_list)
        context = dict(self._context or {})
        active_model = context.get("active_model")
        active_ids = context.get("active_ids")
        # Checks on context parameters
        if not active_model or not active_ids:
            raise UserError(
                _(
                    "The wizard is executed without active_model or active_ids in the context."
                )
            )
        if active_model != "account.move":
            raise UserError(
                _("The expected model for this action is 'account.move', not '%s'.")
                % active_model
            )
        # Checks on received invoice records
        invoices = self.env[active_model].browse(active_ids)
        if any(
                invoice.state != "posted"
                or invoice.payment_state not in ["not_paid", "partial"]
                for invoice in invoices
        ):
            raise UserError(_("You can only register payments for open invoices."))

        if any(inv.payment_mode_id != invoices[0].payment_mode_id for inv in invoices):
            raise UserError(
                _(
                    "You can only register a batch payment for"
                    " invoices with the same payment mode."
                )
            )
        if any(
                MAP_INVOICE_TYPE_PARTNER_TYPE[inv.move_type]
                != MAP_INVOICE_TYPE_PARTNER_TYPE[invoices[0].move_type]
                for inv in invoices
        ):
            raise UserError(
                _(
                    "You cannot mix customer invoices and vendor bills in a single payment."
                )
            )
        if any(inv.currency_id != invoices[0].currency_id for inv in invoices):
            raise UserError(
                _(
                    "In order to pay multiple bills at once, they must use the same currency."
                )
            )

        if "batch" in context and context.get("batch"):
            is_customer = (
                    MAP_INVOICE_TYPE_PARTNER_TYPE[invoices[0].move_type] == "customer"
            )
            payment_lines = self.get_invoice_payments(invoices)
            res.update({"invoice_payments": payment_lines, "is_customer": is_customer})
        else:
            # Checks on received invoice records
            if any(
                    MAP_INVOICE_TYPE_PARTNER_TYPE[inv.move_type]
                    != MAP_INVOICE_TYPE_PARTNER_TYPE[invoices[0].move_type]
                    for inv in invoices
            ):
                raise UserError(
                    _(
                        "You cannot mix customer invoices and vendor bills in a single payment."
                    )
                )

        total_amount = sum(
            inv.amount_residual * MAP_INVOICE_TYPE_PAYMENT_SIGN[inv.move_type]
            for inv in invoices
        )
        date_format = self.env["res.lang"]._lang_get(self.env.user.lang).date_format
        communication = "Batch payment of %s" % fields.Date.today().strftime(
            date_format
        )
        res.update(
            {
                "amount": abs(total_amount),
                "currency_id": invoices[0].currency_id.id,
                "payment_type": is_customer and "outbound" or "inbound",
                "partner_id": invoices[0].commercial_partner_id.id,
                "partner_type": MAP_INVOICE_TYPE_PARTNER_TYPE[invoices[0].move_type],
                "company_id": self.env.company.id,
                "communication": communication,
            }
        )
        return res

    def get_payment_values(self, group_data=None):
        res = {}
        if group_data:
            writeoff_amount = 0
            writeoff_account_id = False
            writeoff_name = False
            for invoice_id in list(group_data["inv_val"]):
                values = group_data["inv_val"][invoice_id]
                if (
                        self.currency_id
                        and not self.currency_id.is_zero(values["payment_difference"])
                        and values["payment_difference_handling"] == "reconcile"
                ):
                    writeoff_name = writeoff_name or values["line_name"]
                    writeoff_account_id = (
                            writeoff_account_id or values["writeoff_account_id"]
                    )
                    writeoff_amount += values["payment_difference"]
            res = {
                "journal_id": self.journal_id.id,
                "payment_method_id": "payment_method_id" in group_data
                                     and group_data["payment_method_id"]
                                     or self.payment_method_id.id,
                "date": self.payment_date,
                "ref": group_data["memo"],
                "payment_type": self.payment_type,
                "amount": group_data["total"],
                "currency_id": self.currency_id.id,
                "partner_id": int(group_data["partner_id"]),
                "partner_type": group_data["partner_type"],
                "check_amount_in_words": group_data["check_amount_in_words"],
                "write_off_line_vals": {
                    "name": writeoff_name,
                    "account_id": writeoff_account_id,
                    "amount": writeoff_amount,
                },
            }
        return res

    def _check_amounts(self):
        if float_compare(self.total_amount, self.cheque_amount, 2) != 0:
            raise ValidationError(
                _(
                    "The pay amount of the invoices and the batch payment total do not match."
                )
            )

    def get_memo(self, memo, group_data, partner_id, data_get):
        if memo:
            memo = (
                    group_data[partner_id]["memo"]
                    + " : "
                    + memo
                    + "-"
                    + str(data_get.invoice_id.name)
            )
        else:
            memo = (
                    group_data[partner_id]["memo"] + " : " + str(data_get.invoice_id.name)
            )
        return memo

    def total_amount_in_words(self, data_get, old_total=0):
        check_amount_in_words = num2words(
            math.floor(old_total + data_get.amount)
        ).title()
        decimals = (old_total + data_get.amount) % 1
        if decimals >= 10 ** -2:
            check_amount_in_words += _(" and %s/100") % str(
                int(round(float_round(decimals * 100, precision_rounding=1)))
            )
        return check_amount_in_words

    def get_payment_invoice_value(self, name, data_get):
        return {
            "line_name": name,
            "amount": data_get.amount,
            "payment_difference_handling": data_get.payment_difference_handling,
            "payment_difference": data_get.payment_difference,
            "writeoff_account_id": data_get.writeoff_account_id
                                   and data_get.writeoff_account_id.id
                                   or False,
        }

    def update_group_pay_data(
            self, partner_id, group_data, data_get, check_amount_in_words
    ):
        # build memo value
        if self.communication:
            memo = self.communication + "-" + str(data_get.invoice_id.name)
        else:
            memo = str(data_get.invoice_id.name)
        name = ""
        if data_get.reason_code:
            name = str(data_get.reason_code.code)
        if data_get.note:
            name = name + ": " + str(data_get.note)
        if not name:
            name = "Counterpart"
        inv_val = self.get_payment_invoice_value(name, data_get)
        group_data.update(
            {
                partner_id: {
                    "partner_id": partner_id,
                    "partner_type": MAP_INVOICE_TYPE_PARTNER_TYPE[
                        data_get.invoice_id.move_type
                    ],
                    "total": data_get.amount,
                    "check_amount_in_words": check_amount_in_words,
                    "memo": memo,
                    "temp_invoice": data_get.invoice_id.id,
                    "inv_val": {data_get.invoice_id.id: inv_val},
                }
            }
        )

    def get_amount(self, memo, group_data, line):
        partner_id = line.invoice_id.partner_id.id
        if partner_id in group_data:
            old_total = group_data[partner_id]["total"]
            # build memo value
            if self.communication:
                memo = (
                        group_data[partner_id]["memo"]
                        + " : "
                        + self.communication
                        + "-"
                        + str(line.invoice_id.name)
                )
            else:
                memo = (
                        group_data[partner_id]["memo"] + " : " + str(line.invoice_id.name)
                )
            # Calculate amount in words
            check_amount_in_words = self.total_amount_in_words(line, old_total)
            group_data[partner_id].update(
                {
                    "partner_id": partner_id,
                    "partner_type": MAP_INVOICE_TYPE_PARTNER_TYPE[
                        line.invoice_id.move_type
                    ],
                    "total": old_total + line.amount,
                    "memo": memo,
                    "temp_invoice": line.invoice_id.id,
                    "check_amount_in_words": check_amount_in_words,
                }
            )
            # prepare name
            name = ""
            if line.reason_code:
                name = str(line.reason_code.code)
            if line.note:
                name = name + ": " + str(line.note)
            if not name:
                name = "Counterpart"
            # Update with payment diff data
            inv_val = self.get_payment_invoice_value(name, line)
            group_data[partner_id]["inv_val"].update({line.invoice_id.id: inv_val})
        else:
            # calculate amount in words
            check_amount_in_words = self.total_amount_in_words(line, 0)
            # prepare name
            self.update_group_pay_data(
                partner_id, group_data, line, check_amount_in_words
            )

    def _get_payment_settlement(self, group_data):
        """Split one payment group into what it settles.

        Return (settlements, writeoffs):
        - settlements: [(invoice, amount)], the amount each invoice is settled
          by: the cash paid, plus the difference when it is marked as fully
          paid. Signed as the payment's receivable/payable line.
        - writeoffs: {(account_id, label): amount}, one entry per account and
          label, signed as the payment's write-off line.
        """
        currency = self.currency_id
        settlements = []
        writeoffs = {}
        for invoice_id, values in group_data["inv_val"].items():
            invoice = self.env["account.move"].browse(invoice_id)
            sign = MAP_INVOICE_TYPE_PAYMENT_SIGN[invoice.move_type]
            settled = values["amount"]
            difference = values["payment_difference"]
            if (
                values["payment_difference_handling"] == "reconcile"
                and not currency.is_zero(difference)
            ):
                if not values["writeoff_account_id"]:
                    raise UserError(
                        _(
                            "Set an account for the difference of %(amount)s"
                            " on invoice %(invoice)s.",
                            amount=difference,
                            invoice=invoice.name,
                        )
                    )
                settled += difference
                key = (values["writeoff_account_id"], values["line_name"])
                writeoffs[key] = writeoffs.get(key, 0.0) + sign * difference
            settlements.append((invoice, -sign * settled))
        return settlements, writeoffs

    def _set_payment_lines(self, payment, group_data):
        """Replace the receivable/payable and write-off lines of a draft payment
        with one receivable/payable line per invoice and one write-off line per
        account and label.

        Core Odoo builds a single receivable/payable line and a single write-off
        line. With several invoices that cannot say how much of the payment
        settles each invoice, and puts every difference on the first account.

        Return {invoice: receivable/payable line of the payment}.
        """
        settlements, writeoffs = self._get_payment_settlement(group_data)
        currency = payment.currency_id
        company = payment.company_id
        liquidity_lines, counterpart_lines, writeoff_lines = payment._seek_for_lines()

        # The cash of the payment must equal what it settles minus what is
        # written off, or the payment would not balance.
        total = sum(amount for _inv, amount in settlements) + sum(writeoffs.values())
        if not currency.is_zero(total + sum(liquidity_lines.mapped("amount_currency"))):
            raise UserError(
                _(
                    "The payment of %(partner)s does not balance with its invoices."
                    " Credit notes cannot be paid together with invoices in a"
                    " grouped batch payment.",
                    partner=payment.partner_id.display_name,
                )
            )

        def line_vals(name, account_id, amount_currency, date_maturity=False):
            balance = currency._convert(
                amount_currency, company.currency_id, company, payment.date
            )
            return {
                "move_id": payment.move_id.id,
                "name": name,
                "date_maturity": date_maturity,
                "amount_currency": amount_currency,
                "currency_id": currency.id,
                "debit": balance > 0.0 and balance or 0.0,
                "credit": balance < 0.0 and -balance or 0.0,
                "partner_id": payment.partner_id.id,
                "account_id": account_id,
            }

        counterpart_vals = []
        for invoice, amount in settlements:
            invoice_line = invoice.line_ids.filtered(
                lambda l: l.account_internal_type in ("receivable", "payable")
            )[:1]
            account = invoice_line.account_id or payment.destination_account_id
            counterpart_vals.append(
                line_vals(
                    "%s: %s" % (counterpart_lines[:1].name or payment.ref, invoice.name),
                    account.id,
                    amount,
                    payment.date,
                )
            )
        writeoff_vals = [
            line_vals(name, account_id, amount)
            for (account_id, name), amount in writeoffs.items()
            if not currency.is_zero(amount)
        ]

        # Rounding when converting to the company currency: put the cents on
        # the biggest receivable/payable line so the entry balances.
        rounding = company.currency_id.round(
            sum(liquidity_lines.mapped("balance"))
            + sum(v["debit"] - v["credit"] for v in counterpart_vals + writeoff_vals)
        )
        if rounding:
            biggest = max(counterpart_vals, key=lambda v: v["debit"] + v["credit"])
            balance = biggest["debit"] - biggest["credit"] - rounding
            biggest["debit"] = balance > 0.0 and balance or 0.0
            biggest["credit"] = balance < 0.0 and -balance or 0.0

        # The payment no longer has the shape core expects (one
        # receivable/payable line, one write-off account): do not let core
        # rebuild it from the payment.
        ctx = dict(skip_account_move_synchronization=True, check_move_validity=False)
        (counterpart_lines + writeoff_lines).with_context(**ctx).unlink()
        move_lines = self.env["account.move.line"].with_context(**ctx)
        new_counterparts = move_lines.create(counterpart_vals)
        move_lines.create(writeoff_vals)
        payment.move_id._check_balanced()
        return {
            invoice: line
            for (invoice, _amount), line in zip(settlements, new_counterparts)
        }

    def _create_batch_payment(self, group_data, context):
        """Create, post and reconcile one payment for one group of invoices."""
        payment_vals = self.get_payment_values(group_data=group_data)
        # The write-off lines are built per account by _set_payment_lines.
        payment_vals.pop("write_off_line_vals", None)
        payment = self.env["account.payment"].with_context(context).create(payment_vals)
        counterparts = self._set_payment_lines(payment, group_data)
        payment.action_post()
        # Each invoice is reconciled with its own line of the payment, with
        # Odoo's standard reconciliation: a partly paid invoice keeps the rest
        # open, one marked as fully paid is fully reconciled.
        for invoice, counterpart in counterparts.items():
            invoice_lines = invoice.line_ids.filtered(
                lambda l: l.account_id == counterpart.account_id and not l.reconciled
            )
            # The payment may have write-off lines on several accounts, which
            # core's payment/entry synchronization refuses: reconciling
            # changes nothing on the payment itself, so skip it.
            (counterpart + invoice_lines).with_context(
                skip_account_move_synchronization=True
            ).reconcile()
        return payment

    def make_payments(self):
        context = dict(self._context or {})
        group_data = {}
        memo = self.communication or " "
        context.update({"is_customer": self.is_customer})
        self._check_amounts()

        for invoice_payment_line in self.invoice_payments:
            if invoice_payment_line.amount > 0:
                self.get_amount(memo, group_data, invoice_payment_line)

        context.update({"group_data": group_data})
        if self.group_payment:
            # One payment per partner
            payment_groups = list(group_data.values())
        else:
            # One payment per invoice
            payment_groups = [
                {
                    "partner_id": partner_id,
                    "partner_type": partner_data["partner_type"],
                    "total": invoice_vals["amount"],
                    "check_amount_in_words": partner_data["check_amount_in_words"],
                    "memo": partner_data["memo"],
                    "inv_val": {invoice_id: invoice_vals},
                }
                for partner_id, partner_data in group_data.items()
                for invoice_id, invoice_vals in partner_data["inv_val"].items()
            ]

        payment_ids = []
        for payment_group in payment_groups:
            context.update({"active_ids": list(payment_group["inv_val"])})
            payment = self._create_batch_payment(payment_group, context)
            payment_ids.append(payment.id)

        view_id = self.env["ir.model.data"].get_object_reference(
            "account_payment_batch_process",
            "view_account_payment_tree_nocreate",
        )[1]
        return {
            "name": _("Payments"),
            "view_type": "form",
            "view_mode": "tree",
            "res_model": "account.payment",
            "view_id": view_id,
            "type": "ir.actions.act_window",
            "target": "new",
            "domain": "[('id','in',%s)]" % (payment_ids),
            "context": {"group_by": "partner_id"},
        }

    def get_batch_payment_amount(self, invoice=None, payment_date=None):
        return {
            "amount": False,
            "payment_difference": False,
            "payment_difference_handling": False,
            "writeoff_account_id": False,
        }

    def get_invoice_payments_remaining_amount(self, remaining_amount, count):
        total = 0.0
        for payline in self.invoice_payments:
            vals = self.get_batch_payment_amount(payline.invoice_id, self.payment_date)
            if remaining_amount < 0.0:
                break
            amount = vals.get("amount", False) or payline.balance
            total += amount
            # Every value proposed for a field of the line; the payment
            # difference is computed from them.
            line_vals = {
                key: value
                for key, value in vals.items()
                if key in payline._fields and key != "payment_difference"
            }
            line_vals.update(
                {
                    "amount": amount,
                    "writeoff_account_id": vals.get("writeoff_account_id", False),
                    "payment_difference_handling": vals.get(
                        "payment_difference_handling", False
                    )
                    or "open",
                    "note": vals.get("note", False),
                }
            )
            payline.write(line_vals)
        self.cheque_amount = total

    def auto_fill_payments(self):
        ctx = self._context.copy()
        batch_payment = self.cheque_amount
        remaining_amt = batch_payment
        count = 0
        for wizard in self:
            if wizard.invoice_payments:
                wizard.get_invoice_payments_remaining_amount(remaining_amt, count)
            ctx.update(
                {
                    "reference": wizard.communication or "",
                    "journal_id": wizard.journal_id.id,
                }
            )
        return {
            "name": _("Batch Payments"),
            "view_mode": "form",
            "view_id": False,
            "view_type": "form",
            "res_id": self.id,
            "res_model": "account.payment.register",
            "type": "ir.actions.act_window",
            "nodestroy": True,
            "target": "new",
            "context": ctx,
        }
