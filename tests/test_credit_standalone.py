"""Regression tests using the production methods and a small in-memory ORM adapter.

Run tests/test_credit_odoo.py in Odoo for real ACL, company and ORM validation.
"""
import ast
import csv
import importlib.util
import sys
import unittest
from copy import copy
from datetime import date, datetime, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


class AccessError(Exception):
    pass


class UserError(Exception):
    pass


class Field:
    def __init__(self, *args, **kwargs):
        self.options = kwargs


class BaseModel:
    def with_context(self, **context):
        result = copy(self)
        result.context = {**getattr(self, 'context', {}), **context}
        return result

    def with_company(self, company):
        return self

    def sudo(self):
        return self

    def _process_saved_order(self, draft):
        self.processed = True
        return 99

    def action_pos_order_paid(self):
        self.paid = True
        return True

    def _load_pos_data_fields(self, config_id):
        return ['name', 'user_id']


class DateField(Field):
    today = date(2026, 11, 1)
    last_timezone = None

    @classmethod
    def context_today(cls, record):
        cls.last_timezone = record.context['tz']
        return cls.today


class DatetimeField(Field):
    current = datetime(2026, 11, 1, 18, 0)

    @classmethod
    def now(cls):
        return cls.current


def translate(text, *args, **kwargs):
    return text % (kwargs or args) if args or kwargs else text


def load_models():
    odoo = ModuleType('odoo')
    odoo.models = SimpleNamespace(Model=BaseModel)
    identity = lambda method: method
    odoo.api = SimpleNamespace(model=identity, model_create_multi=identity,
                               depends=lambda *args: identity, depends_context=lambda *args: identity)
    odoo.fields = SimpleNamespace(Date=DateField, Datetime=DatetimeField,
                                 Boolean=Field, Text=Field, Monetary=Field,
                                 Many2one=Field, One2many=Field)
    odoo._ = translate
    exceptions = ModuleType('odoo.exceptions')
    exceptions.AccessError = AccessError
    exceptions.UserError = UserError
    misc = ModuleType('odoo.tools.misc')
    misc.format_date = lambda env, value: value.isoformat()
    misc.formatLang = lambda env, value, currency_obj: f'{currency_obj.name} {value:.2f}'
    package = ModuleType('mayan_test_models')
    package.__path__ = [str(ROOT / 'models')]
    modules = {'odoo': odoo, 'odoo.exceptions': exceptions, 'odoo.tools.misc': misc,
               'mayan_test_models': package}
    result = {}
    with patch.dict(sys.modules, modules):
        for name in ['credit_policy', 'account_move', 'pos_order', 'hr_employee', 'partner_credit', 'res_partner']:
            fullname = f'mayan_test_models.{name}'
            spec = importlib.util.spec_from_file_location(fullname, ROOT / 'models' / f'{name}.py')
            module = importlib.util.module_from_spec(spec)
            sys.modules[fullname] = module
            spec.loader.exec_module(module)
            result[name] = module
    return result


modules = load_models()
policy = modules['credit_policy']
Partner = modules['res_partner'].ResPartner
Credit = modules['partner_credit'].MayanPartnerCredit


class Record(SimpleNamespace):
    def __eq__(self, other):
        return self is other

    def __hash__(self):
        return id(self)

    def write(self, values):
        self.__dict__.update(values)


class RecordSet(list):
    @property
    def ids(self):
        return [record.id for record in self]

    @property
    def partner_id(self):
        return RecordSet(dict.fromkeys(record.partner_id for record in self))

    @property
    def company_id(self):
        return RecordSet(dict.fromkeys(record.company_id for record in self))

    def filtered(self, predicate):
        records = RecordSet(record for record in self if predicate(record))
        records.env = self.env
        return records

    def write(self, values):
        for record in self:
            record.write(values)

    def _review_batch(self, slot):
        return Credit._review_batch(self, slot)


class Currency:
    def __init__(self, name):
        self.name = name

    def is_zero(self, amount):
        return round(amount, 2) == 0


class Invoices(modules['account_move'].AccountMove):
    def search(self, domain, order):
        self.searches += 1
        operators = {'=': lambda a, b: a == b, 'in': lambda a, b: a in b,
                     '<': lambda a, b: bool(a) and a < b, '>': lambda a, b: a > b}
        return sorted((invoice for invoice in self.records if all(
            operators[op](getattr(getattr(invoice, field), 'id', getattr(invoice, field)), value)
            for field, op, value in domain
        )), key=lambda invoice: invoice.invoice_date)


class Orders(modules['pos_order'].PosOrder):
    def __iter__(self):
        yield self


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        DateField.today = date(2026, 11, 1)
        DatetimeField.current = datetime(2026, 11, 1, 18, 0)
        self.company = Record(id=2)
        self.partner = Record(id=7)
        self.currency = Currency('GTQ')
        self.moves = Invoices()
        self.moves.env = {}
        self.moves.records = []
        self.moves.searches = 0

    def invoice(self, day, **changes):
        values = dict(name=f'INV/{len(self.moves.records)+1}', invoice_date=day,
                      company_id=self.company, commercial_partner_id=self.partner,
                      move_type='out_invoice', state='posted', amount_residual=100,
                      amount_residual_signed=100, currency_id=self.currency)
        values.update(changes)
        invoice = Record(**values)
        self.moves.records.append(invoice)
        return invoice

    def snapshot(self):
        return self.moves._mayan_credit_snapshots(RecordSet([self.partner]), self.company)[7]

    def test_september_invoices_allowed_through_october_31(self):
        for day in [1, 5, 10, 30]:
            self.invoice(date(2026, 9, day))
        for today in [date(2026, 9, 30), date(2026, 10, 1), date(2026, 10, 31)]:
            DateField.today = today
            self.assertFalse(self.snapshot()['blocked'])

    def test_all_september_invoices_block_on_november_review(self):
        for day in [1, 5, 10, 30]:
            self.invoice(date(2026, 9, day))
        snapshot = self.snapshot()
        self.assertTrue(snapshot['blocked'])
        self.assertEqual(snapshot['overdue_amount'], 400)
        self.assertEqual(snapshot['reason'].count('| Fecha:'), 4)

    def test_october_allowed_until_november_30(self):
        self.invoice(date(2026, 10, 1))
        DateField.today = date(2026, 11, 30)
        self.assertFalse(self.snapshot()['blocked'])
        DateField.today = date(2026, 12, 1)
        self.assertTrue(self.snapshot()['blocked'])

    def test_year_transition_and_short_months(self):
        for emitted, allowed, blocked in [
            (date(2026,12,31), date(2027,1,31), date(2027,2,1)),
            (date(2026,1,31), date(2026,2,28), date(2026,3,1)),
            (date(2028,1,31), date(2028,2,29), date(2028,3,1)),
        ]:
            self.moves.records = []
            self.invoice(emitted)
            DateField.today = allowed
            self.assertFalse(self.snapshot()['blocked'])
            DateField.today = blocked
            self.assertTrue(self.snapshot()['blocked'])

    def test_partial_payment_stays_blocked_until_settled_review(self):
        invoice = self.invoice(date(2026,9,1), amount_residual=0.01, amount_residual_signed=0.01)
        self.assertTrue(self.snapshot()['blocked'])
        invoice.amount_residual = invoice.amount_residual_signed = 0
        self.assertFalse(self.snapshot()['blocked'])

    def test_excludes_other_company_customer_draft_cancel_refund_and_zero(self):
        for changes in [dict(company_id=Record(id=9)), dict(commercial_partner_id=Record(id=10)),
                        dict(state='draft'), dict(state='cancel'), dict(move_type='out_refund'),
                        dict(move_type='in_invoice'), dict(amount_residual=0),
                        dict(amount_residual=0.001), dict(invoice_date=False)]:
            self.invoice(date(2026,9,1), **changes)
        self.assertFalse(self.snapshot()['blocked'])

    def test_company_currency_residual_is_used_for_foreign_invoices(self):
        self.invoice(date(2026,9,1), amount_residual=10, amount_residual_signed=77,
                     currency_id=Currency('USD'))
        result = self.snapshot()
        self.assertEqual(result['overdue_amount'], 77)
        self.assertIn('USD 10.00', result['reason'])

    def test_batch_one_query_and_distinct_customer_balances(self):
        other = Record(id=8)
        self.invoice(date(2026,9,1))
        self.invoice(date(2026,9,1), commercial_partner_id=other,
                     amount_residual=25, amount_residual_signed=25)
        result = self.moves._mayan_credit_snapshots(RecordSet([self.partner, other]), self.company)
        self.assertEqual((result[7]['overdue_amount'], result[8]['overdue_amount']), (100,25))
        self.assertEqual(self.moves.searches, 1)

    def test_empty_batch_and_clock(self):
        self.assertEqual(self.moves._mayan_credit_snapshots([], self.company), {})
        self.assertEqual(self.moves.searches, 0)
        self.snapshot()
        self.assertEqual(DateField.last_timezone, 'America/Guatemala')

    def test_review_reblocks_manual_release_and_preserves_author(self):
        self.invoice(date(2026,9,1))
        state = Record(id=1, partner_id=self.partner, company_id=self.company,
                       blocked=False, manually_released=True, released_by=42,
                       release_until=datetime(2026,11,1,18))
        batch = RecordSet([state])
        batch.env = {'account.move': self.moves}
        batch._review_batch(DatetimeField.current)
        self.assertTrue(state.blocked)
        self.assertFalse(state.manually_released)
        self.assertFalse(state.release_until)
        self.assertEqual(state.released_by, 42)
        self.assertEqual(state.overdue_amount, 100)
        self.assertEqual(state.review_slot, DatetimeField.current)

    def test_delayed_batch_preserves_release_granted_during_current_slot(self):
        self.invoice(date(2026,9,1))
        state = Record(id=1, partner_id=self.partner, company_id=self.company,
                       blocked=False, manually_released=True, released_by=42,
                       release_until=datetime(2026,11,2,5,59))
        batch = RecordSet([state])
        batch.env = {'account.move': self.moves}
        batch._review_batch(datetime(2026,11,1,18))
        self.assertFalse(state.blocked)
        self.assertTrue(state.manually_released)
        batch._review_batch(datetime(2026,11,2,5,59))
        self.assertTrue(state.blocked)
        self.assertFalse(state.manually_released)

    def test_night_batch_crossing_midnight_keeps_the_review_date(self):
        self.invoice(date(2026,9,1))
        # Actual processing is November 1, but this is the October 31 23:59 slot.
        state = Record(id=1, partner_id=self.partner, company_id=self.company,
                       blocked=False, manually_released=False, release_until=False)
        batch = RecordSet([state])
        batch.env = {'account.move': self.moves}
        batch._review_batch(datetime(2026,11,1,5,59))
        self.assertFalse(state.blocked)
        batch._review_batch(datetime(2026,11,1,18))
        self.assertTrue(state.blocked)

    def test_review_clears_paid_customer(self):
        state = Record(id=1, partner_id=self.partner, company_id=self.company, blocked=True,
                       manually_released=False, release_until=False)
        batch = RecordSet([state])
        batch.env = {'account.move': self.moves}
        batch._review_batch(DatetimeField.current)
        self.assertFalse(state.blocked)
        self.assertFalse(state.reason)
        self.assertEqual(state.overdue_amount, 0)

    def make_order(self, blocked=True, quantities=(1,), state='draft'):
        order = Orders()
        order.lines = [Record(qty=q) for q in quantities]
        order.partner_id = SimpleNamespace(_mayan_is_credit_blocked=lambda company: blocked)
        order.company_id = self.company
        order.state = state
        return order

    def test_false_field_allows_sale_despite_unpaid_invoices(self):
        self.invoice(date(2026,9,1))
        self.assertEqual(self.make_order(blocked=False)._process_saved_order(False), 99)
        self.assertEqual(self.moves.searches, 0)

    def test_true_field_blocks_before_native_server_processing(self):
        order = self.make_order()
        with self.assertRaises(UserError):
            order._process_saved_order(False)
        self.assertFalse(getattr(order,'processed',False))
        with self.assertRaises(UserError):
            order.action_pos_order_paid()
        self.assertFalse(getattr(order,'paid',False))

    def test_drafts_refunds_cancellations_and_finalized_orders_are_preserved(self):
        self.assertEqual(self.make_order()._process_saved_order(True), 99)
        for order in [self.make_order(quantities=(-1,)), self.make_order(quantities=()),
                      self.make_order(state='cancel'), self.make_order(state='paid')]:
            self.assertEqual(order._process_saved_order(False), 99)
        with self.assertRaises(UserError):
            self.make_order(quantities=(-10,1))._process_saved_order(False)


class PermissionTests(unittest.TestCase):
    def test_every_contact_credit_field_is_restricted_to_special_group(self):
        for name in modules['res_partner'].CREDIT_FIELDS:
            self.assertEqual(getattr(Partner,name).options['groups'], modules['res_partner'].CREDIT_GROUP)

    def test_direct_writes_and_imports_cannot_override_state(self):
        partner = Partner()
        for name in modules['res_partner'].CREDIT_FIELDS:
            with self.assertRaises(AccessError):
                partner.write({name: False})
            with self.assertRaises(AccessError):
                partner.create([{'name':'Example',name:False}])

    def test_unblock_rejects_nonmember_before_any_write(self):
        partner = Partner()
        partner.env = SimpleNamespace(user=SimpleNamespace(has_group=lambda group:False))
        with self.assertRaises(AccessError):
            partner.action_mayan_release_credit()

    def test_authorized_unblock_keeps_reason_and_amount_and_records_actor(self):
        partner = Partner()
        partner.check_access = MagicMock()
        partner.commercial_partner_id = MagicMock(ids=[7])
        model = MagicMock()
        records = model.sudo.return_value.search.return_value
        class Env:
            user = SimpleNamespace(has_group=lambda group:True)
            company = SimpleNamespace(id=2)
            uid = 42
            def __getitem__(self, model_name):
                return model
        partner.env = Env()
        DatetimeField.current = datetime(2026,11,1,20)
        partner.action_mayan_release_credit()
        values = records.write.call_args.args[0]
        self.assertEqual(values['blocked'],False)
        self.assertTrue(values['manually_released'])
        self.assertEqual(values['released_by'],42)
        self.assertEqual(values['release_until'],datetime(2026,11,2,5,59))
        self.assertNotIn('overdue_amount',values)
        self.assertNotIn('reason',values)
        partner.check_access.assert_called_once_with('read')
        partner.commercial_partner_id.check_access.assert_called_once_with('read')

    def test_credit_read_uses_field_and_checks_company(self):
        partner = Partner()
        company = Record(id=2)
        partner.env = SimpleNamespace(companies=[company])
        partner.ensure_one = lambda:None
        partner.mayan_credit_blocked = False
        self.assertFalse(partner._mayan_is_credit_blocked(company))
        partner.mayan_credit_blocked = True
        self.assertTrue(partner._mayan_is_credit_blocked(company))
        with self.assertRaises(AccessError):
            partner._mayan_is_credit_blocked(Record(id=9))

    def test_rpc_requires_pos_access(self):
        partner = Partner()
        partner.env = SimpleNamespace(user=SimpleNamespace(has_group=lambda group:False))
        with self.assertRaises(AccessError):
            partner.get_mayan_credit_status(7,3)

    def test_legacy_endpoint_reads_stored_state_without_invoices_or_private_details(self):
        moves = modules['account_move'].AccountMove()
        service = MagicMock()
        moves.env = {'res.partner':service}
        for blocked in [False,True]:
            service.get_mayan_credit_status.return_value = blocked
            message = moves.get_last_invoice(7,3)
            self.assertEqual(bool(message),blocked)
            self.assertNotIn('INV/',str(message))
            self.assertNotIn('GTQ',str(message))
        self.assertEqual(service.get_mayan_credit_status.call_count,2)

    def test_employee_permission_still_loaded(self):
        self.assertIn('allow_delete_line',modules['hr_employee'].HrEmployee()._load_pos_data_fields(3))


class ModuleDataTests(unittest.TestCase):
    def test_manifest_loads_credit_acl_into_access_model_after_its_group(self):
        manifest = ast.literal_eval((ROOT / '__manifest__.py').read_text())
        acl_files = [name for name in manifest['data'] if name.endswith('.csv')]
        self.assertTrue(acl_files, 'El manifiesto debe cargar los permisos de crédito.')
        credit_rules = []
        for name in acl_files:
            # Odoo 18 tools.convert.convert_csv_import selects the target
            # model from the basename, not from the CSV's model_id column.
            target_model = Path(name).stem.split('-')[0]
            self.assertEqual(target_model, 'ir.model.access', name)
            self.assertLess(manifest['data'].index('security/credit_security.xml'),
                            manifest['data'].index(name))
            with (ROOT / name).open(newline='') as source:
                credit_rules.extend(csv.DictReader(source))
        self.assertEqual(credit_rules, [{
            'id': 'access_mayan_partner_credit_manager',
            'name': 'Crédito Mayan: lectura autorizada',
            'model_id:id': 'model_mayan_partner_credit',
            'group_id:id': 'l10n_gt_mayan.group_mayan_credit_manager',
            'perm_read': '1', 'perm_write': '0', 'perm_create': '0', 'perm_unlink': '0',
        }])


class ScheduleTests(unittest.TestCase):
    def test_next_review_local_noon_and_2359(self):
        for now, expected in [
            (datetime(2026,11,1,17,59),datetime(2026,11,1,18)),
            (datetime(2026,11,1,18),datetime(2026,11,2,5,59)),
            (datetime(2026,11,2,5,58),datetime(2026,11,2,5,59)),
            (datetime(2026,11,2,5,59),datetime(2026,11,2,18)),
            (datetime(2026,12,31,23),datetime(2027,1,1,5,59)),
        ]:
            self.assertEqual(policy.next_review(now),expected)

    def test_slot_is_stable_across_batches_and_changes_at_schedule(self):
        for now, expected in [
            (datetime(2026,11,1,18),datetime(2026,11,1,18)),
            (datetime(2026,11,1,20),datetime(2026,11,1,18)),
            (datetime(2026,11,2,0),datetime(2026,11,1,18)),
            (datetime(2026,11,2,5,59),datetime(2026,11,2,5,59)),
        ]:
            self.assertEqual(policy.review_slot(now),expected)

    def test_xml_schedules_are_active_daily_at_requested_utc_hours(self):
        xml = ET.parse(ROOT/'data/credit_cron.xml')
        for record, target in zip(xml.findall('.//record'),[(18,0),(5,59)]):
            fields = {field.attrib['name']:field for field in record.findall('field')}
            self.assertEqual(fields['interval_type'].text,'days')
            self.assertEqual(fields['interval_number'].text,'1')
            self.assertEqual(fields['active'].attrib['eval'],'True')
            for now in [datetime(2026,11,1,5,58),datetime(2026,11,1,5,59),
                        datetime(2026,11,1,18),datetime(2026,12,31,23,59)]:
                class Clock:
                    @staticmethod
                    def utcnow(): return now
                value = eval(fields['nextcall'].attrib['eval'],{'DateTime':Clock,'timedelta':timedelta})
                parsed = datetime.fromisoformat(value)
                self.assertEqual((parsed.hour,parsed.minute),target)
                self.assertGreater(parsed,now)
                self.assertLessEqual(parsed-now,timedelta(days=1))

    def test_initialization_only_reviews_missing_states(self):
        service = MagicMock()
        service.sudo.return_value = service
        batch = MagicMock()
        service.search.side_effect = [batch, []]
        Credit._initialize_missing_credit(service)
        self.assertEqual(service.search.call_args_list[0].args[0],[('checked_at','=',False)])
        batch._review_batch.assert_called_once()

    def test_cron_batches_and_reports_remaining_without_rechecking_same_slot(self):
        service = MagicMock()
        service.sudo.return_value = service
        service._ensure_member_records.return_value = SimpleNamespace(ids=[2])
        service.search.return_value = MagicMock()
        service.search.return_value.__len__.return_value = 250
        service.search_count.return_value = 12
        progress = MagicMock()
        service.env = {'ir.cron':progress}
        DatetimeField.current = datetime(2026,11,1,18)
        Credit._cron_review_members(service)
        self.assertEqual(service.search.call_args.kwargs['limit'],250)
        self.assertIn(('review_slot','<',datetime(2026,11,1,18)), service.search.call_args.args[0])
        progress._notify_progress.assert_called_once_with(done=250,remaining=12)


if __name__ == '__main__':
    unittest.main()
