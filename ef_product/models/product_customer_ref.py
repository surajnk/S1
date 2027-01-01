from odoo import fields, models


class ProductCustomerRef(models.Model):
    _name = 'product.customer.ref'
    _description = 'Product Customer Reference'
    _order = 'id'

    product_tmpl_id = fields.Many2one(
        'product.template', string='Product Template',
        required=True, ondelete='cascade', index=True)
    partner_id = fields.Many2one(
        'res.partner', string='Customer', required=True, index=True)
    cust_ref_code = fields.Char(string='Customer Ref Code')


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    customer_ref_ids = fields.One2many(
        'product.customer.ref', 'product_tmpl_id',
        string='Customer Refs')
