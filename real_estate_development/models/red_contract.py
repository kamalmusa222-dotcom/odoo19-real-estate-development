from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class RedContract(models.Model):
    _name = 'red.contract'
    _description = 'Development Contract'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'red.party.mixin']
    _order = 'id desc'
    _check_company_auto = True

    name = fields.Char('Reference', readonly=True, copy=False, default='New')
    title = fields.Char(required=True, tracking=True)
    project_id = fields.Many2one('red.project', required=True, index=True, tracking=True, check_company=True)
    company_id = fields.Many2one(related='project_id.company_id', store=True)
    currency_id = fields.Many2one(related='project_id.currency_id')
    partner_id = fields.Many2one('res.partner', 'Party', required=True, tracking=True,
                                 domain=[('red_registration_state', 'not in', ('pending', 'rejected'))],
                                 help='Contractor, consultant or supplier company. Self-registered companies '
                                      'appear once their registration is approved.')
    contract_type = fields.Selection([
        ('contractor', 'Contractor'),
        ('consultant', 'Consultant'),
        ('supplier', 'Supplier'),
    ], default='contractor', required=True, tracking=True)
    scope = fields.Html('Scope of Work')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('active', 'Active'),
        ('completed', 'Completed'),
        ('terminated', 'Terminated'),
    ], default='draft', required=True, tracking=True, group_expand=True)
    date_signed = fields.Date('Signed On')
    date_start = fields.Date('Start Date')
    date_end = fields.Date('End Date', tracking=True)

    line_ids = fields.One2many('red.contract.line', 'contract_id', 'Bill of Quantities', copy=True)
    certificate_ids = fields.One2many('red.payment.certificate', 'contract_id', 'Payment Certificates')
    variation_ids = fields.One2many('red.variation.order', 'contract_id', 'Variation Orders')

    original_amount = fields.Monetary(compute='_compute_amounts', store=True, tracking=True)
    variation_amount = fields.Monetary('Approved Variations', compute='_compute_amounts', store=True)
    revised_amount = fields.Monetary('Revised Contract Value', compute='_compute_amounts', store=True)
    retention_percent = fields.Float('Retention (%)', default=10.0)
    advance_percent = fields.Float('Advance Payment (%)', default=0.0)
    advance_amount = fields.Monetary(compute='_compute_amounts', store=True)
    advance_recovery_percent = fields.Float('Advance Recovery (%)', default=0.0,
                                            help='Share of every certificate deducted to recover the advance.')
    tax_percent = fields.Float('VAT (%)', default=15.0)

    certified_amount = fields.Monetary('Certified to Date', compute='_compute_progress')
    paid_amount = fields.Monetary('Paid to Date', compute='_compute_progress')
    retention_held = fields.Monetary('Retention Held', compute='_compute_progress')
    advance_recovered = fields.Monetary(compute='_compute_progress')
    advance_remaining = fields.Monetary(compute='_compute_progress')
    progress_percent = fields.Float('Financial Progress (%)', compute='_compute_progress')
    certificate_count = fields.Integer(compute='_compute_progress')
    variation_count = fields.Integer(compute='_compute_progress')

    _dates_check = models.Constraint('CHECK(date_end IS NULL OR date_start IS NULL OR date_end >= date_start)',
                                     'The contract end date must be after its start date.')

    @api.constrains('retention_percent', 'advance_percent', 'advance_recovery_percent', 'tax_percent')
    def _check_percents(self):
        for contract in self:
            for value in (contract.retention_percent, contract.advance_percent,
                          contract.advance_recovery_percent, contract.tax_percent):
                if value < 0 or value > 100:
                    raise ValidationError(self.env._('Contract percentages must be between 0 and 100.'))

    @api.onchange('advance_percent')
    def _onchange_advance_percent(self):
        if not self.advance_recovery_percent:
            self.advance_recovery_percent = self.advance_percent

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('red.contract') or 'New'
        contracts = super().create(vals_list)
        contracts._red_subscribe_parties()
        return contracts

    @api.depends('name', 'title')
    def _compute_display_name(self):
        for contract in self:
            contract.display_name = f'{contract.name} - {contract.title}' if contract.title else contract.name

    @api.depends('line_ids.amount', 'line_ids.variation_id', 'advance_percent')
    def _compute_amounts(self):
        for contract in self:
            original = sum(contract.line_ids.filtered(lambda l: not l.variation_id).mapped('amount'))
            variations = sum(contract.line_ids.filtered('variation_id').mapped('amount'))
            contract.original_amount = original
            contract.variation_amount = variations
            contract.revised_amount = original + variations
            contract.advance_amount = original * contract.advance_percent / 100.0

    def _valid_certificates(self):
        self.ensure_one()
        return self.certificate_ids.filtered(lambda c: c.state in ('approved', 'paid'))

    def _compute_progress(self):
        for contract in self:
            certificates = contract._valid_certificates()
            contract.certified_amount = sum(certificates.mapped('gross_amount'))
            contract.paid_amount = sum(certificates.filtered(lambda c: c.state == 'paid').mapped('net_amount'))
            contract.retention_held = sum(certificates.mapped('retention_amount'))
            contract.advance_recovered = sum(certificates.mapped('advance_recovery_amount'))
            contract.advance_remaining = max(0.0, contract.advance_amount - contract.advance_recovered)
            contract.progress_percent = contract.certified_amount * 100.0 / contract.revised_amount \
                if contract.revised_amount else 0.0
            contract.certificate_count = len(contract.certificate_ids)
            contract.variation_count = len(contract.variation_ids)

    def _red_party_partners(self):
        return self.partner_id

    def action_activate(self):
        for contract in self:
            if contract.contract_type != 'supplier' and not contract.line_ids:
                raise UserError(self.env._('Add the bill of quantities (or the lump-sum fee) before activating '
                                           'contract %s.', contract.name))
        self.write({'state': 'active', 'date_signed': fields.Date.context_today(self)})
        self._red_post(self.env._('The contract is active.'))

    def action_complete(self):
        self.write({'state': 'completed'})

    def action_terminate(self):
        self.write({'state': 'terminated'})

    def action_draft(self):
        self.write({'state': 'draft'})

    def action_new_certificate(self):
        self.ensure_one()
        certificate = self.env['red.payment.certificate'].create({'contract_id': self.id})
        certificate.action_load_lines()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'red.payment.certificate',
            'res_id': certificate.id,
            'view_mode': 'form',
        }

    def action_open_certificates(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Payment Certificates'),
            'res_model': 'red.payment.certificate',
            'view_mode': 'list,form',
            'domain': [('contract_id', '=', self.id)],
            'context': {'default_contract_id': self.id},
        }

    def action_open_variations(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Variation Orders'),
            'res_model': 'red.variation.order',
            'view_mode': 'list,form',
            'domain': [('contract_id', '=', self.id)],
            'context': {'default_contract_id': self.id},
        }

    def action_grant_portal(self):
        """Open the standard portal access wizard for the contract party."""
        self.ensure_one()
        return self.env['ir.actions.act_window']._for_xml_id('portal.partner_wizard_action') | {
            'context': {'active_ids': self.partner_id.ids, 'active_model': 'res.partner'},
        }


class RedContractLine(models.Model):
    _name = 'red.contract.line'
    _description = 'Contract BOQ Line'
    _order = 'contract_id, sequence, id'

    contract_id = fields.Many2one('red.contract', required=True, ondelete='cascade', index=True)
    currency_id = fields.Many2one(related='contract_id.currency_id')
    sequence = fields.Integer(default=10)
    code = fields.Char('Item')
    name = fields.Char('Description', required=True)
    uom = fields.Char('Unit', default='LS')
    quantity = fields.Float(default=1.0, digits='Product Unit')
    unit_price = fields.Monetary()
    amount = fields.Monetary(compute='_compute_amount', store=True)
    variation_id = fields.Many2one('red.variation.order', 'Variation Order', readonly=True, ondelete='restrict')
    certified_qty = fields.Float('Certified Qty', compute='_compute_certified', digits='Product Unit')
    certified_percent = fields.Float('Certified (%)', compute='_compute_certified')

    _qty_positive = models.Constraint('CHECK(quantity >= 0)', 'BOQ quantities cannot be negative.')

    @api.depends('quantity', 'unit_price')
    def _compute_amount(self):
        for line in self:
            line.amount = line.quantity * line.unit_price

    def _compute_certified(self):
        cert_lines = self.env['red.payment.certificate.line'].search([
            ('contract_line_id', 'in', self.ids),
            ('certificate_id.state', 'in', ('approved', 'paid')),
        ])
        for line in self:
            qty = sum(cert_lines.filtered(lambda c: c.contract_line_id == line).mapped('current_qty'))
            line.certified_qty = qty
            line.certified_percent = qty * 100.0 / line.quantity if line.quantity else 0.0

    @api.depends('code', 'name')
    def _compute_display_name(self):
        for line in self:
            line.display_name = f'{line.code} {line.name}' if line.code else line.name
