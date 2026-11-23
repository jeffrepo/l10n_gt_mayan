"""Database integration checks, run with --test-tags /l10n_gt_mayan."""
from datetime import datetime
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged

from ..models.res_partner import CREDIT_FIELDS, CREDIT_GROUP


@tagged("post_install", "-at_install")
class TestMayanCreditSecurity(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.other_company = cls.env["res.company"].create({"name": "Mayan crédito: otra compañía"})
        cls.member = cls.env["res.partner"].create({"name": "Socio prueba crédito", "es_socio": True})
        cls.child = cls.env["res.partner"].create({"name": "Contacto del socio", "parent_id": cls.member.id})
        cls.Credit = cls.env["mayan.partner.credit"].sudo()
        cls.state = cls.Credit.create({
            "partner_id": cls.member.id, "company_id": cls.company.id,
            "blocked": True, "reason": "Factura pendiente de septiembre",
            "overdue_amount": 125, "checked_at": datetime(2026, 11, 1, 18),
            "review_slot": datetime(2026, 11, 1, 18),
        })
        cls.other_state = cls.Credit.create({
            "partner_id": cls.member.id, "company_id": cls.other_company.id, "blocked": False,
        })
        group_user = cls.env.ref("base.group_user")
        cls.cashier = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Cajero crédito prueba", "login": "mayan_credit_cashier_test",
            "company_id": cls.company.id, "company_ids": [Command.set([cls.company.id])],
            "groups_id": [Command.set([group_user.id, cls.env.ref("point_of_sale.group_pos_user").id])],
        })
        cls.manager = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Gestor crédito prueba", "login": "mayan_credit_manager_test",
            "company_id": cls.company.id, "company_ids": [Command.set([cls.company.id])],
            "groups_id": [Command.set([group_user.id, cls.env.ref(CREDIT_GROUP).id])],
        })

    def as_user(self, record, user):
        return record.with_user(user).with_context(allowed_company_ids=[self.company.id])

    def test_credit_fields_hidden_and_unreadable_for_cashier(self):
        member = self.as_user(self.member, self.cashier)
        metadata = member.fields_get()
        for name in CREDIT_FIELDS:
            self.assertNotIn(name, metadata)
            with self.assertRaises(AccessError):
                member.read([name])
        with self.assertRaises(AccessError):
            self.as_user(self.state, self.cashier).read(["blocked", "reason", "overdue_amount"])

    def test_only_credit_group_can_release(self):
        with self.assertRaises(AccessError):
            self.as_user(self.member, self.cashier).action_mayan_release_credit()
        with self.assertRaises(AccessError):
            self.as_user(self.state, self.manager).write({"blocked": False})
        with self.assertRaises(AccessError):
            self.as_user(self.member, self.manager).write({"mayan_credit_blocked": False})
        member = self.as_user(self.member, self.manager)
        self.assertTrue(member.mayan_credit_blocked)
        member.action_mayan_release_credit()
        # The compute dependencies must invalidate the already-read checkbox.
        self.assertFalse(member.mayan_credit_blocked)
        self.assertEqual(member.mayan_credit_overdue_amount, 125)
        self.assertEqual(member.mayan_credit_reason, "Factura pendiente de septiembre")
        self.assertEqual(self.state.released_by, self.manager)
        self.assertTrue(self.state.manually_released)

    def test_child_shares_state_and_release(self):
        member = self.as_user(self.member, self.manager)
        child = self.as_user(self.child, self.manager)
        self.assertTrue(member.mayan_credit_blocked)
        self.assertTrue(child.mayan_credit_blocked)
        child.action_mayan_release_credit()
        self.assertFalse(child.mayan_credit_blocked)
        self.assertFalse(member.mayan_credit_blocked)

    def test_company_context_and_rules(self):
        self.assertTrue(self.member.with_company(self.company).mayan_credit_blocked)
        self.assertFalse(self.member.with_company(self.other_company).mayan_credit_blocked)
        with self.assertRaises(AccessError):
            self.as_user(self.other_state, self.manager).read(["blocked"])
        with self.assertRaises(AccessError):
            self.as_user(self.member, self.cashier)._mayan_is_credit_blocked(self.other_company)

    def test_pos_read_never_queries_invoices_and_returns_only_bool(self):
        member = self.as_user(self.member, self.cashier)
        with patch.object(type(self.env["account.move"]), "_mayan_credit_snapshots",
                          side_effect=AssertionError("POS must not check invoices")):
            self.assertTrue(member._mayan_is_credit_blocked(self.company))
            self.as_user(self.member, self.manager).action_mayan_release_credit()
            self.assertIs(member._mayan_is_credit_blocked(self.company), False)

    def test_next_review_reblocks_but_current_delayed_batch_preserves_release(self):
        self.state.write({
            "blocked": False, "manually_released": True,
            "release_until": datetime(2026,11,2,5,59),
        })
        snapshot = {self.member.id: {"blocked": True, "reason": "Sigue pendiente", "overdue_amount": 125}}
        with patch.object(type(self.env["account.move"]), "_mayan_credit_snapshots", return_value=snapshot):
            self.state._review_batch(datetime(2026,11,1,18))
            self.assertFalse(self.state.blocked)
            self.state._review_batch(datetime(2026,11,2,5,59))
            self.assertTrue(self.state.blocked)
            self.assertFalse(self.state.manually_released)

    def test_paid_review_clears_block_reason_and_balance(self):
        snapshot = {self.member.id: {"blocked": False, "reason": False, "overdue_amount": 0}}
        with patch.object(type(self.env["account.move"]), "_mayan_credit_snapshots", return_value=snapshot):
            self.state._review_batch(datetime(2026,11,2,5,59))
        self.assertFalse(self.state.blocked)
        self.assertFalse(self.state.reason)
        self.assertEqual(self.state.overdue_amount, 0)

    def test_member_discovery_includes_archived_but_not_nonmembers(self):
        archived = self.env["res.partner"].create({
            "name": "Socio archivado", "es_socio": True, "active": False,
        })
        nonmember = self.env["res.partner"].create({"name": "Visitante", "es_socio": False})
        self.Credit._ensure_member_records(datetime(2026,11,1,18))
        self.assertTrue(self.Credit.search([("partner_id", "=", archived.id)]))
        self.assertFalse(self.Credit.search([("partner_id", "=", nonmember.id)]))

    def test_group_is_not_assigned_implicitly_to_cashiers(self):
        self.assertFalse(self.cashier.has_group(CREDIT_GROUP))
        self.assertTrue(self.manager.has_group(CREDIT_GROUP))
