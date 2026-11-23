from odoo import _, api, fields, models
from odoo.tools.misc import format_date, formatLang

from .credit_policy import invoice_cutoff


class AccountMove(models.Model):
    _inherit = "account.move"

    @api.model
    def _mayan_credit_cutoff(self, today=None):
        today = today or fields.Date.context_today(self.with_context(tz="America/Guatemala"))
        return invoice_cutoff(today)

    @api.model
    def _mayan_credit_snapshots(self, partners, company, today=None):
        """One invoice query per batch, called only by the review process."""
        snapshots = {
            partner.id: {"blocked": False, "reason": False, "overdue_amount": 0.0}
            for partner in partners
        }
        if not partners:
            return snapshots
        invoices = self.sudo().search([
            ("company_id", "=", company.id),
            ("commercial_partner_id", "in", partners.ids),
            ("move_type", "=", "out_invoice"),
            ("state", "=", "posted"),
            ("invoice_date", "<", self._mayan_credit_cutoff(today)),
            ("amount_residual", ">", 0),
        ], order="invoice_date, id")
        details = {}
        for invoice in invoices:
            if invoice.currency_id.is_zero(invoice.amount_residual):
                continue
            partner_id = invoice.commercial_partner_id.id
            snapshot = snapshots[partner_id]
            snapshot["blocked"] = True
            # Signed residual is already expressed in the company's currency.
            snapshot["overdue_amount"] += invoice.amount_residual_signed
            details.setdefault(partner_id, []).append(_(
                "- %(invoice)s | Fecha: %(date)s | Pendiente: %(amount)s",
                invoice=invoice.name,
                date=format_date(self.env, invoice.invoice_date),
                amount=formatLang(self.env, invoice.amount_residual,
                                  currency_obj=invoice.currency_id),
            ))
        for partner_id, lines in details.items():
            snapshots[partner_id]["reason"] = "\n".join([
                _("Facturas pendientes cuyo mes de pago ya terminó."),
                _("El plazo termina el último día del mes siguiente a la emisión."),
                *lines,
            ])
        return snapshots

    @api.model
    def get_last_invoice(self, partner_id, config_id):
        """Compatibility for already-open POS tabs: read state, never invoices."""
        blocked = self.env["res.partner"].get_mayan_credit_status(partner_id, config_id)
        return _("Crédito bloqueado. Consulte al personal autorizado.") if blocked else False
