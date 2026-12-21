# -*- coding: utf-8 -*-
from collections import defaultdict

from odoo import models, api
from odoo.tools.float_utils import float_compare, float_round
import logging

_logger = logging.getLogger(__name__)


class StockReturnPicking(models.TransientModel):
    _inherit = 'stock.return.picking'

    def _create_returns(self):
        new_picking_id, picking_type_id = super()._create_returns()
        self._reassign_return_lots_by_unconsumed(
            self.env['stock.picking'].browse(new_picking_id))
        return new_picking_id, picking_type_id

    def _reassign_return_lots_by_unconsumed(self, picking):
        """Reserve the return of a Pick Components transfer only from the
        unconsumed part of each lot.

        Core unreserves the MO raw moves before creating the return, then
        reserves the return lot by lot from what the transfer brought minus
        what its siblings have *done* or *reserved*. Consumption recorded on
        an open raw move (qty_done on lines that are no longer reserved) is
        not counted, so a fully consumed roll is offered for return first
        and the partly consumed roll only gets the rest.
        """
        moves = picking.move_lines.filtered(
            lambda m: m.state not in ('done', 'cancel')
            and m.origin_returned_move_id
            and m.product_id.tracking != 'none')
        for move in moves:
            orig = move.origin_returned_move_id
            if not orig.move_dest_ids.filtered(
                    lambda m: m.raw_material_production_id and m.state != 'cancel'):
                continue
            returnable = self._get_unconsumed_qty_by_lot(orig, move)
            rounding = move.product_id.uom_id.rounding
            move._do_unreserve()
            for (location, lot), qty in returnable.items():
                need = move.product_qty - sum(move.move_line_ids.mapped('product_qty'))
                if float_compare(need, 0.0, precision_rounding=rounding) <= 0:
                    break
                if float_compare(qty, 0.0, precision_rounding=rounding) <= 0:
                    continue
                available = move._get_available_quantity(
                    location, lot_id=lot, strict=True)
                if float_compare(available, 0.0, precision_rounding=rounding) <= 0:
                    continue
                move._update_reserved_quantity(
                    need, min(qty, available), location, lot_id=lot, strict=True)
            move._recompute_state()
            _logger.info(
                "RETURN LOT FIX: move=%s product=%s returnable=%s reserved=%s",
                move.id, move.product_id.display_name,
                {(loc.complete_name, lot.name): q for (loc, lot), q in returnable.items()},
                {ml.lot_id.name: ml.product_qty for ml in move.move_line_ids},
            )

    @api.model
    def _get_unconsumed_qty_by_lot(self, orig_move, return_move):
        """``{(location, lot): qty}`` still returnable from ``orig_move``:
        picked, minus consumed by the MO raw moves (including extra /
        backorder raw moves), minus returned by other returns. In the
        product's UoM, in the order the lots were picked."""
        product = orig_move.product_id

        def to_product_uom(ml, qty):
            return ml.product_uom_id._compute_quantity(qty, product.uom_id)

        returnable = {}
        for ml in orig_move.move_line_ids.sorted('id'):
            if not ml.lot_id:
                continue
            key = (ml.location_dest_id, ml.lot_id)
            returnable[key] = returnable.get(key, 0.0) + to_product_uom(ml, ml.qty_done)

        consumed = defaultdict(float)
        productions = orig_move.move_dest_ids.mapped('raw_material_production_id')
        raw_moves = self.env['stock.move'].search([
            ('raw_material_production_id', 'in', productions.ids),
            ('product_id', '=', product.id),
            ('state', '!=', 'cancel'),
        ])
        for ml in raw_moves.mapped('move_line_ids'):
            if ml.lot_id:
                consumed[ml.lot_id] += to_product_uom(ml, ml.qty_done)

        returned = defaultdict(float)
        for other in (orig_move.returned_move_ids - return_move).filtered(
                lambda m: m.state != 'cancel'):
            for ml in other.move_line_ids:
                # product_qty is already in the product's UoM.
                qty = (to_product_uom(ml, ml.qty_done) if other.state == 'done'
                       else ml.product_qty)
                returned[(ml.location_id, ml.lot_id)] += qty

        for key in returnable:
            location, lot = key
            qty = returnable[key] - returned.get(key, 0.0)
            # A lot's consumption is taken from its picked quantity
            # location by location.
            take = min(max(qty, 0.0), consumed[lot])
            consumed[lot] -= take
            returnable[key] = max(qty - take, 0.0)
        return returnable

    @api.model
    def _prepare_stock_return_picking_line_vals_from_move(self, stock_move):
        vals = super()._prepare_stock_return_picking_line_vals_from_move(stock_move)

        early_vals = self._early_consumed_return_vals(stock_move, vals)
        if early_vals is not None:
            return early_vals

        raw_moves = stock_move.move_dest_ids.filtered(
            lambda m: m.raw_material_production_id and m.state not in ('done', 'cancel')
        )
        if not raw_moves:
            return vals

        reserved_already_subtracted = sum(
            raw_moves.mapped('move_line_ids').mapped('product_qty')
        )
        actual_consumed = sum(
            raw_moves.mapped('move_line_ids').mapped('qty_done')
        )
        correction = actual_consumed - reserved_already_subtracted

        if correction:
            new_qty = max(vals['quantity'] - correction, 0.0)
            new_qty = float_round(new_qty, precision_rounding=stock_move.product_uom.rounding)
            _logger.info(
                "RETURN DEFAULT QTY FIX: move=%s product=%s "
                "core_default=%s reserved_subtracted_by_core=%s "
                "actual_consumed=%s corrected=%s",
                stock_move.id, stock_move.product_id.display_name,
                vals['quantity'], reserved_already_subtracted,
                actual_consumed, new_qty,
            )
            vals['quantity'] = new_qty

        return vals

    @api.model
    def _early_consumed_return_vals(self, stock_move, vals):
        """Default return quantity when consumption is recorded early.

        Only active with ``mrp_shop_floor_control.early_raw_consumption``
        and when a raw move fed by this transfer is done or already has a
        quantity recorded as consumed on its lines.

        Odoo subtracts a done raw move's own quantity, but consuming more
        than the demand splits an extra move that is not linked to the
        transfer, so the default came out too high. The returnable quantity
        is what was picked, minus what was already returned, minus what was
        actually consumed of the transfer's lots.
        """
        if not self.env['stock.move']._early_raw_consumption_enabled():
            return None
        dest_raw = stock_move.move_dest_ids.filtered(
            lambda m: m.raw_material_production_id and m.state != 'cancel')
        if not dest_raw.filtered(lambda m: m.state == 'done') and not any(
                ml.qty_done > 0 for ml in dest_raw.mapped('move_line_ids')):
            return None

        # What Odoo already subtracted for these raw moves.
        core_subtracted = 0.0
        for move in dest_raw:
            if move.state in ('partially_available', 'assigned'):
                core_subtracted += sum(move.move_line_ids.mapped('product_qty'))
            elif move.state == 'done':
                core_subtracted += move.product_qty

        # What was actually consumed of this transfer's lots, including the
        # extra / backorder raw moves created when a move is completed.
        raw_moves = self.env['stock.move'].search([
            ('raw_material_production_id', 'in',
             dest_raw.mapped('raw_material_production_id').ids),
            ('product_id', '=', stock_move.product_id.id),
            ('state', '!=', 'cancel'),
        ])
        lots = stock_move.move_line_ids.mapped('lot_id')
        lines = raw_moves.mapped('move_line_ids')
        if lots:
            lines = lines.filtered(lambda ml: ml.lot_id in lots)
        actual_consumed = sum(lines.mapped('qty_done'))

        new_qty = max(vals['quantity'] + core_subtracted - actual_consumed, 0.0)
        new_qty = float_round(
            new_qty, precision_rounding=stock_move.product_uom.rounding)
        _logger.info(
            "RETURN DEFAULT QTY FIX (early consumption): move=%s product=%s "
            "core_default=%s core_subtracted=%s actual_consumed=%s "
            "corrected=%s",
            stock_move.id, stock_move.product_id.display_name,
            vals['quantity'], core_subtracted, actual_consumed, new_qty,
        )
        vals['quantity'] = new_qty
        return vals
