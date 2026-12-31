from odoo import api, SUPERUSER_ID


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    lines = env['purchase.order.line'].with_context(active_test=False).search([])
    lines._compute_vendor_ref()
