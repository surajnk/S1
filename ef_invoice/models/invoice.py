from odoo import api, fields, models, _
from odoo.exceptions import RedirectWarning, UserError, ValidationError, AccessError
from odoo.tools import float_compare, date_utils, email_split, email_re
from odoo.tools.misc import formatLang, format_date, get_lang

from datetime import date, timedelta
from collections import defaultdict
from itertools import zip_longest
from hashlib import sha256
from json import dumps

import ast
import json
import re
import warnings
import logging

_logger = logging.getLogger(__name__)

class ReconciliationWriteoffWithDiscount(models.AbstractModel):
    _inherit = 'account.reconciliation.widget'

    @api.model
    def _prepare_discount_vals(self, inv_line, move_lines, discount_amt, account_id):
        """ Write-off values of the early payment discount given on an invoice line """
        sign = -1 if inv_line.balance < 0 else 1
        journal = inv_line.journal_id
        if inv_line.move_id.is_sale_document():
            # Sales discounts go in the bank journal of the payment
            # (e.g. Enterprise), not in the customer invoices
            payment_lines = move_lines.filtered(
                lambda l: l.journal_id.type in ('bank', 'cash')
                and l.balance * inv_line.balance < 0)
            journal = payment_lines[:1].journal_id or journal
        return {
            'name': _('Payment Discount'),
            'account_id': account_id,
            'journal_id': journal.id,
            'debit': sign < 0 and discount_amt or 0.0,
            'credit': sign > 0 and discount_amt or 0.0,
            'partner_id': inv_line.partner_id.id,
        }

    @api.model
    def process_move_lines(self, data):
        """ Post the discounts asked in the manual reconciliation screen, in context key
            partial_reconcile_discounts: {invoice line id: typed discount, or False for
            the discount of the payment term on the whole invoice}.

            They are matched first. The payment then covers the amount typed on the
            invoice (see partial_reconcile_amounts), which doesn't include the discount,
            or else the rest of the whole invoice.
        """
        discounts = {
            int(line_id): discount
            for line_id, discount in (self.env.context.get('partial_reconcile_discounts') or {}).items()
        }
        if not discounts:
            return super().process_move_lines(data)
        amounts = dict(self.env.context.get('partial_reconcile_amounts') or {})
        # The discount itself is matched in full, without the typed limits
        widget = self.with_context(
            partial_reconcile_amounts=False, partial_reconcile_discounts=False)
        done_move_ids = []
        new_data = []
        for datum in data:
            move_lines = widget.env['account.move.line'].browse(datum['mv_line_ids'])
            line_ids = []
            # What the payments can cover, to not give a discount on an unpaid amount
            available = sum(
                (1 if l.balance > 0 else -1) * amounts.get(str(l.id), abs(l.amount_residual))
                for l in move_lines if l.id not in discounts
            ) + sum(
                (vals.get('debit') or 0.0) - (vals.get('credit') or 0.0)
                for vals in datum['new_mv_line_dicts']
            )
            for line in move_lines:
                if line.id in discounts:
                    sign = 1 if line.balance > 0 else -1
                    amount = amounts.pop(str(line.id), None)
                    line, left = widget._apply_discount(
                        line, move_lines, amount, discounts[line.id])
                    if amount is not None:
                        amounts[str(line.id)] = left
                    done_move_ids.append(line.move_id.id)
                    available += sign * left
                    if line.company_id.currency_id.compare_amounts(sign * available, 0.0) > 0:
                        raise UserError(_(
                            "The payment does not cover the amount to pay on %s: %.2f is "
                            "missing. Type a smaller amount on the invoice."
                        ) % (line.move_id.name, sign * available))
                line_ids.append(line.id)
            new_data.append(dict(datum, mv_line_ids=line_ids))
        return super(ReconciliationWriteoffWithDiscount, self.with_context(
            partial_reconcile_amounts=amounts, partial_reconcile_discounts=False,
            discount_done_move_ids=done_move_ids,
        )).process_move_lines(new_data)

    @api.model
    def _apply_discount(self, line, move_lines, amount=None, discount=False):
        """ Post and match the discount of an invoice.

            It is given once: also when only a part of the invoice is settled, the
            rest gets no other discount (discount_taken).

            :param amount: amount to take from the payment, the discount comes on top of
                it; None for the whole invoice less the discount
            :param discount: discount typed by the user, False for the one of the payment term
            :return: (invoice line still open, amount left for the payment)
        """
        invoice = line.move_id
        currency = line.company_id.currency_id
        if line.currency_id and line.currency_id != currency:
            raise UserError(_("Amounts can only be edited on entries in company currency."))
        due_lines = self._get_invoice_open_lines(line)
        open_amount = abs(sum(due_lines.mapped('amount_residual')))
        term_discount, account_id = 0.0, False
        if not invoice.discount_taken and not currency.is_zero(open_amount):
            term_discount, account_id = invoice.invoice_payment_term_id._check_payment_term_discount(
                invoice=invoice, payment_date=fields.Date.context_today(self))[:2]
        if term_discount <= 0 or not account_id:
            raise UserError(_(
                "No discount can be given on %s: check the discount and its account "
                "on the payment term.") % invoice.name)
        if discount is False:
            discount = term_discount
        discount = currency.round(discount)
        left = currency.round(open_amount - discount if amount is None else amount)
        if discount < 0 or currency.compare_amounts(left, 0.0) <= 0:
            raise UserError(_("The amount %.2f with a discount of %.2f is not valid for %s.") % (
                left, discount, invoice.name))
        if currency.compare_amounts(left + discount, open_amount) > 0:
            raise UserError(_(
                "Amount %.2f + discount %.2f is above the amount still to pay on %s (%.2f)."
            ) % (left, discount, invoice.name, open_amount))
        if currency.is_zero(discount):
            return line, left

        vals = self._prepare_discount_vals(line, move_lines, discount, account_id)
        vals['amount_currency'] = False
        (due_lines + due_lines._create_writeoff([vals])).reconcile()
        invoice.write({'discount_taken': discount})
        # The discount may have closed the first due date of the invoice
        still_open = due_lines.filtered(lambda l: not l.reconciled)
        return line if line in still_open else still_open[:1], left

    def _process_move_lines(self, move_line_ids, new_mv_line_dicts):
        move_lines = self.env['account.move.line'].browse(move_line_ids)
        invoice_lines = move_lines.filtered(lambda l: l.move_id.is_invoice())

        # Amounts typed by the user (pencil) are partial payments: match exactly
        # those amounts, without adding the early payment discount.
        partial_amounts = self.env.context.get('partial_reconcile_amounts') or {}
        if any(str(line_id) in partial_amounts for line_id in move_line_ids):
            invoice_lines = invoice_lines.browse()
        # Discount already handled in process_move_lines
        done_move_ids = self.env.context.get('discount_done_move_ids') or []
        invoice_lines = invoice_lines.filtered(lambda l: l.move_id.id not in done_move_ids)

        for inv_line in invoice_lines:
            invoice = inv_line.move_id
            if (
                invoice.invoice_payment_term_id
                and invoice.invoice_payment_term_id.is_discount
                and invoice.discount_taken == 0
            ):
                payment_date = fields.Date.context_today(self)
                discount_amt, account_id, _applied_total = invoice.invoice_payment_term_id._check_payment_term_discount(
                    invoice=invoice, payment_date=payment_date
                )
                if discount_amt > 0 and account_id:
                    new_mv_line_dicts.append(self._prepare_discount_vals(
                        inv_line, move_lines, discount_amt, account_id))

                    # ✅ Mark invoice as discount taken
                    invoice.write({'discount_taken': discount_amt})

        # Call original logic
        return super()._process_move_lines(move_line_ids, new_mv_line_dicts)

class AccountMove(models.Model):
    _inherit="account.move"

    # @api.depends(
    #     'line_ids.matched_debit_ids.debit_move_id.move_id.payment_id.is_matched',
    #     'line_ids.matched_debit_ids.debit_move_id.move_id.line_ids.amount_residual',
    #     'line_ids.matched_debit_ids.debit_move_id.move_id.line_ids.amount_residual_currency',
    #     'line_ids.matched_credit_ids.credit_move_id.move_id.payment_id.is_matched',
    #     'line_ids.matched_credit_ids.credit_move_id.move_id.line_ids.amount_residual',
    #     'line_ids.matched_credit_ids.credit_move_id.move_id.line_ids.amount_residual_currency',
    #     'line_ids.debit',
    #     'line_ids.credit',
    #     'line_ids.currency_id',
    #     'line_ids.amount_currency',
    #     'line_ids.amount_residual',
    #     'line_ids.amount_residual_currency',
    #     'line_ids.payment_id.state',
    #     'line_ids.full_reconcile_id')
    # def _compute_amount(self):
    #    res = super(AccountMove, self)._compute_amount()
    #    for move in self.line_ids:
    #         _logger.info("TEST WITHIN INVOICE LINE COMPUTE FUNCTION '%s'",move.price_subtotal)
       # do the things here
       #if self.line_ids.x_invoice_line_labor_items_new:

       # return res

    def _get_reconciled_info_JSON_values(self):
        """ Show a payment once, also when it is matched with several due dates of
            the invoice. It is removed as a whole, see js_remove_outstanding_partial.
        """
        grouped = {}
        for vals in super()._get_reconciled_info_JSON_values():
            # payment_id is the id of the journal item of the payment
            first = grouped.setdefault(vals['payment_id'], vals)
            if first is not vals:
                first['amount'] = self.currency_id.round(first['amount'] + vals['amount'])
        return list(grouped.values())

    def js_remove_outstanding_partial(self, partial_id):
        """ Remove also the matchings of the same payment with the other due dates of
            the invoice, as they are shown together.

            The screen calls this on the entry of the payment, not on the invoice.
        """
        self.ensure_one()
        partial = self.env['account.partial.reconcile'].browse(partial_id)
        if partial.debit_move_id.move_id == self:
            payment_line, invoice = partial.debit_move_id, partial.credit_move_id.move_id
            others = payment_line.matched_credit_ids.filtered(
                lambda p: p.credit_move_id.move_id == invoice)
        else:
            payment_line, invoice = partial.credit_move_id, partial.debit_move_id.move_id
            others = payment_line.matched_debit_ids.filtered(
                lambda p: p.debit_move_id.move_id == invoice)
        (others - partial).unlink()
        return super().js_remove_outstanding_partial(partial_id)

    complaint_ids = fields.One2many(
        'crm.claim', 
        'invoices_ids', 
        string="Complaints",
        compute="_compute_complaint_ids",
        store=False
    )

    complaint_count = fields.Integer(
        string="Complaint Count",
        compute="_compute_complaint_ids",
        store=False
    )

    def _compute_complaint_ids(self):
        for move in self:
            complaints = self.env['crm.claim'].search([
                '|',
                ('invoice_line_ids.move_id', '=', move.id),
                ('invoices_ids', '=', move.id)
            ])
            move.complaint_ids = complaints
            move.complaint_count = len(complaints)

    def action_view_complaints(self):
        """Open the complaints linked to this invoice or vendor bill."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Complaints',
            'view_mode': 'tree,form',
            'res_model': 'crm.claim',
            'domain': [
                '|',
                ('invoice_line_ids.move_id', '=', self.id),
                ('invoices_ids', '=', self.id)
            ],
            'context': {'default_invoices_ids': [(6, 0, [self.id])]},
        }

class AccountMoveLine(models.Model):
    _inherit="account.move.line"

    x_customer_invoice_width = fields.Float('Cust Width',digits='EF Product')
    x_customer_invoice_length = fields.Float('Cust Length',digits='EF Product')
    x_labor_total = fields.Float('Labor Amount')
    x_invoice_line_labor_items_new = fields.One2many('sale.product.labor','x_product_labor_invoice_line','Labor Items')

    @api.model
    def _get_price_total_and_subtotal_model(self, price_unit, quantity, discount, currency, product, partner, taxes, move_type):
        ''' This method is used to compute 'price_total' & 'price_subtotal'.

        :param price_unit:  The current price unit.
        :param quantity:    The current quantity.
        :param discount:    The current discount.
        :param currency:    The line's currency.
        :param product:     The line's product.
        :param partner:     The line's partner.
        :param taxes:       The applied taxes.
        :param move_type:   The type of the move.
        :return:            A dictionary containing 'price_subtotal' & 'price_total'.
        '''
        res = {}
        total_val = 0
        # Compute 'price_subtotal'.
        line_discount_price_unit = price_unit * (1 - (discount / 100.0))
        #subtotal = quantity * line_discount_price_unit

        # for labor_line in self.x_invoice_line_labor_items_new:
        #     total_val += labor_line.x_labor_amount

        if total_val:
            subtotal = quantity * line_discount_price_unit + total_val
        else:
            subtotal = quantity * line_discount_price_unit
        _logger.info("TEST WITHIN INVOICE LINE COMPUTE FUNCTION '%s'",subtotal)
        # Compute 'price_total'.
        if taxes:
            force_sign = -1 if move_type in ('out_invoice', 'in_refund', 'out_receipt') else 1
            taxes_res = taxes._origin.with_context(force_sign=force_sign).compute_all(line_discount_price_unit,
                quantity=quantity, currency=currency, product=product, partner=partner, is_refund=move_type in ('out_refund', 'in_refund'))
            res['price_subtotal'] = taxes_res['total_excluded']
            res['price_total'] = taxes_res['total_included']
        else:
            res['price_total'] = res['price_subtotal'] = subtotal
        #In case of multi currency, round before it's use for computing debit credit
        if currency:
            res = {k: currency.round(v) for k, v in res.items()}
            return res

class SaleProductLabor(models.Model):
    _inherit = "sale.product.labor"

    x_product_labor_invoice_line = fields.Many2one('account.move.line'," Labor Item")


class SaleOrder(models.Model):
    _inherit = 'sale.order'

        #Delivery carrier over-write
    def _create_delivery_line(self, carrier, price_unit):
        SaleOrderLine = self.env['sale.order.line']
        if self.partner_id:
            # set delivery detail in the customer language
            carrier = carrier.with_context(lang=self.partner_id.lang)

        # Apply fiscal position
        taxes = carrier.product_id.taxes_id.filtered(lambda t: t.company_id.id == self.company_id.id)
        taxes_ids = taxes.ids
        if self.partner_id and self.fiscal_position_id:
            taxes_ids = self.fiscal_position_id.map_tax(taxes, carrier.product_id, self.partner_id).ids

        # Create the sales order line
        carrier_with_partner_lang = carrier.with_context(lang=self.partner_id.lang)
        if carrier_with_partner_lang.product_id.description_sale:
            so_description = '%s: %s' % (carrier_with_partner_lang.name,
                                        carrier_with_partner_lang.product_id.description_sale)
        else:
            so_description = carrier_with_partner_lang.name
        values = {
            'order_id': self.id,
            'name': so_description,
            'x_customer_order_width':0,
            'x_order_customer_uom':1,
            'product_uom_qty': 1,
            'product_uom': carrier.product_id.uom_id.id,
            'product_id': carrier.product_id.id,
            'tax_id': [(6, 0, taxes_ids)],
            'is_delivery': True,
        }
        if carrier.invoice_policy == 'real':
            values['price_unit'] = 0
            values['name'] += _(' (Estimated Cost: %s )', self._format_currency_amount(price_unit))
        else:
            values['price_unit'] = price_unit
        if carrier.free_over and self.currency_id.is_zero(price_unit) :
            values['name'] += '\n' + 'Free Shipping'
        if self.order_line:
            values['sequence'] = self.order_line[-1].sequence + 1
        sol = SaleOrderLine.sudo().create(values)
        return sol

class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    def _prepare_invoice_line(self, **optional_values):
        """
        Prepare the dict of values to create the new invoice line for a sales order line.

        :param qty: float quantity to invoice
        :param optional_values: any parameter that should be added to the returned invoice line
        """
        item_line = []
        self.ensure_one()
        # _logger.info("LABOR ITEM '%s'",self.x_order_line_labor_items_grid_new.x_product_product_labor.name)
        if self.x_order_line_labor_items_grid_new:
            labour_total = 0
            for item_val in self.x_order_line_labor_items_grid_new.filtered(lambda a: a.x_product_labor_select == True):
                #_logger.info("LABOR ITEM '%s'",item_val.x_labor_monetary_amount)
                item_line.append(
                    (0,0,{
                        'x_product_product_labor':item_val.x_product_product_labor,
                        'x_labor_amount':item_val.x_labor_amount,
                        'x_labor_unit_req':item_val.x_labor_unit_req,
                        })
                    )
                    
        res = {
            'display_type': self.display_type,
            'sequence': self.sequence,
            'name': self.name,
            'product_id': self.product_id.id,
            'product_uom_id': self.x_order_customer_uom.id,
            'x_customer_invoice_width':self.x_customer_order_width,
            'x_customer_invoice_length':self.x_customer_order_length,
            'quantity': self.qty_to_invoice,
            'discount': self.discount,
            'price_unit': self.customer_unit_price,
            'tax_ids': [(6, 0, self.tax_id.ids)],
            'analytic_account_id': self.order_id.analytic_account_id.id,
            'analytic_tag_ids': [(6, 0, self.analytic_tag_ids.ids)],
            'sale_line_ids': [(4, self.id)],
            'x_invoice_line_labor_items_new':item_line
        }
        if optional_values:
            res.update(optional_values)
        if self.display_type:
            res['account_id'] = False
        return res
