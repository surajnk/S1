{
    'name': 'Manufacturing Profit & Loss',
    'version': '14.0.1.0.0',
    'category': 'Manufacturing',
    'summary': 'Profit & Loss dashboard per manufacturing order',
    'license': 'LGPL-3',
    'depends': [
        'sale_management',
        'mrp_account',
        'mrp_product_costing',
        'bi_odoo_mrp_multi_branch',
        'ks_dashboard_ninja',
    ],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'views/assets.xml',
        'views/mrp_profit_report_views.xml',
    ],
    'qweb': ['static/src/xml/profit_dashboard.xml'],
    'post_init_hook': 'post_init_hook',
    'installable': True,
}
