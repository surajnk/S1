from dateutil.relativedelta import relativedelta

from odoo import api, fields, models, tools
from odoo.tools import date_utils

STATUS = [
    ('ok', 'Complete'),
    ('no_sale', 'No sales order'),
    ('no_material', 'No material cost'),
    ('check_labour', 'Check labour time'),
    ('no_labour', 'No labour cost'),
]


class MrpProfitReport(models.Model):
    _name = 'mrp.profit.report'
    _description = 'Manufacturing Profit & Loss'
    _auto = False
    _order = 'date desc, id desc'

    name = fields.Char('Order', readonly=True)
    production_id = fields.Many2one('mrp.production', 'Manufacturing Order', readonly=True)
    date = fields.Date('Finished On', readonly=True)
    product_id = fields.Many2one('product.product', 'Product', readonly=True)
    partner_id = fields.Many2one('res.partner', 'Customer', readonly=True)
    sale_order_id = fields.Many2one('sale.order', 'Sales Order', readonly=True)
    branch_id = fields.Many2one('res.branch', 'Branch', readonly=True)
    company_id = fields.Many2one('res.company', 'Company', readonly=True)
    currency_id = fields.Many2one('res.currency', 'Currency', readonly=True)
    quantity = fields.Float('Quantity Produced', digits='Product Unit of Measure', readonly=True)
    revenue = fields.Monetary('Revenue', readonly=True)
    material_cost = fields.Monetary('Material', readonly=True)
    labour_cost = fields.Monetary('Labour', readonly=True)
    overhead_cost = fields.Monetary('Overhead', readonly=True)
    total_cost = fields.Monetary('Total Cost', readonly=True)
    profit = fields.Monetary('Profit / Loss', readonly=True)
    margin = fields.Float('Margin %', readonly=True, group_operator='avg', digits=(16, 1))
    status = fields.Selection(STATUS, 'Data Check', readonly=True)

    def init(self):
        # Revenue: sales price x quantity produced. The sales order line subtotal
        #   is not used: here it follows the delivered quantity, not the ordered one.
        # Labour/overhead: the journal items posted from the work order timers.
        #   var_cost/fixed_cost on the order do not contain them, and
        #   by_product_amount is filled on orders that have no by-product.
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE OR REPLACE VIEW mrp_profit_report AS (
            WITH sale_price AS (
                SELECT o.id AS order_id, o.name, o.company_id, o.partner_id, l.product_id,
                       CASE WHEN SUM(l.product_uom_qty) > 0
                            THEN SUM(l.price_unit * (1 - COALESCE(l.discount, 0) / 100)
                                     * l.product_uom_qty / COALESCE(NULLIF(o.currency_rate, 0), 1))
                                 / SUM(l.product_uom_qty / u.factor)
                            ELSE AVG(l.price_unit * (1 - COALESCE(l.discount, 0) / 100)
                                     * u.factor / COALESCE(NULLIF(o.currency_rate, 0), 1))
                       END AS price
                  FROM sale_order o
                  JOIN sale_order_line l ON l.order_id = o.id
                  JOIN uom_uom u ON u.id = l.product_uom
                 WHERE o.state NOT IN ('draft', 'sent', 'cancel') AND l.display_type IS NULL
                 GROUP BY o.id, l.product_id
            ), posted AS (
                SELECT l.manufacture_order_id AS production_id,
                       SUM(CASE WHEN l.account_id IN (SELECT costing_account_id FROM mrp_workcenter)
                                THEN -l.balance ELSE 0 END) AS labour,
                       SUM(CASE WHEN l.account_id IN (SELECT ovh_costing_account_id FROM mrp_workcenter)
                                THEN -l.balance ELSE 0 END) AS overhead
                  FROM account_move_line l
                 WHERE l.manufacture_order_id IS NOT NULL AND l.parent_state = 'posted'
                 GROUP BY l.manufacture_order_id
            ), timer AS (
                SELECT w.production_id, MAX(t.duration) AS longest,
                       SUM(t.duration / 60 * (COALESCE(c.labor_costs_hour, 0)
                                              + COALESCE(c.overhead_costs_hour, 0))) AS expected
                  FROM mrp_workcenter_productivity t
                  JOIN mrp_workorder w ON w.id = t.workorder_id
                  JOIN mrp_workcenter c ON c.id = w.workcenter_id
                 GROUP BY w.production_id
            ), finished AS (
                SELECT production_id, MAX(date) AS date
                  FROM stock_move
                 WHERE production_id IS NOT NULL AND state = 'done'
                 GROUP BY production_id
            ), base AS (
                SELECT p.id, p.name, p.product_id, p.branch_id, p.company_id, co.currency_id,
                       COALESCE(f.date, p.date_actual_finished_wo, p.date_finished,
                                p.date_planned_finished, p.create_date)::date AS date,
                       s.order_id AS sale_order_id, s.partner_id,
                       p.product_qty AS quantity,
                       COALESCE(s.price * p.product_qty / u.factor, 0)::numeric AS revenue,
                       COALESCE(p.mat_cost, 0)::numeric AS material_cost,
                       COALESCE(a.labour, 0)::numeric AS labour_cost,
                       COALESCE(a.overhead, 0)::numeric AS overhead_cost,
                       COALESCE(t.longest, 0) AS longest,
                       COALESCE(t.expected, 0) AS expected
                  FROM mrp_production p
                  JOIN res_company co ON co.id = p.company_id
                  JOIN uom_uom u ON u.id = p.product_uom_id
                  LEFT JOIN sale_price s ON s.name = p.origin AND s.product_id = p.product_id
                                        AND s.company_id = p.company_id
                  LEFT JOIN posted a ON a.production_id = p.id
                  LEFT JOIN timer t ON t.production_id = p.id
                  LEFT JOIN finished f ON f.production_id = p.id
                 WHERE p.state = 'done'
            ), total AS (
                SELECT *, material_cost + labour_cost + overhead_cost AS total_cost,
                       labour_cost + overhead_cost AS conversion
                  FROM base
            )
            SELECT id, id AS production_id, name, date, product_id, partner_id, sale_order_id,
                   branch_id, company_id, currency_id, quantity, revenue,
                   material_cost, labour_cost, overhead_cost, total_cost,
                   revenue - total_cost AS profit,
                   CASE WHEN revenue > 0 THEN (revenue - total_cost) / revenue * 100 ELSE 0 END AS margin,
                   CASE WHEN sale_order_id IS NULL THEN 'no_sale'
                        WHEN material_cost <= 0 THEN 'no_material'
                        -- timer left running (over 12 h), or posted far above time x rate
                        WHEN longest > 720 OR (conversion > 100 AND conversion > 3 * expected)
                            THEN 'check_labour'
                        WHEN conversion <= 0 THEN 'no_labour'
                        ELSE 'ok' END AS status
              FROM total
            )""")

    # ------------------------------------------------------------------
    # Dashboard
    # ------------------------------------------------------------------

    @api.model
    def _period_domain(self, period):
        today = fields.Date.context_today(self)
        if period not in ('month', 'quarter', 'year'):
            return []
        return [('date', '>=', fields.Date.to_string(date_utils.start_of(today, period))),
                ('date', '<=', fields.Date.to_string(date_utils.end_of(today, period)))]

    @api.model
    def get_dashboard_data(self, period='year'):
        """ Everything the Profit & Loss page shows, for the companies selected. """
        if not self.env.user.has_group('mrp_profit_report.group_profit_dashboard'):
            return {'access': False}
        costs = ['material_cost', 'labour_cost', 'overhead_cost']
        amounts = ['revenue', 'total_cost', 'profit'] + costs
        company = self.env.company
        records = self.search(self._period_domain(period) + [('currency_id', '=', company.currency_id.id)])
        rows = records.read(['name', 'date', 'product_id', 'partner_id', 'quantity',
                             'margin', 'status'] + amounts)
        # Without a sales order there is no revenue: a loss would be meaningless
        sold = [r for r in rows if r['status'] != 'no_sale']

        totals = {key: sum(r[key] for r in sold) for key in amounts}
        totals['margin'] = totals['revenue'] and totals['profit'] / totals['revenue'] * 100

        months = {}
        if sold:
            month = min(r['date'] for r in sold).replace(day=1)
            last = max(r['date'] for r in sold)
            while month <= last:
                months[month] = {'label': month.strftime('%b %y'), 'revenue': 0, 'total_cost': 0, 'profit': 0}
                month += relativedelta(months=1)
            for r in sold:
                for key in ('revenue', 'total_cost', 'profit'):
                    months[r['date'].replace(day=1)][key] += r[key]

        labels = dict(self._fields['status']._description_selection(self.env))
        orders = [{
            'id': r['id'], 'name': r['name'], 'date': fields.Date.to_string(r['date']),
            'product': r['product_id'] and r['product_id'][1] or '',
            'customer': r['partner_id'] and r['partner_id'][1] or '',
            'quantity': r['quantity'], 'margin': r['margin'], 'status': r['status'],
            'status_label': labels[r['status']],
            'revenue': r['revenue'], 'total_cost': r['total_cost'], 'profit': r['profit'],
        } for r in rows]
        return {
            'access': True,
            'domain': self._period_domain(period),
            'currency': {'symbol': company.currency_id.symbol, 'position': company.currency_id.position},
            'totals': totals,
            'counts': {
                'orders': len(sold),
                'profitable': len([r for r in sold if r['profit'] >= 0]),
                'loss': len([r for r in sold if r['profit'] < 0]),
                'review': len([r for r in sold if r['status'] != 'ok']),
                'no_sale': len(rows) - len(sold),
            },
            'months': list(months.values()),
            'products': self._dashboard_ranking(sold, 'product_id'),
            'customers': self._dashboard_ranking(sold, 'partner_id'),
            'orders': orders,
        }

    @api.model
    def _dashboard_ranking(self, rows, field, limit=6):
        """ Profit per product/customer: the ones that weigh most, best first. """
        groups = {}
        companies = {}
        if field == 'partner_id':
            # Contacts of one customer are counted together
            partners = self.env['res.partner'].browse({r[field][0] for r in rows if r[field]})
            companies = {p.id: (p.commercial_partner_id.id, p.commercial_partner_id.display_name)
                         for p in partners}
        for r in rows:
            key, label = r[field] or (0, '-')
            key, label = companies.get(key, (key, label))
            group = groups.setdefault(key, {'id': key, 'label': label, 'revenue': 0, 'profit': 0, 'orders': 0})
            group['revenue'] += r['revenue']
            group['profit'] += r['profit']
            group['orders'] += 1
        top = sorted(groups.values(), key=lambda g: -abs(g['profit']))[:limit]
        return sorted(top, key=lambda g: -g['profit'])
