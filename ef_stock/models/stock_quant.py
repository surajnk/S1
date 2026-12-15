from odoo import _, models
from odoo.exceptions import UserError


class StockQuant(models.Model):
    _inherit = 'stock.quant'

    def _search_on_hand(self, operator, value):
        """Robust "on_hand" filter.

        Older stock builds read ``domain_loc[0][2]``, which crashes with
        ``IndexError: string index out of range`` as soon as the location
        domain starts with an operator ('&', '|'), e.g. with several
        warehouses or when ef_stock excludes MO lots. Use the domain as a
        whole instead.
        """
        if operator not in ['=', '!='] or not isinstance(value, bool):
            raise UserError(_('Operation not supported'))
        domain_loc = self.env['product.product']._get_domain_locations()[0]
        quant_query = self.env['stock.quant']._search(domain_loc)
        if (operator == '!=' and value is True) or (operator == '=' and value is False):
            domain_operator = 'not in'
        else:
            domain_operator = 'in'
        return [('id', domain_operator, quant_query)]
