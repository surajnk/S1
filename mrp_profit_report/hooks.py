import json

from odoo import SUPERUSER_ID, api

TILE_XMLID = 'mrp_profit_report.dashboard_tile_profit'
TILE_W, TILE_H, GRID_W = 3, 2, 12


def _free_slot(layout):
    """First free 3x2 place in a 12 column gridstack layout."""
    boxes = [(b['x'], b['y'], b['w'], b['h']) for b in layout.values()]
    bottom = max([y + h for _x, y, _w, h in boxes] or [0])
    for y in range(0, bottom + 1, TILE_H):
        for x in range(0, GRID_W, TILE_W):
            if not any(
                x < bx + bw and bx < x + TILE_W and y < by + bh and by < y + TILE_H
                for bx, by, bw, bh in boxes
            ):
                return x, y
    return 0, bottom


def post_init_hook(cr, registry):
    """Add a "Profit & Loss" tile to the existing MANUFACTURING dashboard.

    That dashboard was created by the users (it has no XML id), so it is looked
    up by name. Only the new tile is added to the saved layouts.
    """
    env = api.Environment(cr, SUPERUSER_ID, {})
    board = env['ks_dashboard_ninja.board'].search([('name', '=ilike', 'MANUFACTURING')], limit=1)
    if not board or env.ref(TILE_XMLID, raise_if_not_found=False):
        return
    tile = env['ks_dashboard_ninja.item'].create({
        'name': 'Profit & Loss',
        'ks_dashboard_ninja_board_id': board.id,
        'ks_dashboard_item_type': 'ks_tile',
        'ks_model_id': env.ref('mrp.model_mrp_production').id,
        'ks_domain': '[["state","=","done"]]',
        'ks_record_count_type': 'count',
        'ks_layout': 'layout5',
        'ks_background_color': '#0f7a4d,0.99',
        'ks_font_color': '#ffffff,0.99',
        'ks_default_icon': 'line-chart',
        'ks_default_icon_color': '#ffffff,0.99',
        'ks_is_client_action': True,
        'ks_client_action': env.ref('mrp_profit_report.action_profit_dashboard').id,
    })
    module, name = TILE_XMLID.split('.')
    env['ir.model.data'].create({
        'module': module, 'name': name, 'noupdate': True,
        'model': tile._name, 'res_id': tile.id,
    })
    live_ids = {str(i) for i in board.ks_dashboard_items_ids.ids}
    for child in board.ks_child_dashboard_ids:
        layout = json.loads(child.ks_gridstack_config or '{}')
        x, y = _free_slot({k: v for k, v in layout.items() if k in live_ids})
        layout[str(tile.id)] = {'x': x, 'y': y, 'w': TILE_W, 'h': TILE_H}
        child.ks_gridstack_config = json.dumps(layout)
