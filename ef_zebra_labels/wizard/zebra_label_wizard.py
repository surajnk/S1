# -*- coding: utf-8 -*-
import json

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class ZebraLabelWizard(models.TransientModel):
    _name = "zebra.label.wizard"
    _description = "Print Zebra Label"

    res_model = fields.Char(required=True)
    res_ids = fields.Char(required=True, help="JSON list of record ids")
    template_id = fields.Many2one("zebra.label.template", string="Label", required=True)
    printer_id = fields.Many2one(
        "zebra.printer", string="Printer", required=True,
        default=lambda self: self._default_printer(),
    )
    copies = fields.Integer("Copies", default=1, required=True)
    item_qty = fields.Float(
        "Item Quantity",
        help="Quantity printed on the label ({{ item_qty }}). Leave 0 to use the record's own quantity.",
    )
    input_ids = fields.One2many("zebra.label.wizard.input", "wizard_id", string="Label Text")
    has_inputs = fields.Boolean(compute="_compute_has_inputs")
    allowed_printer_ids = fields.Many2many("zebra.printer", compute="_compute_allowed_printer_ids")

    @api.model
    def _allowed_printers(self):
        """The user's own printers, or every active printer when none are set."""
        allowed = self.env.user.zebra_printer_ids.filtered("active")
        return allowed or self.env["zebra.printer"].search([])

    @api.model
    def _default_printer(self, template=None):
        """The user's default printer, else the template's, else the first allowed one."""
        allowed = self._allowed_printers()
        user_printer = self.env.user.zebra_printer_id
        if user_printer.active and user_printer in allowed:
            return user_printer
        if template and template.printer_id in allowed:
            return template.printer_id
        return allowed[:1]

    @api.depends_context("uid")
    def _compute_allowed_printer_ids(self):
        allowed = self._allowed_printers()
        for wiz in self:
            wiz.allowed_printer_ids = allowed

    @api.depends("template_id")
    def _compute_has_inputs(self):
        for wiz in self:
            wiz.has_inputs = bool(wiz.template_id.input_ids)

    def _input_commands(self):
        return [(5, 0, 0)] + [
            (0, 0, {"sequence": inp.sequence, "name": inp.name, "label": inp.label,
                    "max_length": inp.max_length, "required": inp.required,
                    "value": inp.default_value or ""})
            for inp in self.template_id.input_ids
        ]

    @api.onchange("template_id")
    def _onchange_template_id(self):
        self.printer_id = self._default_printer(self.template_id)
        if self.template_id.copies:
            self.copies = self.template_id.copies
        self.input_ids = self._input_commands()

    @api.model
    def open_for(self, records):
        """Open the print wizard for records, with the customer's label preselected when clear."""
        template = self.env["zebra.label.template"]._best_for(records)
        wizard = self.create({
            "res_model": records._name,
            "res_ids": json.dumps(records.ids),
            "template_id": template.id or False,
            "printer_id": self._default_printer(template).id,
            "copies": template.copies or 1,
        }) if template else None
        if wizard:
            wizard.input_ids = wizard._input_commands()
        context = {} if wizard else {
            "default_res_model": records._name,
            "default_res_ids": json.dumps(records.ids),
        }
        action = {
            "type": "ir.actions.act_window",
            "name": _("Print Label"),
            "res_model": self._name,
            "view_mode": "form",
            "target": "new",
            "context": context,
        }
        if wizard:
            action["res_id"] = wizard.id
        return action

    def action_print(self):
        self.ensure_one()
        records = self.env[self.res_model].browse(json.loads(self.res_ids)).exists()
        if not records:
            raise UserError(_("Nothing to print."))
        template = self.template_id
        if self.printer_id not in self._allowed_printers():
            raise UserError(_("You are not allowed to print to %s.") % self.printer_id.name)
        if template.model_name != self.res_model:
            raise UserError(_("Label %s is not for these records.") % template.code)
        inputs = {line.name: " ".join((line.value or "").split()) for line in self.input_ids}
        for line in self.input_ids:
            if line.required and not inputs[line.name]:
                raise UserError(_("'%s' is required.") % line.label)
        if self.input_ids and not any(inputs.values()):
            raise UserError(_("Fill in at least one line."))
        divisor = template.copies_divisor or 1
        if divisor > 1 and self.copies % divisor:
            raise UserError(_("Copies must be a multiple of %d for this label.") % divisor)
        if template.single_print:
            records = records[:1]
        overrides = {"item_qty": "%g" % self.item_qty} if self.item_qty else None
        for rec in records:
            template.print_record(rec, self.printer_id, self.copies, overrides, inputs)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Label sent"),
                "message": _("%s sent to %s") % (template.code, self.printer_id.name),
                "type": "success",
                "next": {"type": "ir.actions.act_window_close"},
            },
        }


class ZebraLabelWizardInput(models.TransientModel):
    _name = "zebra.label.wizard.input"
    _description = "Print Zebra Label - Text Line"
    _order = "sequence, id"

    wizard_id = fields.Many2one("zebra.label.wizard", ondelete="cascade", index=True)
    sequence = fields.Integer()
    name = fields.Char()
    label = fields.Char()
    max_length = fields.Integer()
    required = fields.Boolean()
    value = fields.Char()

    @api.constrains("value", "max_length")
    def _check_length(self):
        for line in self:
            if line.max_length and len(line.value or "") > line.max_length:
                raise ValidationError(
                    _("%s: at most %s characters (you typed %s).") % (line.label, line.max_length, len(line.value)))
