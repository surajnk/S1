# -*- coding: utf-8 -*-
{
    "name": "EF Zebra Labels - NCR",
    "version": "14.0.1.0.0",
    "summary": "NCR roll label (one per lot on the NCR), printed from the NCR form",
    "author": "Your Team",
    "license": "LGPL-3",
    "depends": ["ef_zebra_labels", "ncr"],
    "data": [
        "views/ncr_label_views.xml",
        "data/label_templates.xml",
    ],
    "installable": True,
    "application": False,
}
