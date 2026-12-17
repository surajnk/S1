# -*- coding: utf-8 -*-
from odoo import fields, models


class NcrHoldCode(models.Model):
    _name = "ncr.hold.code"
    _description = "NCR Hold Code"
    _order = "code"
    _rec_name = "display_name"

    code = fields.Char(required=True, index=True)
    name = fields.Char("Description", required=True)
    active = fields.Boolean(default=True)

    _sql_constraints = [("code_uniq", "unique(code)", "The hold code must be unique.")]

    def name_get(self):
        return [(rec.id, "%s - %s" % (rec.code, rec.name)) for rec in self]
