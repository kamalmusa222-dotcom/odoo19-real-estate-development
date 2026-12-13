from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class RedCommon(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.contractor = cls.env['res.partner'].create({'name': 'Test Contractor', 'is_company': True})
        cls.consultant = cls.env['res.partner'].create({'name': 'Test Consultant', 'is_company': True})
        cls.other_contractor = cls.env['res.partner'].create({'name': 'Other Contractor', 'is_company': True})
        cls.manager = cls.env['res.users'].create({
            'name': 'RED Manager', 'login': 'red_manager_test', 'password': 'red_manager_test',
            'group_ids': [Command.set([cls.env.ref('real_estate_development.group_red_manager').id])],
        })
        cls.engineer = cls.env['res.users'].create({
            'name': 'RED Engineer', 'login': 'red_engineer_test',
            'group_ids': [Command.set([cls.env.ref('real_estate_development.group_red_user').id])],
        })
        cls.project = cls.env['red.project'].create({
            'name': 'Test Towers', 'budget': 10_000_000, 'manager_id': cls.manager.id,
            'phase_ids': [Command.create({'name': 'Structure', 'weight': 3, 'progress': 50}),
                          Command.create({'name': 'Finishing', 'weight': 1, 'progress': 10})],
        })
        cls.contract = cls.env['red.contract'].create({
            'title': 'Main works', 'project_id': cls.project.id, 'partner_id': cls.contractor.id,
            'contract_type': 'contractor', 'retention_percent': 10, 'advance_percent': 10,
            'advance_recovery_percent': 20, 'tax_percent': 15,
            'line_ids': [Command.create({'code': '1', 'name': 'Concrete', 'uom': 'm3', 'quantity': 100,
                                         'unit_price': 1000}),
                         Command.create({'code': '2', 'name': 'Blocks', 'uom': 'm2', 'quantity': 200,
                                         'unit_price': 100})],
        })
        cls.consultant_contract = cls.env['red.contract'].create({
            'title': 'Supervision', 'project_id': cls.project.id, 'partner_id': cls.consultant.id,
            'contract_type': 'consultant',
            'line_ids': [Command.create({'name': 'Fee', 'quantity': 1, 'unit_price': 50000})],
        })
        (cls.contract | cls.consultant_contract).action_activate()
        cls.concrete, cls.blocks = cls.contract.line_ids

    def _certificate(self, concrete=0, blocks=0):
        lines = []
        if concrete:
            lines.append(Command.create({'contract_line_id': self.concrete.id, 'current_qty': concrete}))
        if blocks:
            lines.append(Command.create({'contract_line_id': self.blocks.id, 'current_qty': blocks}))
        return self.env['red.payment.certificate'].create({'contract_id': self.contract.id, 'line_ids': lines})

    def _approve(self, cert):
        cert.action_submit()
        cert.action_consultant_approve()
        cert.with_user(self.manager).action_approve()


@tagged('post_install', '-at_install')
class TestRedWorkflow(RedCommon):

    def test_project_progress_and_parties(self):
        self.assertAlmostEqual(self.project.progress, (50 * 3 + 10) / 4)
        self.assertEqual(self.project.consultant_partner_ids, self.consultant)
        self.assertEqual(self.project.contractor_partner_ids, self.contractor)
        self.assertEqual(self.contract.original_amount, 120_000)
        self.assertEqual(self.contract.advance_amount, 12_000)
        self.assertTrue(self.project.code.startswith('PRJ-'))

    def test_certificate_amounts(self):
        cert = self._certificate(concrete=40, blocks=50)
        self.assertEqual(cert.number, 1)
        self.assertEqual(cert.gross_amount, 45_000)
        self.assertEqual(cert.retention_amount, 4_500)
        self.assertEqual(cert.advance_recovery_amount, 9_000)
        self.assertEqual(cert.net_before_tax, 31_500)
        self.assertAlmostEqual(cert.tax_amount, 4_725)
        self.assertAlmostEqual(cert.net_amount, 36_225)

    def test_certificate_full_cycle_and_cumulative(self):
        first = self._certificate(concrete=40)
        self._approve(first)
        self.assertEqual(first.state, 'approved')
        self.assertEqual(self.concrete.certified_qty, 40)
        second = self._certificate(concrete=30)
        line = second.line_ids
        self.assertEqual(line.previous_qty, 40)
        self.assertEqual(line.cumulative_qty, 70)
        self.assertEqual(second.number, 2)
        self.assertEqual(second.previous_gross, 40_000)
        # Advance recovery is capped at the remaining advance (12,000 - 8,000)
        self.assertEqual(second.advance_recovery_amount, 4_000)
        self._approve(second)
        third = self._certificate(concrete=10)
        self.assertEqual(third.advance_recovery_amount, 0)
        first.with_user(self.manager).action_mark_paid()
        self.assertEqual(first.state, 'paid')
        self.assertEqual(self.contract.certified_amount, 70_000)
        self.assertEqual(self.contract.retention_held, 7_000)

    def test_certificate_quantity_cannot_exceed_contract(self):
        cert = self._certificate(concrete=120)
        with self.assertRaises(ValidationError):
            cert.action_submit()

    def test_certificate_one_review_at_a_time_and_return(self):
        first = self._certificate(concrete=10)
        first.action_submit()
        second = self._certificate(concrete=10)
        with self.assertRaises(UserError):
            second.action_submit()
        with self.assertRaises(UserError):
            first.action_return()  # a comment is required
        first.consultant_comment = 'Quantities not measured'
        first.action_return()
        self.assertEqual(first.state, 'returned')
        first.action_submit()
        self.assertEqual(first.state, 'submitted')

    def test_only_management_approves(self):
        cert = self._certificate(concrete=10)
        cert.action_submit()
        cert.action_consultant_approve()
        self.assertTrue(cert.activity_ids, 'The project manager gets an approval activity')
        with self.assertRaises(AccessError):
            cert.with_user(self.engineer).action_approve()
        cert.with_user(self.manager).action_approve()
        self.assertFalse(cert.activity_ids)

    def test_variation_order_revises_contract(self):
        self.contract.date_end = '2027-01-31'
        vo = self.env['red.variation.order'].create({
            'contract_id': self.contract.id, 'title': 'Extra slab', 'description': 'Roof slab',
            'amount': 15_000, 'extension_days': 10,
        })
        vo.action_submit()
        vo.action_consultant_review()
        vo.with_user(self.manager).action_approve()
        self.assertEqual(vo.state, 'approved')
        self.assertEqual(self.contract.variation_amount, 15_000)
        self.assertEqual(self.contract.revised_amount, 135_000)
        self.assertEqual(str(self.contract.date_end), '2027-02-10')
        # The VO line can now be certified
        cert = self.env['red.payment.certificate'].create({'contract_id': self.contract.id})
        cert.action_load_lines()
        self.assertIn(vo.contract_line_id, cert.line_ids.contract_line_id)

    def test_site_documents(self):
        ir = self.env['red.inspection.request'].create({
            'project_id': self.project.id, 'partner_id': self.contractor.id,
            'location': 'Level 2', 'description': 'Rebar of slab'})
        self.assertTrue(ir.name.startswith('IR-'))
        self.assertIn(self.consultant, ir.message_partner_ids)
        ir.action_submit()
        with self.assertRaises(UserError):
            ir.action_reject()
        ir.consultant_comment = 'Missing spacers'
        ir.action_reject()
        ir.action_resubmit()
        self.assertEqual((ir.state, ir.revision), ('submitted', 1))
        ir.action_approve()
        self.assertEqual(ir.state, 'approved')

        sub = self.env['red.submittal'].create({
            'project_id': self.project.id, 'partner_id': self.contractor.id, 'title': 'Shop drawing'})
        sub.action_submit()
        self.assertTrue(sub.due_date)
        sub.consultant_comment = 'Revise dimensions'
        sub.action_code_c()
        sub.action_resubmit()
        self.assertEqual(sub.revision, 1)
        sub.action_code_a()
        self.assertEqual(sub.state, 'approved')

        ncr = self.env['red.ncr'].create({
            'project_id': self.project.id, 'partner_id': self.contractor.id, 'title': 'Honeycombing',
            'description': 'Column C4'})
        with self.assertRaises(UserError):
            ncr.action_respond()
        ncr.corrective_action = 'Repair with grout'
        ncr.action_respond()
        ncr.action_close()
        self.assertEqual(ncr.state, 'closed')
        self.assertEqual(self.project.open_ncr_count, 0)

    def test_dashboard_data(self):
        cert = self._certificate(concrete=10)
        cert.action_submit()
        cert.action_consultant_approve()
        data = self.env['red.dashboard'].with_user(self.manager).get_dashboard_data()
        self.assertGreaterEqual(data['kpis']['approvals'], 1)
        self.assertTrue(any(a['id'] == cert.id for a in data['approvals']))
        self.assertEqual(len(data['monthly']), 6)

    def test_vendor_bill(self):
        if not self.env['account.journal'].search([('type', '=', 'purchase'),
                                                   ('company_id', '=', self.env.company.id)], limit=1):
            self.skipTest('No purchase journal (no chart of accounts installed)')
        cert = self._certificate(concrete=10)
        self._approve(cert)
        cert.with_user(self.manager).action_create_bill()
        self.assertTrue(cert.move_id)
        self.assertEqual(cert.move_id.move_type, 'in_invoice')
        self.assertAlmostEqual(cert.move_id.amount_untaxed, cert.net_before_tax)
