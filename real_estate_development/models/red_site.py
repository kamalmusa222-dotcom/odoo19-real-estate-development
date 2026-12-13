from odoo import api, fields, models
from odoo.exceptions import UserError

DISCIPLINES = [
    ('civil', 'Civil / Structural'),
    ('architectural', 'Architectural'),
    ('mechanical', 'Mechanical (HVAC)'),
    ('electrical', 'Electrical'),
    ('plumbing', 'Plumbing'),
    ('fire', 'Fire Fighting'),
    ('finishing', 'Finishing'),
    ('landscape', 'Landscape'),
    ('other', 'Other'),
]


class RedSiteDocument(models.AbstractModel):
    """Common fields of the documents a contractor raises on site."""
    _name = 'red.site.document'
    _description = 'Site Document'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'red.party.mixin']
    _sequence_code = False

    name = fields.Char('Reference', readonly=True, copy=False, default='New')
    project_id = fields.Many2one('red.project', required=True, index=True, tracking=True)
    company_id = fields.Many2one(related='project_id.company_id', store=True)
    partner_id = fields.Many2one('res.partner', 'Contractor', required=True, index=True, tracking=True)
    consultant_comment = fields.Text("Consultant's Comment", tracking=True)
    attachment_count = fields.Integer('Files', compute='_compute_attachment_count')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New' and self._sequence_code:
                vals['name'] = self.env['ir.sequence'].next_by_code(self._sequence_code) or 'New'
        records = super().create(vals_list)
        records._red_subscribe_parties()
        return records

    def _compute_attachment_count(self):
        data = self.env['ir.attachment']._read_group(
            [('res_model', '=', self._name), ('res_id', 'in', self.ids)], ['res_id'], ['__count'])
        counts = dict(data)
        for record in self:
            record.attachment_count = counts.get(record.id, 0)

    def _red_attachments(self):
        self.ensure_one()
        return self.env['ir.attachment'].sudo().search(
            [('res_model', '=', self._name), ('res_id', '=', self.id)], order='id')

    def _require(self, states, message):
        for record in self:
            if record.state not in states:
                raise UserError(message)


class RedDailyReport(models.Model):
    _name = 'red.daily.report'
    _description = 'Daily Site Report'
    _inherit = ['red.site.document']
    _order = 'date desc, id desc'
    _sequence_code = 'red.daily.report'

    date = fields.Date(default=fields.Date.context_today, required=True, tracking=True)
    weather = fields.Selection([
        ('sunny', 'Sunny'),
        ('cloudy', 'Cloudy'),
        ('windy', 'Windy / Dusty'),
        ('rainy', 'Rainy'),
        ('hot', 'Extreme Heat'),
    ], default='sunny')
    temperature = fields.Integer('Temperature (°C)')
    manpower = fields.Integer('Workers')
    engineers = fields.Integer()
    equipment = fields.Text('Equipment on Site')
    work_done = fields.Text('Work Done Today', required=True)
    work_planned = fields.Text('Planned for Tomorrow')
    issues = fields.Text('Issues / Delays')
    safety_incidents = fields.Integer('Safety Incidents')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('reviewed', 'Reviewed'),
    ], default='draft', required=True, tracking=True, copy=False)

    _report_uniq = models.Constraint('UNIQUE(project_id, partner_id, date)',
                                     'A contractor can only file one daily report per project and day.')

    def action_submit(self):
        self._require(('draft',), self.env._('Only draft reports can be submitted.'))
        self.write({'state': 'submitted'})
        self._red_post(self.env._('Daily report submitted.'), notify=False)

    def action_review(self):
        self._require(('submitted',), self.env._('Only submitted reports can be reviewed.'))
        self.write({'state': 'reviewed'})
        for report in self:
            report._red_post(self.env._('Reviewed by the consultant. %s', report.consultant_comment or ''))


class RedInspectionRequest(models.Model):
    _name = 'red.inspection.request'
    _description = 'Inspection Request'
    _inherit = ['red.site.document']
    _order = 'id desc'
    _sequence_code = 'red.inspection.request'

    discipline = fields.Selection(DISCIPLINES, default='civil', required=True)
    location = fields.Char('Location / Zone', required=True)
    description = fields.Text('Work to Inspect', required=True)
    requested_datetime = fields.Datetime('Requested Inspection Time', required=True,
                                         default=fields.Datetime.now)
    inspection_datetime = fields.Datetime('Inspected On', readonly=True, copy=False)
    inspector_id = fields.Many2one('res.users', 'Inspector', readonly=True, copy=False)
    revision = fields.Integer(default=0, readonly=True, copy=False)
    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Awaiting Inspection'),
        ('approved', 'Approved'),
        ('approved_comments', 'Approved with Comments'),
        ('rejected', 'Rejected'),
    ], default='draft', required=True, tracking=True, copy=False, group_expand=True)

    def action_submit(self):
        self._require(('draft',), self.env._('Only draft inspection requests can be submitted.'))
        self.write({'state': 'submitted'})
        self._red_post(self.env._('Inspection requested.'))

    def _inspect(self, state, label):
        self._require(('submitted',), self.env._('Only requests awaiting inspection can be answered.'))
        if state != 'approved':
            for request in self:
                if not request.consultant_comment:
                    raise UserError(self.env._('Write the inspection comments first.'))
        self.write({'state': state, 'inspection_datetime': fields.Datetime.now(), 'inspector_id': self.env.uid})
        for request in self:
            request._red_post(f'{label} {request.consultant_comment or ""}'.strip())

    def action_approve(self):
        self._inspect('approved', self.env._('Inspection passed.'))

    def action_approve_comments(self):
        self._inspect('approved_comments', self.env._('Inspection passed with comments:'))

    def action_reject(self):
        self._inspect('rejected', self.env._('Inspection failed:'))

    def action_resubmit(self):
        self._require(('rejected',), self.env._('Only rejected inspection requests can be resubmitted.'))
        for request in self:
            request.write({'state': 'submitted', 'revision': request.revision + 1,
                           'inspection_datetime': False})
            request._red_post(self.env._('Re-inspection requested (revision %s).', request.revision))


class RedSubmittal(models.Model):
    _name = 'red.submittal'
    _description = 'Submittal'
    _inherit = ['red.site.document']
    _order = 'id desc'
    _sequence_code = 'red.submittal'

    title = fields.Char(required=True, tracking=True)
    submittal_type = fields.Selection([
        ('shop_drawing', 'Shop Drawing'),
        ('material', 'Material Approval'),
        ('method', 'Method Statement'),
        ('sample', 'Sample'),
        ('asbuilt', 'As-Built Drawing'),
        ('other', 'Other'),
    ], 'Type', default='shop_drawing', required=True)
    discipline = fields.Selection(DISCIPLINES, default='architectural', required=True)
    revision = fields.Integer(default=0, readonly=True, copy=False)
    description = fields.Text()
    due_date = fields.Date('Review Due', tracking=True)
    date_submitted = fields.Date(readonly=True, copy=False)
    date_reviewed = fields.Date(readonly=True, copy=False)
    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Under Review'),
        ('approved', 'A - Approved'),
        ('approved_noted', 'B - Approved as Noted'),
        ('revise', 'C - Revise and Resubmit'),
        ('rejected', 'D - Rejected'),
    ], default='draft', required=True, tracking=True, copy=False, group_expand=True)
    is_overdue = fields.Boolean(compute='_compute_is_overdue')

    @api.depends('due_date', 'state')
    def _compute_is_overdue(self):
        today = fields.Date.context_today(self)
        for submittal in self:
            submittal.is_overdue = submittal.state == 'submitted' and bool(submittal.due_date) \
                and submittal.due_date < today

    def action_submit(self):
        self._require(('draft',), self.env._('Only draft submittals can be submitted.'))
        today = fields.Date.context_today(self)
        for submittal in self:
            submittal.write({'state': 'submitted', 'date_submitted': today,
                             'due_date': submittal.due_date or fields.Date.add(today, days=7)})
        self._red_post(self.env._('Submitted for the consultant review.'))

    def _review(self, state):
        self._require(('submitted',), self.env._('Only submittals under review can be coded.'))
        if state != 'approved':
            for submittal in self:
                if not submittal.consultant_comment:
                    raise UserError(self.env._('Write the review comments first.'))
        self.write({'state': state, 'date_reviewed': fields.Date.context_today(self)})
        label = dict(self._fields['state']._description_selection(self.env))[state]
        for submittal in self:
            submittal._red_post(f'{label}. {submittal.consultant_comment or ""}'.strip())

    def action_code_a(self):
        self._review('approved')

    def action_code_b(self):
        self._review('approved_noted')

    def action_code_c(self):
        self._review('revise')

    def action_code_d(self):
        self._review('rejected')

    def action_resubmit(self):
        self._require(('revise', 'rejected'), self.env._('Only submittals coded C or D can be resubmitted.'))
        today = fields.Date.context_today(self)
        for submittal in self:
            submittal.write({'state': 'submitted', 'revision': submittal.revision + 1, 'date_submitted': today,
                             'due_date': fields.Date.add(today, days=7), 'date_reviewed': False})
            submittal._red_post(self.env._('Resubmitted as revision %s.', submittal.revision))


class RedNcr(models.Model):
    _name = 'red.ncr'
    _description = 'Non-Conformance Report'
    _inherit = ['red.site.document']
    _order = 'id desc'
    _sequence_code = 'red.ncr'

    title = fields.Char(required=True, tracking=True)
    date = fields.Date(default=fields.Date.context_today, required=True)
    issued_by_id = fields.Many2one('res.users', 'Issued By', default=lambda self: self.env.user, readonly=True)
    severity = fields.Selection([
        ('minor', 'Minor'),
        ('major', 'Major'),
        ('critical', 'Critical'),
    ], default='minor', required=True, tracking=True)
    discipline = fields.Selection(DISCIPLINES, default='civil', required=True)
    location = fields.Char('Location / Zone')
    description = fields.Text('Non-Conformance', required=True)
    corrective_action = fields.Text("Contractor's Corrective Action", tracking=True)
    due_date = fields.Date('Close By', tracking=True)
    date_closed = fields.Date(readonly=True, copy=False)
    state = fields.Selection([
        ('open', 'Open'),
        ('responded', 'Action Proposed'),
        ('closed', 'Closed'),
        ('cancelled', 'Cancelled'),
    ], default='open', required=True, tracking=True, copy=False, group_expand=True)
    is_overdue = fields.Boolean(compute='_compute_is_overdue')

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for ncr in records:
            ncr._red_post(self.env._('Non-conformance issued: %s', ncr.title))
        return records

    @api.depends('due_date', 'state')
    def _compute_is_overdue(self):
        today = fields.Date.context_today(self)
        for ncr in self:
            ncr.is_overdue = ncr.state in ('open', 'responded') and bool(ncr.due_date) and ncr.due_date < today

    def action_respond(self):
        self._require(('open',), self.env._('Only open NCRs can be answered.'))
        for ncr in self:
            if not ncr.corrective_action:
                raise UserError(self.env._('Describe the corrective action first.'))
        self.write({'state': 'responded'})
        for ncr in self:
            ncr._red_post(self.env._('Corrective action proposed: %s', ncr.corrective_action))

    def action_close(self):
        self._require(('open', 'responded'), self.env._('This NCR is already closed.'))
        self.write({'state': 'closed', 'date_closed': fields.Date.context_today(self)})
        self._red_post(self.env._('NCR closed after verification.'))

    def action_reopen(self):
        self._require(('responded',), self.env._('Only NCRs with a proposed action can be sent back.'))
        self.write({'state': 'open'})
        for ncr in self:
            ncr._red_post(self.env._('Corrective action not accepted. %s', ncr.consultant_comment or ''))

    def action_cancel(self):
        self.write({'state': 'cancelled'})
