from odoo import Command
from odoo.tests import HttpCase, tagged

from .test_red_workflow import RedCommon


@tagged('post_install', '-at_install')
class TestRedPortal(HttpCase, RedCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        portal = cls.env.ref('base.group_portal')

        def portal_user(login, company):
            person = cls.env['res.partner'].create({'name': login, 'parent_id': company.id,
                                                    'email': f'{login}@example.com'})
            return cls.env['res.users'].create({'login': login, 'password': login * 2, 'partner_id': person.id,
                                                'group_ids': [Command.set([portal.id])]})

        cls.contractor_user = portal_user('redcontractor', cls.contractor)
        cls.consultant_user = portal_user('redconsultant', cls.consultant)
        cls.outsider_user = portal_user('redoutsider', cls.other_contractor)

    def test_contractor_flow(self):
        self.authenticate('redcontractor', 'redcontractor' * 2)
        home = self.url_open('/my/red')
        self.assertEqual(home.status_code, 200)
        self.assertIn('Test Towers', home.text)
        page = self.url_open(f'/my/red/project/{self.project.id}')
        self.assertEqual(page.status_code, 200)
        form = self.url_open(f'/my/red/certificate/new?project_id={self.project.id}')
        self.assertEqual(form.status_code, 200)
        csrf = form.text.split('name="csrf_token" value="')[1].split('"')[0]

        # Submit a payment certificate with quantities
        resp = self.url_open('/my/red/certificate/new', data={
            'csrf_token': csrf, 'project_id': self.project.id, 'contract_id': self.contract.id,
            f'qty_{self.concrete.id}': '20', 'submit_now': '1'})
        self.assertEqual(resp.status_code, 200)
        cert = self.env['red.payment.certificate'].search([('contract_id', '=', self.contract.id)])
        self.assertEqual(cert.state, 'submitted')
        self.assertEqual(cert.gross_amount, 20_000)
        self.assertEqual(cert.submitted_by_id, self.contractor_user)
        detail = self.url_open(f'/my/red/certificate/{cert.id}')
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(self.url_open(f'/my/red/certificate/{cert.id}/pdf').status_code, 200)

        # Daily report with a photo
        resp = self.url_open('/my/red/daily/new', data={
            'csrf_token': csrf, 'project_id': self.project.id, 'manpower': '35', 'work_done': 'Slab L3 pouring'},
            files={'attachments': ('site.png', b'\x89PNG\r\n\x1a\nfake', 'image/png')})
        self.assertEqual(resp.status_code, 200)
        report = self.env['red.daily.report'].search([('project_id', '=', self.project.id)])
        self.assertEqual((report.state, report.manpower, report.partner_id), ('submitted', 35, self.contractor))
        self.assertEqual(report.attachment_count, 1)
        attachment = self.env['ir.attachment'].search([('res_model', '=', 'red.daily.report'),
                                                       ('res_id', '=', report.id)])
        self.assertEqual(self.url_open(f'/my/red/file/{attachment.id}').status_code, 200)

        # A contractor cannot certify its own certificate
        resp = self.url_open(f'/my/red/certificate/{cert.id}/do', data={'csrf_token': csrf, 'action': 'certify'})
        self.assertEqual(cert.state, 'submitted')

        # Comment
        self.url_open(f'/my/red/certificate/{cert.id}/comment', data={'csrf_token': csrf, 'message': 'Hello'})
        self.assertIn('Hello', ''.join(cert.message_ids.mapped('body')))

    def test_consultant_reviews(self):
        cert = self._certificate(concrete=10)
        cert.action_submit()
        ir = self.env['red.inspection.request'].create({
            'project_id': self.project.id, 'partner_id': self.contractor.id, 'location': 'L1',
            'description': 'Formwork'})
        ir.action_submit()
        self.authenticate('redconsultant', 'redconsultant' * 2)
        home = self.url_open('/my/red')
        self.assertIn(cert.name, home.text, 'The certificate is in the consultant inbox')
        page = self.url_open(f'/my/red/certificate/{cert.id}')
        csrf = page.text.split('name="csrf_token" value="')[1].split('"')[0]
        self.url_open(f'/my/red/certificate/{cert.id}/do', data={
            'csrf_token': csrf, 'action': 'certify', 'comment': 'Measured on site'})
        self.assertEqual(cert.state, 'reviewed')
        self.assertEqual(cert.consultant_comment, 'Measured on site')
        # Rejecting an IR needs a comment
        self.url_open(f'/my/red/ir/{ir.id}/do', data={'csrf_token': csrf, 'action': 'reject'})
        self.assertEqual(ir.state, 'submitted')
        self.url_open(f'/my/red/ir/{ir.id}/do', data={'csrf_token': csrf, 'action': 'reject',
                                                     'comment': 'Cover missing'})
        self.assertEqual(ir.state, 'rejected')
        # Issue an NCR
        self.url_open('/my/red/ncr/new', data={
            'csrf_token': csrf, 'project_id': self.project.id, 'partner_id': self.contractor.id,
            'title': 'Cracks', 'description': 'Wall W2', 'severity': 'major'})
        ncr = self.env['red.ncr'].search([('project_id', '=', self.project.id)])
        self.assertEqual((ncr.state, ncr.severity, ncr.partner_id), ('open', 'major', self.contractor))

    def test_outsider_sees_nothing(self):
        cert = self._certificate(concrete=10)
        self.authenticate('redoutsider', 'redoutsider' * 2)
        self.assertNotIn('Test Towers', self.url_open('/my/red').text)
        self.assertEqual(self.url_open(f'/my/red/project/{self.project.id}').status_code, 404)
        self.assertEqual(self.url_open(f'/my/red/certificate/{cert.id}').status_code, 404)
        self.assertEqual(self.url_open(f'/my/red/certificate/{cert.id}/pdf').status_code, 404)
        self.assertEqual(self.url_open(f'/my/red/certificate/new?project_id={self.project.id}').status_code, 404)

    def test_contractor_isolation_on_shared_project(self):
        """Two contractors on one project only see their own documents."""
        other_contract = self.env['red.contract'].create({
            'title': 'Facade', 'project_id': self.project.id, 'partner_id': self.other_contractor.id,
            'line_ids': [Command.create({'name': 'Cladding', 'quantity': 10, 'unit_price': 10})]})
        other_contract.action_activate()
        other_report = self.env['red.daily.report'].create({
            'project_id': self.project.id, 'partner_id': self.other_contractor.id, 'work_done': 'Facade'})
        self.authenticate('redcontractor', 'redcontractor' * 2)
        self.assertEqual(self.url_open(f'/my/red/daily/{other_report.id}').status_code, 404)
        page = self.url_open(f'/my/red/project/{self.project.id}')
        self.assertNotIn(other_report.name, page.text)

    def test_unified_entry_page(self):
        # Anonymous visitors see the three portals and are sent to the login page
        page = self.url_open('/red')
        self.assertEqual(page.status_code, 200)
        self.assertIn('/red/go/contractor', page.text)
        resp = self.url_open('/red/go/contractor', allow_redirects=False)
        self.assertIn('/web/login', resp.headers['Location'])
        # A contractor reaches its portal; the consultant portal is refused
        self.authenticate('redcontractor', 'redcontractor' * 2)
        resp = self.url_open('/red/go/contractor', allow_redirects=False)
        self.assertTrue(resp.headers['Location'].endswith('/my/red'))
        resp = self.url_open('/red/go/consultant', allow_redirects=False)
        self.assertIn('denied=consultant', resp.headers['Location'])
        resp = self.url_open('/red/go/management', allow_redirects=False)
        self.assertIn('denied=management', resp.headers['Location'])
        # Management is sent to the backend dashboard
        self.authenticate(self.manager.login, self.manager.login)
        resp = self.url_open('/red/go/management', allow_redirects=False)
        self.assertIn('action-real_estate_development.action_red_dashboard', resp.headers['Location'])

    def test_self_registration(self):
        page = self.url_open('/red/register?type=consultant')
        self.assertEqual(page.status_code, 200)
        csrf = page.text.split('name="csrf_token" value="')[1].split('"')[0]
        data = {
            'csrf_token': csrf, 'party_type': 'consultant', 'company_name': 'New Design House',
            'cr_number': '1010999999', 'contact_name': 'Sara', 'phone': '0500000000',
            'email': 'sara@newdesign.example.com', 'password': 'Str0ngPass!', 'password_confirm': 'Str0ngPass!',
            'accept': '1',
        }
        # Mismatched passwords are refused and nothing is created
        bad = self.url_open('/red/register', data=dict(data, password_confirm='other123'))
        self.assertEqual(bad.status_code, 200)
        self.assertFalse(self.env['red.registration'].search([('cr_number', '=', '1010999999')]))
        resp = self.url_open('/red/register', data=data,
                             files={'documents': ('cr.pdf', b'%PDF-1.4 test', 'application/pdf')})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.url.endswith('/my/red'), 'The new user is logged in and sent to the portal')
        reg = self.env['red.registration'].search([('cr_number', '=', '1010999999')])
        self.assertEqual((reg.state, reg.party_type), ('pending', 'consultant'))
        self.assertTrue(reg.user_id.share)
        self.assertEqual(reg.attachment_count, 1)
        self.assertTrue(reg.activity_ids, 'Management gets a review activity')
        self.assertIn(reg.name, resp.text)
        # Pending companies cannot be picked on contracts
        domain = self.env['red.contract']._fields['partner_id'].domain
        self.assertNotIn(reg.partner_id, self.env['res.partner'].search(domain))
        # Same e-mail / commercial registration twice is refused
        self.authenticate(None, None)
        page = self.url_open('/red/register')
        data['csrf_token'] = page.text.split('name="csrf_token" value="')[1].split('"')[0]
        again = self.url_open('/red/register', data=data)
        self.assertIn('already', again.text)
        self.assertEqual(self.env['red.registration'].search_count([('cr_number', '=', '1010999999')]), 1)
        # Management approves, the company can then be contracted and sees the project
        with self.assertRaises(Exception):
            reg.with_user(self.engineer).action_approve()
        reg.with_user(self.manager).action_approve()
        self.assertEqual(reg.partner_id.red_registration_state, 'approved')
        self.assertIn(reg.partner_id, self.env['res.partner'].search(domain))
        contract = self.env['red.contract'].create({
            'title': 'Supervision 2', 'project_id': self.project.id, 'partner_id': reg.partner_id.id,
            'contract_type': 'consultant', 'line_ids': [Command.create({'name': 'Fee', 'unit_price': 10})]})
        contract.action_activate()
        self.authenticate('sara@newdesign.example.com', 'Str0ngPass!')
        self.assertIn('Test Towers', self.url_open('/my/red').text)

    def test_registration_reject(self):
        reg = self.env['red.registration'].create({
            'party_type': 'contractor', 'company_name': 'X', 'contact_name': 'Y', 'phone': '1', 'email': 'x@y.z'})
        with self.assertRaises(Exception):
            reg.with_user(self.manager).action_reject()
        reg.reject_reason = 'Missing documents'
        reg.with_user(self.manager).action_reject()
        self.assertEqual(reg.state, 'rejected')
