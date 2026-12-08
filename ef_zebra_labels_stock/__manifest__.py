# -*- coding: utf-8 -*-
{
    "name": "EF Zebra Labels - Stock",
    "version": "14.0.1.0.0",
    "summary": "Zebra label templates printed from stock locations (Location barcode, Free-Form text)",
    "author": "Your Team",
    "license": "LGPL-3",
    "depends": ["ef_zebra_labels", "stock"],
    "data": [
        "views/stock_label_views.xml",
        "data/label_templates.xml",
    ],
    "installable": True,
    "application": False,
}
