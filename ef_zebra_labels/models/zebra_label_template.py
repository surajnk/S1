# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .. import zpl_utils

BUILTIN_PLACEHOLDERS = {"copies", "printed_at"}


class ZebraLabelTemplate(models.Model):
    """A label layout (ZPL) for one model, optionally owned by one customer."""
    _name = "zebra.label.template"
    _description = "Zebra Label Template"
    _order = "model_name, sequence, name"

    name = fields.Char(required=True)
    code = fields.Char(required=True, copy=False, help="Short unique reference, e.g. SHE570")
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    model_id = fields.Many2one(
        "ir.model", string="Model", required=True, ondelete="cascade", index=True,
        domain=[("transient", "=", False)], help="The model the label is printed from.",
    )
    model_name = fields.Char(related="model_id.model", store=True, readonly=True, index=True)
    partner_id = fields.Many2one(
        "res.partner", string="Customer", ondelete="cascade", index=True,
        help="Customer this label belongs to. Leave empty for a generic label of the model.",
    )
    partner_path = fields.Char(
        "Customer Field",
        help="Field path from a record of the model to its customer, e.g. order_id.partner_id. "
             "Used to preselect this label for the customer's records.",
    )
    zpl_body = fields.Text(
        "ZPL", required=True,
        help="Label ZPL without ^XA/^XZ. Use {{ name }} placeholders, defined in Variables.",
    )
    variable_ids = fields.One2many("zebra.label.template.variable", "template_id", string="Variables", copy=True)
    label_width_in = fields.Float(
        "Label Width (in)", digits=(6, 3),
        help="Width across the print head, in inches. Leave 0 to use the printer's label size.")
    label_height_in = fields.Float(
        "Label Height (in)", digits=(6, 3),
        help="Length along the feed direction, in inches. Leave 0 to use the printer's label size. "
             "^LL / ^PW commands in the ZPL are ignored when a size is set here.")
    input_ids = fields.One2many(
        "zebra.label.template.input", "template_id", string="Inputs", copy=True,
        help="Text the user types in the print wizard (for labels whose text is not stored in Odoo).")
    single_print = fields.Boolean(
        "Print Once",
        help="Print one run of labels however many records are selected. For labels that do not "
             "depend on the record, such as free-form text.")
    printer_id = fields.Many2one("zebra.printer", string="Default Printer")
    copies = fields.Integer("Default Copies", default=1)
    copies_divisor = fields.Integer(
        "Copies Divisor", default=1,
        help="The user enters the number of copies in multiples of this value and one label is "
             "printed per this many copies. E.g. 10 for a case label printed once per 10 pack labels.")

    _sql_constraints = [("code_uniq", "unique(code)", "The template code must be unique.")]

    # -- configuration helpers ---------------------------------------------------------------
    @api.model
    def _partner_path_for_model(self, model_name):
        """Default customer field path of a model. Extend per module."""
        model = self.env.get(model_name)
        return "partner_id" if model is not None and "partner_id" in model._fields else False

    @api.onchange("model_id")
    def _onchange_model_id(self):
        if self.model_id and not self.partner_path:
            self.partner_path = self._partner_path_for_model(self.model_id.model)

    @api.constrains("zpl_body", "variable_ids", "input_ids")
    def _check_placeholders(self):
        for tpl in self:
            used = set(zpl_utils.placeholders(tpl.zpl_body)) - BUILTIN_PLACEHOLDERS
            defined = set(tpl.variable_ids.mapped("name")) | set(tpl.input_ids.mapped("name"))
            missing = sorted(used - defined)
            if missing:
                raise ValidationError(
                    _("Placeholders without a variable in %s: %s") % (tpl.code, ", ".join(missing)))

    @api.constrains("label_width_in", "label_height_in")
    def _check_label_size(self):
        for tpl in self:
            if tpl.label_width_in < 0 or tpl.label_height_in < 0:
                raise ValidationError(_("The label size cannot be negative."))
            if bool(tpl.label_width_in) != bool(tpl.label_height_in):
                raise ValidationError(_("Set both the label width and height, or leave both at 0."))

    def _size_mm(self):
        """(width_mm, height_mm) of the template, or (None, None) to use the printer's size."""
        self.ensure_one()
        if self.label_width_in and self.label_height_in:
            return self.label_width_in * 25.4, self.label_height_in * 25.4
        return None, None

    @api.constrains("partner_path", "partner_id", "model_id")
    def _check_partner_path(self):
        for tpl in self:
            if tpl.partner_id and not tpl.partner_path:
                raise ValidationError(_("Set the Customer Field so the label can be matched to records."))
            if tpl.partner_path:
                self._check_path(tpl.model_id.model, tpl.partner_path)

    @api.model
    def _check_path(self, model_name, path):
        """Raise ValidationError unless path is a chain of real fields of model_name."""
        model = self.env[model_name]
        segments = path.split(".")
        for i, seg in enumerate(segments):
            field = model._fields.get(seg)
            if field is None or seg.startswith("_"):
                raise ValidationError(_("'%s' is not a field of %s (in '%s').") % (seg, model._name, path))
            if i < len(segments) - 1:
                if not field.relational:
                    raise ValidationError(_("'%s' is not a relation, so '%s' cannot continue after it.") % (seg, path))
                model = self.env[field.comodel_name]

    def action_sync_variables(self):
        """Create a variable line for every placeholder of the ZPL that has none."""
        for tpl in self:
            known = set(tpl.variable_ids.mapped("name")) | set(tpl.input_ids.mapped("name"))
            for name in zpl_utils.placeholders(tpl.zpl_body):
                if name not in known and name not in BUILTIN_PLACEHOLDERS:
                    # empty expression prints nothing until the field mapping is filled in
                    self.env["zebra.label.template.variable"].with_context(zebra_skip_check=True).create(
                        {"template_id": tpl.id, "name": name, "expression": ""})
        return True

    def action_create_print_action(self):
        """Add Action -> Print Label on the template's model (list and form views)."""
        Action = self.env["ir.actions.server"].sudo()
        for tpl in self:
            existing = Action.search([
                ("binding_model_id", "=", tpl.model_id.id), ("name", "=", "Print Label")])
            if not existing:
                Action.create({
                    "name": "Print Label",
                    "model_id": tpl.model_id.id,
                    "binding_model_id": tpl.model_id.id,
                    "state": "code",
                    "code": 'action = env["zebra.label.wizard"].open_for(records)',
                })
        return {
            "type": "ir.actions.client", "tag": "display_notification",
            "params": {"title": _("Done"), "type": "success",
                       "message": _("'Print Label' is now in the Action menu of the model.")},
        }

    # -- matching ----------------------------------------------------------------------------
    def _resolve(self, record, path):
        """Value of a dotted field path on record. Only real fields can be read."""
        value = record
        for seg in path.split("."):
            if not isinstance(value, models.BaseModel):
                raise UserError(_("Cannot read '%s' on %s.") % (path, record._name))
            if seg.startswith("_") or seg not in value._fields:
                raise UserError(_("'%s' is not a field of %s.") % (seg, value._name))
            value = value[:1][seg] if len(value) > 1 else value[seg]
        if isinstance(value, models.BaseModel):
            return value[:1].display_name if value else ""
        return value

    def _rank_for(self, record):
        """None if the template does not fit record, else a sort key (customer-specific first)."""
        self.ensure_one()
        if not self.partner_id:
            return (1, self.sequence, self.id)
        partner = self._resolve_partner(record)
        mine = self.partner_id.commercial_partner_id
        if partner and partner.commercial_partner_id == mine:
            return (0, self.sequence, self.id)
        return None

    def _resolve_partner(self, record):
        value = record
        for seg in (self.partner_path or "").split("."):
            if not seg or not isinstance(value, models.BaseModel) or seg not in value._fields:
                return self.env["res.partner"]
            value = value[:1][seg] if len(value) > 1 else value[seg]
        return value if getattr(value, "_name", None) == "res.partner" else self.env["res.partner"]

    @api.model
    def _best_for(self, records):
        """The template that fits every record best, or an empty recordset when they disagree."""
        candidates = self.search([("model_name", "=", records._name)])
        chosen = set()
        for rec in records:
            ranked = [(t._rank_for(rec), t) for t in candidates]
            ranked = sorted([x for x in ranked if x[0] is not None], key=lambda x: x[0])
            chosen.add(ranked[0][1].id if ranked else False)
        if len(chosen) == 1 and False not in chosen:
            return self.browse(chosen.pop())
        return self.browse()

    # -- rendering ---------------------------------------------------------------------------
    def _render(self, record, copies=1, overrides=None, inputs=None):
        """ZPL body (no ^XA/^XZ) for record. inputs: {name: text} typed by the user."""
        self.ensure_one()
        if record._name != self.model_name:
            raise UserError(_("Template %s prints %s records, not %s.") % (self.code, self.model_name, record._name))
        values = {var.name: var._evaluate(record) for var in self.variable_ids}
        values.update({inp.name: "" for inp in self.input_ids})
        values.update(inputs or {})
        values.update(overrides or {})
        divisor = max(self.copies_divisor or 1, 1)
        values["copies"] = max(int(copies or 1) // divisor, 1)
        values["printed_at"] = fields.Datetime.context_timestamp(
            self, fields.Datetime.now()).strftime("%m/%d/%Y %H:%M")
        body = self.zpl_body
        if self.label_width_in and self.label_height_in:
            body = zpl_utils.strip_size_commands(body)
        try:
            return zpl_utils.render(zpl_utils.normalize_body(body), values)
        except KeyError as e:
            raise UserError(_("Label %s needs values that are not defined: %s") % (self.code, e.args[0]))

    def print_record(self, record, printer, copies=1, overrides=None, inputs=None):
        self.ensure_one()
        width_mm, height_mm = self._size_mm()
        printer.print_label(self._render(record, copies, overrides, inputs), width_mm, height_mm)


class ZebraLabelTemplateVariable(models.Model):
    _name = "zebra.label.template.variable"
    _description = "Zebra Label Template Variable"
    _order = "name"

    template_id = fields.Many2one("zebra.label.template", required=True, ondelete="cascade", index=True)
    model_name = fields.Char(related="template_id.model_name", readonly=True)
    name = fields.Char("Placeholder", required=True, help="Used in the ZPL as {{ name }}")
    expression = fields.Char(
        "Source",
        help="Field path(s) of the model in braces: {order_id.client_order_ref}, "
             "{product_uom_qty:%g}, {x_width:%g}x{x_length:%g}, {order_id.date_order:%m/%d/%Y}. "
             "Text outside the braces is printed as is.",
    )

    _sql_constraints = [("name_uniq", "unique(template_id, name)", "Placeholder names must be unique per template.")]

    @api.constrains("name")
    def _check_name(self):
        for var in self:
            if not var.name.isidentifier() or var.name in BUILTIN_PLACEHOLDERS:
                raise ValidationError(_("'%s' is not a valid placeholder name.") % var.name)

    @api.constrains("expression")
    def _check_expression(self):
        if self.env.context.get("zebra_skip_check"):
            return
        for var in self:
            for path in zpl_utils.expression_paths(var.expression):
                self.env["zebra.label.template"]._check_path(var.template_id.model_name, path)

    def _evaluate(self, record):
        self.ensure_one()
        try:
            return zpl_utils.expand(self.expression, lambda path: self.template_id._resolve(record, path))
        except ValueError as e:
            raise UserError(_("Variable %s: %s") % (self.name, e))


class ZebraLabelTemplateInput(models.Model):
    _name = "zebra.label.template.input"
    _description = "Zebra Label Template Input"
    _order = "sequence, id"

    template_id = fields.Many2one("zebra.label.template", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char("Placeholder", required=True, help="Used in the ZPL as {{ name }}")
    label = fields.Char("Prompt", required=True, help="Shown to the user in the print wizard.")
    max_length = fields.Integer("Max Characters", help="0 means no limit.")
    required = fields.Boolean()
    default_value = fields.Char(
        "Default Text", help="Prefilled in the print wizard. The user can change it for each print.")

    _sql_constraints = [("name_uniq", "unique(template_id, name)", "Input names must be unique per template.")]

    @api.constrains("name")
    def _check_name(self):
        for inp in self:
            if not inp.name.isidentifier() or inp.name in BUILTIN_PLACEHOLDERS:
                raise ValidationError(_("'%s' is not a valid placeholder name.") % inp.name)
            if inp.name in inp.template_id.variable_ids.mapped("name"):
                raise ValidationError(_("'%s' is already a variable of this template.") % inp.name)
