from datetime import date

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

PROJECT_STATES = [
    ('study', 'Feasibility Study'),
    ('design', 'Design'),
    ('licensing', 'Licensing'),
    ('construction', 'Construction'),
    ('handover', 'Handover'),
    ('closed', 'Closed'),
    ('cancelled', 'Cancelled'),
]


class RedPartyMixin(models.AbstractModel):
    """Shared behaviour of documents exchanged between the developer, its contractors and consultants."""
    _name = 'red.party.mixin'
    _description = 'Real Estate Development: shared document behaviour'

    def _red_party_partners(self):
        """Partners that must follow the document: the contractor and the project's consultants."""
        self.ensure_one()
        partners = self.env['res.partner']
        if 'partner_id' in self._fields and self.partner_id:
            partners |= self.partner_id
        project = self.project_id if 'project_id' in self._fields else self.env['red.project']
        if project:
            partners |= project.consultant_partner_ids
        return partners

    def _red_subscribe_parties(self):
        for record in self:
            partners = record._red_party_partners()
            if partners:
                record.message_subscribe(partner_ids=partners.ids)

    def _red_post(self, body, notify=True):
        """Log a state change; `notify` sends it by e-mail to the followers (contractor, consultant)."""
        for record in self:
            record.message_post(
                body=Markup('<p>%s</p>') % body,
                subtype_xmlid='mail.mt_comment' if notify else 'mail.mt_note',
            )

    def _red_schedule_manager_activity(self, summary):
        for record in self:
            manager = record.project_id.manager_id
            if manager and manager.has_group('real_estate_development.group_red_user'):
                record.activity_schedule('mail.mail_activity_data_todo', summary=summary, user_id=manager.id)

    def _red_check_manager(self):
        if not self.env.su and not self.env.user.has_group('real_estate_development.group_red_manager'):
            raise AccessError(self.env._('Only the development management can do this.'))

    def _red_close_activities(self):
        self.activity_ids.action_feedback(feedback=self.env._('Done'))


class RedProject(models.Model):
    _name = 'red.project'
    _description = 'Development Project'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'sequence, id desc'
    _check_company_auto = True

    name = fields.Char(required=True, tracking=True)
    code = fields.Char('Reference', readonly=True, copy=False, default='New')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    color = fields.Integer()
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    project_type = fields.Selection([
        ('residential', 'Residential'),
        ('commercial', 'Commercial'),
        ('mixed', 'Mixed Use'),
        ('villas', 'Villas Compound'),
        ('hospitality', 'Hospitality'),
        ('infrastructure', 'Infrastructure'),
    ], default='residential', required=True, tracking=True)
    state = fields.Selection(PROJECT_STATES, string='Stage', default='study', required=True,
                             tracking=True, group_expand=True)
    manager_id = fields.Many2one('res.users', 'Project Manager', default=lambda self: self.env.user,
                                 tracking=True, domain=[('share', '=', False)])
    image_1920 = fields.Image('Cover Image', max_width=1280, max_height=1280)
    image_512 = fields.Image('Cover Image 512', related='image_1920', max_width=512, max_height=512, store=True)
    description = fields.Html()

    city = fields.Char()
    district = fields.Char()
    plot_number = fields.Char('Plot / Deed No.')
    location_url = fields.Char('Map Link')
    land_area = fields.Float('Land Area (m²)')
    built_up_area = fields.Float('Built-up Area (m²)')
    floors = fields.Integer('Floors')

    date_start = fields.Date('Planned Start', tracking=True)
    date_end = fields.Date('Planned Completion', tracking=True)
    date_actual_end = fields.Date('Actual Completion')
    budget = fields.Monetary('Total Budget', tracking=True)

    phase_ids = fields.One2many('red.project.phase', 'project_id', 'Phases', copy=True)
    unit_ids = fields.One2many('red.unit', 'project_id', 'Units')
    risk_ids = fields.One2many('red.risk', 'project_id', 'Risks')
    contract_ids = fields.One2many('red.contract', 'project_id', 'Contracts')
    certificate_ids = fields.One2many('red.payment.certificate', 'project_id', 'Payment Certificates')
    variation_ids = fields.One2many('red.variation.order', 'project_id', 'Variation Orders')
    daily_report_ids = fields.One2many('red.daily.report', 'project_id', 'Daily Reports')
    inspection_ids = fields.One2many('red.inspection.request', 'project_id', 'Inspection Requests')
    submittal_ids = fields.One2many('red.submittal', 'project_id', 'Submittals')
    ncr_ids = fields.One2many('red.ncr', 'project_id', 'NCRs')

    consultant_partner_ids = fields.Many2many('res.partner', compute='_compute_parties', string='Consultants')
    contractor_partner_ids = fields.Many2many('res.partner', compute='_compute_parties', string='Contractors')

    progress = fields.Float('Actual Progress (%)', compute='_compute_progress', store=True, aggregator='avg')
    planned_progress = fields.Float('Planned Progress (%)', compute='_compute_planned_progress')
    schedule_status = fields.Selection([
        ('not_started', 'Not Started'),
        ('on_track', 'On Track'),
        ('at_risk', 'At Risk'),
        ('delayed', 'Delayed'),
        ('done', 'Completed'),
    ], compute='_compute_planned_progress')

    contracted_amount = fields.Monetary(compute='_compute_financials')
    certified_amount = fields.Monetary(compute='_compute_financials')
    paid_amount = fields.Monetary(compute='_compute_financials')
    budget_used_percent = fields.Float('Budget Committed (%)', compute='_compute_financials')

    unit_count = fields.Integer(compute='_compute_units')
    unit_sold_count = fields.Integer(compute='_compute_units')
    sales_value = fields.Monetary(compute='_compute_units')

    contract_count = fields.Integer(compute='_compute_counts')
    certificate_count = fields.Integer(compute='_compute_counts')
    variation_count = fields.Integer(compute='_compute_counts')
    daily_report_count = fields.Integer(compute='_compute_counts')
    inspection_count = fields.Integer(compute='_compute_counts')
    submittal_count = fields.Integer(compute='_compute_counts')
    open_ncr_count = fields.Integer(compute='_compute_counts')
    risk_count = fields.Integer(compute='_compute_counts')

    _code_uniq = models.Constraint('UNIQUE(code, company_id)', 'The project reference must be unique.')

    @api.constrains('date_start', 'date_end')
    def _check_dates(self):
        for project in self:
            if project.date_start and project.date_end and project.date_end < project.date_start:
                raise ValidationError(self.env._('The planned completion must be after the planned start.'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('code', 'New') == 'New':
                vals['code'] = self.env['ir.sequence'].next_by_code('red.project') or 'New'
        return super().create(vals_list)

    @api.depends('name', 'code')
    def _compute_display_name(self):
        for project in self:
            project.display_name = f'[{project.code}] {project.name}' if project.code and project.code != 'New' \
                else project.name

    @api.depends('contract_ids.partner_id', 'contract_ids.contract_type', 'contract_ids.state')
    def _compute_parties(self):
        for project in self:
            contracts = project.contract_ids.filtered(lambda c: c.state in ('active', 'completed'))
            project.consultant_partner_ids = contracts.filtered(
                lambda c: c.contract_type == 'consultant').partner_id
            project.contractor_partner_ids = contracts.filtered(
                lambda c: c.contract_type == 'contractor').partner_id

    @api.depends('phase_ids.progress', 'phase_ids.weight')
    def _compute_progress(self):
        for project in self:
            weight = sum(project.phase_ids.mapped('weight'))
            project.progress = sum(p.progress * p.weight for p in project.phase_ids) / weight if weight else 0.0

    @api.depends('date_start', 'date_end', 'progress', 'state')
    def _compute_planned_progress(self):
        today = fields.Date.context_today(self)
        for project in self:
            planned = 0.0
            if project.date_start and project.date_end:
                total = (project.date_end - project.date_start).days or 1
                elapsed = (today - project.date_start).days
                planned = max(0.0, min(100.0, elapsed * 100.0 / total))
            project.planned_progress = planned
            if project.state in ('closed', 'handover') or project.progress >= 100:
                status = 'done'
            elif not project.date_start or today < project.date_start:
                status = 'not_started'
            elif project.progress >= planned - 5:
                status = 'on_track'
            elif project.progress >= planned - 15:
                status = 'at_risk'
            else:
                status = 'delayed'
            project.schedule_status = status

    def _compute_financials(self):
        for project in self:
            contracts = project.contract_ids.filtered(lambda c: c.state in ('active', 'completed'))
            certificates = project.certificate_ids.filtered(lambda c: c.state in ('approved', 'paid'))
            project.contracted_amount = sum(contracts.mapped('revised_amount'))
            project.certified_amount = sum(certificates.mapped('gross_amount'))
            project.paid_amount = sum(certificates.filtered(lambda c: c.state == 'paid').mapped('net_amount'))
            project.budget_used_percent = project.contracted_amount * 100.0 / project.budget \
                if project.budget else 0.0

    def _compute_units(self):
        for project in self:
            sold = project.unit_ids.filtered(lambda u: u.state == 'sold')
            project.unit_count = len(project.unit_ids)
            project.unit_sold_count = len(sold)
            project.sales_value = sum(sold.mapped('price'))

    def _compute_counts(self):
        for project in self:
            project.contract_count = len(project.contract_ids)
            project.certificate_count = len(project.certificate_ids)
            project.variation_count = len(project.variation_ids)
            project.daily_report_count = len(project.daily_report_ids)
            project.inspection_count = len(project.inspection_ids)
            project.submittal_count = len(project.submittal_ids)
            project.open_ncr_count = len(project.ncr_ids.filtered(lambda n: n.state in ('open', 'responded')))
            project.risk_count = len(project.risk_ids.filtered(lambda r: r.state == 'open'))

    def _red_open(self, model, name, extra_context=None):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': name,
            'res_model': model,
            'view_mode': 'list,form',
            'domain': [('project_id', '=', self.id)],
            'context': dict({'default_project_id': self.id}, **(extra_context or {})),
        }

    def action_open_contracts(self):
        return self._red_open('red.contract', self.env._('Contracts'))

    def action_open_certificates(self):
        return self._red_open('red.payment.certificate', self.env._('Payment Certificates'))

    def action_open_variations(self):
        return self._red_open('red.variation.order', self.env._('Variation Orders'))

    def action_open_daily_reports(self):
        return self._red_open('red.daily.report', self.env._('Daily Reports'))

    def action_open_inspections(self):
        return self._red_open('red.inspection.request', self.env._('Inspection Requests'))

    def action_open_submittals(self):
        return self._red_open('red.submittal', self.env._('Submittals'))

    def action_open_ncrs(self):
        return self._red_open('red.ncr', self.env._('Non-Conformance Reports'))

    def action_open_units(self):
        action = self._red_open('red.unit', self.env._('Units'))
        action['view_mode'] = 'kanban,list,form'
        return action

    def action_open_risks(self):
        return self._red_open('red.risk', self.env._('Risks'))


class RedProjectPhase(models.Model):
    _name = 'red.project.phase'
    _description = 'Project Phase'
    _order = 'project_id, sequence, id'

    project_id = fields.Many2one('red.project', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True)
    weight = fields.Float(default=1.0, help='Relative weight of the phase in the project progress.')
    date_start = fields.Date('Start')
    date_end = fields.Date('End')
    progress = fields.Float('Progress (%)')
    state = fields.Selection([
        ('todo', 'Not Started'),
        ('progress', 'In Progress'),
        ('done', 'Done'),
    ], compute='_compute_state', store=True)
    note = fields.Char()

    _progress_range = models.Constraint('CHECK(progress >= 0 AND progress <= 100)',
                                        'Phase progress must be between 0 and 100.')
    _weight_positive = models.Constraint('CHECK(weight >= 0)', 'The phase weight cannot be negative.')

    @api.depends('progress')
    def _compute_state(self):
        for phase in self:
            phase.state = 'done' if phase.progress >= 100 else 'progress' if phase.progress > 0 else 'todo'


class RedUnit(models.Model):
    _name = 'red.unit'
    _description = 'Property Unit'
    _inherit = ['mail.thread']
    _order = 'project_id, building, floor, name'

    project_id = fields.Many2one('red.project', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='project_id.company_id', store=True)
    currency_id = fields.Many2one(related='project_id.currency_id')
    name = fields.Char('Unit No.', required=True)
    building = fields.Char()
    floor = fields.Integer()
    unit_type = fields.Selection([
        ('apartment', 'Apartment'),
        ('villa', 'Villa'),
        ('townhouse', 'Townhouse'),
        ('office', 'Office'),
        ('shop', 'Shop'),
        ('land', 'Land Plot'),
    ], default='apartment', required=True)
    area = fields.Float('Area (m²)')
    rooms = fields.Integer('Bedrooms')
    price = fields.Monetary(tracking=True)
    price_per_m2 = fields.Monetary('Price / m²', compute='_compute_price_per_m2')
    state = fields.Selection([
        ('available', 'Available'),
        ('reserved', 'Reserved'),
        ('sold', 'Sold'),
    ], default='available', required=True, tracking=True, group_expand=True)
    buyer_id = fields.Many2one('res.partner', 'Buyer', tracking=True)
    date_sold = fields.Date('Sale Date')

    _name_uniq = models.Constraint('UNIQUE(project_id, building, name)',
                                   'A unit number must be unique per building and project.')

    @api.depends('price', 'area')
    def _compute_price_per_m2(self):
        for unit in self:
            unit.price_per_m2 = unit.price / unit.area if unit.area else 0.0

    def action_reserve(self):
        self.write({'state': 'reserved'})

    def action_sell(self):
        for unit in self:
            if not unit.buyer_id:
                raise ValidationError(self.env._('Set the buyer of unit %s before selling it.', unit.name))
        self.write({'state': 'sold', 'date_sold': fields.Date.context_today(self)})

    def action_release(self):
        self.write({'state': 'available', 'buyer_id': False, 'date_sold': False})


class RedRisk(models.Model):
    _name = 'red.risk'
    _description = 'Project Risk'
    _inherit = ['mail.thread']
    _order = 'score desc, id desc'

    project_id = fields.Many2one('red.project', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='project_id.company_id', store=True)
    name = fields.Char('Risk', required=True)
    category = fields.Selection([
        ('financial', 'Financial'),
        ('schedule', 'Schedule'),
        ('technical', 'Technical'),
        ('regulatory', 'Regulatory'),
        ('safety', 'Health & Safety'),
        ('market', 'Market'),
    ], default='schedule', required=True)
    probability = fields.Selection([(str(i), str(i)) for i in range(1, 6)], default='3', required=True)
    impact = fields.Selection([(str(i), str(i)) for i in range(1, 6)], default='3', required=True)
    score = fields.Integer(compute='_compute_score', store=True)
    level = fields.Selection([
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('critical', 'Critical'),
    ], compute='_compute_score', store=True)
    owner_id = fields.Many2one('res.users', 'Owner', default=lambda self: self.env.user)
    mitigation = fields.Text('Mitigation Plan')
    state = fields.Selection([('open', 'Open'), ('closed', 'Closed')], default='open', tracking=True)

    @api.depends('probability', 'impact')
    def _compute_score(self):
        for risk in self:
            risk.score = int(risk.probability or 0) * int(risk.impact or 0)
            risk.level = 'critical' if risk.score >= 16 else 'high' if risk.score >= 10 \
                else 'medium' if risk.score >= 5 else 'low'

    def action_close(self):
        self.write({'state': 'closed'})

    def action_reopen(self):
        self.write({'state': 'open'})


def months_back(today, count):
    """First day of each of the last `count` months, oldest first."""
    result = []
    year, month = today.year, today.month
    for _i in range(count):
        result.append(date(year, month, 1))
        month -= 1
        if not month:
            month, year = 12, year - 1
    return list(reversed(result))
