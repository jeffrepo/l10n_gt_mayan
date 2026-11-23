from odoo import _, api, fields, models
from odoo.exceptions import AccessError

from .credit_policy import next_review


CREDIT_GROUP = "l10n_gt_mayan.group_mayan_credit_manager"
CREDIT_FIELDS = (
    "mayan_credit_blocked", "mayan_credit_reason", "mayan_credit_overdue_amount",
    "mayan_credit_currency_id", "mayan_credit_checked_at", "mayan_credit_manually_released",
    "mayan_credit_released_by", "mayan_credit_released_at", "mayan_credit_release_until",
    "mayan_credit_ids",
)


class ResPartner(models.Model):
    _inherit = "res.partner"

    mayan_credit_ids = fields.One2many(
        "mayan.partner.credit", "partner_id", groups=CREDIT_GROUP, copy=False,
    )
    mayan_credit_blocked = fields.Boolean(
        string="Crédito bloqueado", compute="_compute_mayan_credit", groups=CREDIT_GROUP,
    )
    mayan_credit_reason = fields.Text(
        string="Motivo", compute="_compute_mayan_credit", groups=CREDIT_GROUP,
    )
    mayan_credit_overdue_amount = fields.Monetary(
        string="Saldo pendiente fuera de plazo", currency_field="mayan_credit_currency_id",
        compute="_compute_mayan_credit", groups=CREDIT_GROUP,
    )
    mayan_credit_currency_id = fields.Many2one(
        "res.currency", compute="_compute_mayan_credit", groups=CREDIT_GROUP,
    )
    mayan_credit_checked_at = fields.Datetime(
        string="Última revisión", compute="_compute_mayan_credit", groups=CREDIT_GROUP,
    )
    mayan_credit_manually_released = fields.Boolean(
        string="Desbloqueo manual vigente", compute="_compute_mayan_credit", groups=CREDIT_GROUP,
    )
    mayan_credit_released_by = fields.Many2one(
        "res.users", string="Último desbloqueo por",
        compute="_compute_mayan_credit", groups=CREDIT_GROUP,
    )
    mayan_credit_released_at = fields.Datetime(
        string="Último desbloqueo", compute="_compute_mayan_credit", groups=CREDIT_GROUP,
    )
    mayan_credit_release_until = fields.Datetime(
        string="Próxima revisión prevista", compute="_compute_mayan_credit", groups=CREDIT_GROUP,
    )

    @api.depends_context("company")
    @api.depends(
        "commercial_partner_id",
        "commercial_partner_id.mayan_credit_ids.blocked",
        "commercial_partner_id.mayan_credit_ids.reason",
        "commercial_partner_id.mayan_credit_ids.overdue_amount",
        "commercial_partner_id.mayan_credit_ids.checked_at",
        "commercial_partner_id.mayan_credit_ids.manually_released",
        "commercial_partner_id.mayan_credit_ids.released_by",
        "commercial_partner_id.mayan_credit_ids.released_at",
        "commercial_partner_id.mayan_credit_ids.release_until",
    )
    def _compute_mayan_credit(self):
        # Projection of the persisted state; displaying the contact never checks invoices.
        records = self.env["mayan.partner.credit"].sudo().search([
            ("partner_id", "in", self.commercial_partner_id.ids),
            ("company_id", "=", self.env.company.id),
        ])
        by_partner = {record.partner_id.id: record for record in records}
        for partner in self:
            record = by_partner.get(partner.commercial_partner_id.id)
            partner.mayan_credit_currency_id = self.env.company.currency_id
            partner.mayan_credit_blocked = bool(record and record.blocked)
            partner.mayan_credit_reason = record.reason if record else False
            partner.mayan_credit_overdue_amount = record.overdue_amount if record else 0
            partner.mayan_credit_checked_at = record.checked_at if record else False
            partner.mayan_credit_manually_released = bool(record and record.manually_released)
            partner.mayan_credit_released_by = record.released_by if record else False
            partner.mayan_credit_released_at = record.released_at if record else False
            partner.mayan_credit_release_until = record.release_until if record else False

    @api.model_create_multi
    def create(self, vals_list):
        if any(set(values).intersection(CREDIT_FIELDS) for values in vals_list):
            raise AccessError(_("El estado de crédito se administra con la revisión y el botón de desbloqueo."))
        return super().create(vals_list)

    def write(self, values):
        if set(values).intersection(CREDIT_FIELDS):
            raise AccessError(_("El estado de crédito se administra con la revisión y el botón de desbloqueo."))
        return super().write(values)

    def action_mayan_release_credit(self):
        if not self.env.user.has_group(CREDIT_GROUP):
            raise AccessError(_("Solo el grupo Mayan: gestión de crédito puede desbloquear socios."))
        self.check_access("read")
        partners = self.commercial_partner_id
        partners.check_access("read")
        company = self.env.company  # validates the user's allowed_company_ids
        Credit = self.env["mayan.partner.credit"].sudo()
        Credit._lock_credit_review()
        records = Credit.search([
            ("partner_id", "in", partners.ids), ("company_id", "=", company.id),
            ("blocked", "=", True),
        ])
        now = fields.Datetime.now()
        records.write({
            "blocked": False, "manually_released": True,
            "released_by": self.env.uid, "released_at": now,
            "release_until": next_review(now),
        })
        return {"type": "ir.actions.client", "tag": "reload"}

    def _mayan_is_credit_blocked(self, company):
        if not self:
            return False
        self.ensure_one()
        if company not in self.env.companies:
            raise AccessError(_("No tiene acceso a la compañía del punto de venta."))
        # Only expose a yes/no decision to the POS; financial details stay restricted.
        return self.sudo().with_company(company).mayan_credit_blocked

    @api.model
    def get_mayan_credit_status(self, partner_id, config_id):
        if not self.env.user.has_group("point_of_sale.group_pos_user"):
            raise AccessError(_("Esta consulta requiere acceso al punto de venta."))
        config = self.env["pos.config"].browse(config_id).exists()
        config.ensure_one()
        config.check_access("read")
        partner = self.browse(partner_id).exists()
        partner.ensure_one()
        partner.check_access("read")
        return partner._mayan_is_credit_blocked(config.company_id)
