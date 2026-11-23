from datetime import timedelta

from odoo import api, fields, models

from .credit_policy import review_slot


class MayanPartnerCredit(models.Model):
    _name = "mayan.partner.credit"
    _description = "Estado de crédito Mayan por socio y compañía"
    _rec_name = "partner_id"
    _check_company_auto = True

    partner_id = fields.Many2one("res.partner", required=True, ondelete="cascade",
                                 index=True, check_company=True)
    company_id = fields.Many2one("res.company", required=True, ondelete="cascade", index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    blocked = fields.Boolean(string="Crédito bloqueado", default=False)
    reason = fields.Text(string="Motivo")
    overdue_amount = fields.Monetary(string="Saldo pendiente fuera de plazo")
    checked_at = fields.Datetime(string="Última revisión")
    review_slot = fields.Datetime(index=True)
    manually_released = fields.Boolean(string="Desbloqueo manual vigente")
    released_by = fields.Many2one("res.users", string="Último desbloqueo por")
    released_at = fields.Datetime(string="Último desbloqueo")
    release_until = fields.Datetime(string="Próxima revisión prevista")

    _sql_constraints = [
        ("partner_company_unique", "unique(partner_id, company_id)",
         "Solo puede existir un estado de crédito por socio y compañía."),
    ]

    @api.model
    def _lock_credit_review(self):
        # Both daily jobs can be overdue after a restart. Serialize creation and
        # releases so a delayed batch cannot overwrite a newer manual decision.
        self.env.cr.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s), 0)",
            ["l10n_gt_mayan.credit_review"],
        )

    @api.model
    def _ensure_member_records(self, slot):
        """Include archived members and shared contacts, once per commercial partner."""
        Credit = self.sudo()
        Partner = self.env["res.partner"].sudo().with_context(active_test=False)
        companies = self.env["res.company"].sudo().search([])
        for company in companies:
            members = Partner.search([
                ("es_socio", "=", True),
                ("company_id", "in", [False, company.id]),
            ]).mapped("commercial_partner_id")
            records = Credit.search([("company_id", "=", company.id)])
            existing_ids = set(records.partner_id.ids)
            values = [
                {"partner_id": partner.id, "company_id": company.id}
                for partner in members if partner.id not in existing_ids
            ]
            if values:
                Credit.create(values)
            # Former members must not retain an old automatic block indefinitely.
            member_ids = set(members.ids)
            obsolete = records.filtered(lambda record: record.partner_id.id not in member_ids)
            if obsolete:
                obsolete.write({
                    "blocked": False, "reason": False, "overdue_amount": 0,
                    "checked_at": fields.Datetime.now(), "review_slot": slot,
                    "manually_released": False, "release_until": False,
                })
        return companies

    def _review_batch(self, slot):
        now = fields.Datetime.now()
        for company in self.company_id:
            records = self.filtered(lambda record: record.company_id == company)
            snapshots = self.env["account.move"].with_company(company)._mayan_credit_snapshots(
                records.partner_id, company,
                today=(slot - timedelta(hours=6)).date(),
            )
            for record in records:
                values = {
                    **snapshots[record.partner_id.id],
                    "checked_at": now, "review_slot": slot,
                    "manually_released": False, "release_until": False,
                }
                # A release granted after this slot started lasts until the NEXT
                # slot, including when this worker resumes delayed batches.
                if (record.manually_released and record.release_until
                        and record.release_until > slot):
                    values.update({
                        "blocked": False, "manually_released": True,
                        "release_until": record.release_until,
                    })
                record.write(values)

    @api.model
    def _cron_review_members(self):
        """Odoo 18 progress API commits between batches, retaining the daily schedule."""
        Credit = self.sudo()
        Credit._lock_credit_review()
        slot = review_slot(fields.Datetime.now())
        companies = Credit._ensure_member_records(slot)
        domain = [
            ("company_id", "in", companies.ids),
            "|", ("review_slot", "=", False), ("review_slot", "<", slot),
        ]
        batch = Credit.search(domain, order="company_id, id", limit=250)
        batch._review_batch(slot)
        self.env["ir.cron"]._notify_progress(
            done=len(batch), remaining=Credit.search_count(domain)
        )

    @api.model
    def _initialize_missing_credit(self):
        """Initialize on install/upgrade without undoing existing manual releases."""
        Credit = self.sudo()
        Credit._lock_credit_review()
        slot = review_slot(fields.Datetime.now())
        Credit._ensure_member_records(slot)
        while batch := Credit.search([("checked_at", "=", False)], order="id", limit=250):
            batch._review_batch(slot)
