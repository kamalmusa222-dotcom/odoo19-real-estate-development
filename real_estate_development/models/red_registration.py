from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

REGISTRATION_STATES = [
    ('pending', 'Pending Review'),
    ('approved', 'Approved'),
    ('rejected', 'Rejected'),
]


class ResPartner(models.Model):
    _inherit = 'res.partner'

    red_party_type = fields.Selection([
        ('contractor', 'Contractor'),
        ('consultant', 'Consultant'),
    ], string='Development Party', index=True, copy=False)
    red_registration_state = fields.Selection(REGISTRATION_STATES, string='Registration Status', copy=False,
                                              index=True)


class RedRegistration(models.Model):
    _name = 'red.registration'
    _description = 'Contractor / Consultant Registration'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    name = fields.Char('Reference', readonly=True, copy=False, default='New')
    party_type = fields.Selection([
        ('contractor', 'Contractor'),
        ('consultant', 'Consultant'),
    ], 'Registering As', required=True, default='contractor', tracking=True)
    company_name = fields.Char('Company', required=True, tracking=True)
    cr_number = fields.Char('Commercial Registration No.', tracking=True)
    vat = fields.Char('VAT No.')
    city = fields.Char()
    specialty = fields.Char('Specialties', help='Main fields of work, e.g. buildings, MEP, infrastructure.')
    classification = fields.Char('Classification / Grade')
    years_experience = fields.Integer('Years of Experience')
    website = fields.Char()
    contact_name = fields.Char('Contact Person', required=True)
    contact_position = fields.Char('Position')
    phone = fields.Char(required=True)
    email = fields.Char(required=True)
    note = fields.Text('About the Company')
    state = fields.Selection(REGISTRATION_STATES, default='pending', required=True, tracking=True,
                             group_expand=True, copy=False)
    reject_reason = fields.Text('Rejection Reason', tracking=True)
    partner_id = fields.Many2one('res.partner', 'Company Contact', readonly=True, copy=False)
    user_id = fields.Many2one('res.users', 'Portal User', readonly=True, copy=False)
    reviewed_by_id = fields.Many2one('res.users', 'Reviewed By', readonly=True, copy=False)
    date_reviewed = fields.Datetime('Reviewed On', readonly=True, copy=False)
    contract_count = fields.Integer(compute='_compute_contract_count')
    attachment_count = fields.Integer('Documents', compute='_compute_attachment_count')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('red.registration') or 'New'
        records = super().create(vals_list)
        records._notify_managers()
        return records

    def _compute_contract_count(self):
        for reg in self:
            reg.contract_count = self.env['red.contract'].search_count(
                [('partner_id', '=', reg.partner_id.id)]) if reg.partner_id else 0

    def _compute_attachment_count(self):
        data = dict(self.env['ir.attachment']._read_group(
            [('res_model', '=', self._name), ('res_id', 'in', self.ids)], ['res_id'], ['__count']))
        for reg in self:
            reg.attachment_count = data.get(reg.id, 0)

    def _notify_managers(self):
        group = self.env.ref('real_estate_development.group_red_manager', raise_if_not_found=False)
        managers = group.sudo().all_user_ids.filtered(lambda u: u.active and not u.share and u.id != 1) \
            if group else self.env['res.users']
        for reg in self:
            for manager in managers:
                reg.sudo().activity_schedule(
                    'mail.mail_activity_data_todo', user_id=manager.id,
                    summary=self.env._('Review registration of %s', reg.company_name))

    def action_approve(self):
        self._check_manager()
        for reg in self:
            if reg.state != 'pending':
                raise UserError(self.env._('Only pending registrations can be approved.'))
            reg.partner_id.sudo().write({'red_registration_state': 'approved', 'red_party_type': reg.party_type})
            reg.write({'state': 'approved', 'reviewed_by_id': self.env.uid,
                       'date_reviewed': fields.Datetime.now()})
            reg.activity_ids.action_feedback(feedback=self.env._('Approved'))
            reg._post_to_applicant(self.env._(
                'Your registration has been approved. Your projects will appear in your portal as soon as a '
                'contract with your company is activated.'))

    def action_reject(self):
        self._check_manager()
        for reg in self:
            if reg.state != 'pending':
                raise UserError(self.env._('Only pending registrations can be rejected.'))
            if not reg.reject_reason:
                raise UserError(self.env._('Write the rejection reason first.'))
            reg.partner_id.sudo().write({'red_registration_state': 'rejected'})
            reg.write({'state': 'rejected', 'reviewed_by_id': self.env.uid,
                       'date_reviewed': fields.Datetime.now()})
            reg.activity_ids.action_feedback(feedback=self.env._('Rejected'))
            reg._post_to_applicant(self.env._('Your registration has been rejected: %s', reg.reject_reason))

    def action_reset(self):
        self._check_manager()
        for reg in self.filtered(lambda r: r.state == 'rejected'):
            reg.partner_id.sudo().write({'red_registration_state': 'pending'})
            reg.write({'state': 'pending', 'reject_reason': False})

    def action_new_contract(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'red.contract',
            'view_mode': 'form',
            'context': {'default_partner_id': self.partner_id.id, 'default_contract_type': self.party_type},
        }

    def action_open_contracts(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Contracts'),
            'res_model': 'red.contract',
            'view_mode': 'list,form',
            'domain': [('partner_id', '=', self.partner_id.id)],
            'context': {'default_partner_id': self.partner_id.id, 'default_contract_type': self.party_type},
        }

    def _post_to_applicant(self, body):
        for reg in self:
            partners = reg.user_id.partner_id
            reg.message_post(body=body, partner_ids=partners.ids, message_type='comment',
                             subtype_xmlid='mail.mt_comment')

    def _check_manager(self):
        if not self.env.su and not self.env.user.has_group('real_estate_development.group_red_manager'):
            raise AccessError(self.env._('Only the development management can review registrations.'))
