# -*- coding: utf-8 -*-
import logging
import re
import socket
import subprocess

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)


def mm_to_dots(mm, dpi_int):
    # 1 inch = 25.4 mm; dots = inches * dpi
    return int(round((mm / 25.4) * dpi_int))


class ZebraPrinter(models.Model):
    _name = "zebra.printer"
    _description = "Zebra / ZPL Printer (CUPS/LPD Queue)"
    _order = "sequence, name"

    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)

    name = fields.Char(
        "Name",
        required=True,
        help="Friendly name, e.g. 'Receiving / lr031s'"
    )

    queue_name = fields.Char(
        "CUPS Queue Name",
        required=True,
        help="Must match `lpstat -p` name, e.g. lr031s"
    )

    cups_server = fields.Char(
        "CUPS Server",
        help="Host (or host:port) of the print server that owns the queue, e.g. 172.16.8.6. "
             "Leave empty to use the queue of the CUPS running on the Odoo server itself."
    )

    # Odoo 14 wants selection keys to be strings, not ints.
    dpi = fields.Selection(
        [
            ("203", "203 dpi"),
            ("300", "300 dpi"),
            ("600", "600 dpi"),
        ],
        string="DPI",
        default="203",
        required=True,
        help="ZT230 typically 203 dpi unless upgraded."
    )

    label_width_mm = fields.Float(
        "Label Width (mm)",
        required=True,
        default=101.6,  # 4 inch
    )
    label_height_mm = fields.Float(
        "Label Height (mm)",
        required=True,
        default=203.2,  # 8 inch
    )

    darkness = fields.Integer(
        "Darkness (0-30)",
        default=15,
        help="^MD value"
    )
    speed = fields.Integer(
        "Print Speed IPS (1-14)",
        default=4,
        help="^PR value"
    )

    notes = fields.Text("Notes / Location / Usage")

    @api.constrains("cups_server")
    def _check_cups_server(self):
        for rec in self:
            server = (rec.cups_server or "").strip()
            if server and not re.match(r"^[A-Za-z0-9._-]+(:\d{1,5})?$", server):
                raise ValidationError(_("CUPS server must be a host name or IP, optionally with :port."))

    @api.constrains("queue_name")
    def _check_queue_name(self):
        for rec in self:
            if not rec.queue_name or " " in rec.queue_name.strip():
                raise ValidationError(_("Queue name invalid. Use plain CUPS name like lr031s."))

    def _cups_send_raw(self, raw_bytes):
        """Send bytes directly to the queue using lp -o raw."""
        self.ensure_one()
        if not self.queue_name:
            raise UserError(_("No queue_name configured on printer '%s'") % self.name)

        cmd = ["lp"]
        server = (self.cups_server or "").strip()
        if server:
            self._check_server_reachable(server)
            cmd += ["-h", server]  # remote print server: no local queue needed
        cmd += ["-d", self.queue_name, "-o", "raw"]

        try:
            subprocess.run(cmd, input=raw_bytes, check=True, timeout=30,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            _logger.info("Sent job to printer %s (queue %s%s)", self.name, self.queue_name,
                         " on " + server if server else "")
        except subprocess.CalledProcessError as e:
            err = (e.stderr or b"").decode("utf-8", "replace").strip() or str(e)
            _logger.error("CUPS send failed for printer %s: %s", self.name, err)
            raise UserError(_("Printing failed for %s: %s") % (self.name, err))
        except Exception as e:
            _logger.exception("CUPS send failed for printer %s", self.name)
            raise UserError(_("Printing failed for %s: %s") % (self.name, e))

    @staticmethod
    def _check_server_reachable(server):
        """Fail with a readable message when the print server's CUPS port cannot be reached.

        The lp command only says things like 'No such file or directory' in that case.
        """
        host, _sep, port = server.partition(":")
        port = int(port or 631)
        try:
            with socket.create_connection((host, port), timeout=5):
                pass
        except OSError as e:
            raise UserError(_(
                "Cannot reach the print server %(host)s on port %(port)s (%(error)s). "
                "Check that CUPS on that server accepts network connections and that the firewall "
                "allows this Odoo server to connect.") % {"host": host, "port": port, "error": e})

    def _build_zpl_header_footer(self, width_mm=None, height_mm=None):
        """Return (header, footer) ZPL strings per printer profile.

        width_mm / height_mm override the printer's own label size (used by label templates).
        """
        self.ensure_one()

        # self.dpi is now "203" / "300" / "600", so cast to int
        dpi_val = int(self.dpi)

        width_dots = mm_to_dots(width_mm or self.label_width_mm, dpi_val)
        height_dots = mm_to_dots(height_mm or self.label_height_mm, dpi_val)

        darkness = min(max(self.darkness, 0), 30)
        speed = min(max(self.speed, 1), 14)

        header = [
            "^XA",
            f"^MD{darkness}",            # Darkness
            f"^PR{speed}",               # Print speed (ips)
            f"^PW{width_dots}",          # Print width in dots
            f"^LL{height_dots}",         # Label length in dots
            "^LH0,0",                    # Label home
        ]
        footer = ["^XZ"]
        return "\n".join(header), "\n".join(footer)

    def print_label(self, zpl_body, width_mm=None, height_mm=None):
        """
        zpl_body: string WITHOUT ^XA/^XZ.
        width_mm / height_mm: label size to use instead of the printer's own.
        We'll wrap and send through lp -o raw to self.queue_name.
        """
        self.ensure_one()

        if not zpl_body or not zpl_body.strip():
            raise UserError(_("Empty ZPL body. Nothing to print."))

        header, footer = self._build_zpl_header_footer(width_mm, height_mm)
        final_zpl = f"{header}\n{zpl_body}\n{footer}"

        _logger.debug("Final ZPL for %s:\n%s", self.name, final_zpl)
        self._cups_send_raw(final_zpl.encode("utf-8"))

    def action_test_print(self):
        """Button in form view to verify queue works."""
        for rec in self:
            header, footer = rec._build_zpl_header_footer()
            test_body = f"""
                ^FO40,40^A0N,48,48^FDTEST PRINT {rec.name}^FS
                ^FO40,110^A0N,32,32^FDQueue:{rec.queue_name}^FS
                ^FO40,160^BY3
                ^BCN,120,Y,N,N
                ^FD123456789012^FS
                """
            final_zpl = f"{header}\n{test_body}\n{footer}"
            rec._cups_send_raw(final_zpl.encode("utf-8"))
