from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_is_zero
from odoo.tools.misc import formatLang

CERTIFICATE_STATES = [
    ('draft', 'Draft'),
    ('submitted', 'Under Consultant Review'),
    ('reviewed', 'Awaiting Management Approval'),
    ('approved', 'Approved'),
    ('paid', 'Paid'),
    ('returned', 'Returned for Correction'),
    ('cancelled', 'Cancelled'),
]


class RedPaymentCertificate(models.Model):
    _name = 'red.payment.certificate'
    _description = 'Payment Certificate'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'red.party.mixin']
    _order = 'id desc'

    name = fields.Char('Reference', readonly=True, copy=False, default='New')
    contract_id = fields.Many2one('red.contract', required=True, index=True, tracking=True,
                                  domain=[('state', '=', 'active'), ('contract_type', '!=', 'supplier')])
    project_id = fields.Many2one(related='contract_id.project_id', store=True, index=True)
    partner_id = fields.Many2one(related='contract_id.partner_id', store=True, index=True, string='Contractor')
    company_id = fields.Many2one(related='contract_id.company_id', store=True)
    currency_id = fields.Many2one(related='contract_id.currency_id')
    number = fields.Integer('Certificate No.', readonly=True, copy=False)
    date = fields.Date(default=fields.Date.context_today, required=True)
    period_start = fields.Date('Period From')
    period_end = fields.Date('Period To')
    state = fields.Selection(CERTIFICATE_STATES, default='draft', required=True, tracking=True,
                             group_expand=True, copy=False)
    line_ids = fields.One2many('red.payment.certificate.line', 'certificate_id', 'Work Done', copy=True)
    note = fields.Text("Contractor's Note")
    consultant_comment = fields.Text("Consultant's Comment", tracking=True)
    management_comment = fields.Text("Management's Comment", tracking=True)

    gross_amount = fields.Monetary('Work Done This Period', compute='_compute_amounts', store=True)
    retention_amount = fields.Monetary('Retention', compute='_compute_amounts', store=True)
    advance_recovery_amount = fields.Monetary('Advance Recovery', compute='_compute_amounts', store=True)
    net_before_tax = fields.Monetary('Net Before VAT', compute='_compute_amounts', store=True)
    tax_amount = fields.Monetary('VAT', compute='_compute_amounts', store=True)
    net_amount = fields.Monetary('Net Payable', compute='_compute_amounts', store=True)
    previous_gross = fields.Monetary('Previously Certified', compute='_compute_cumulative')
    cumulative_gross = fields.Monetary('Cumulative Work Done', compute='_compute_cumulative')
    cumulative_percent = fields.Float('Cumulative Progress (%)', compute='_compute_cumulative')

    submitted_by_id = fields.Many2one('res.users', 'Submitted By', readonly=True, copy=False)
    date_submitted = fields.Datetime(readonly=True, copy=False)
    reviewed_by_id = fields.Many2one('res.users', 'Reviewed By', readonly=True, copy=False)
    date_reviewed = fields.Datetime(readonly=True, copy=False)
    approved_by_id = fields.Many2one('res.users', 'Approved By', readonly=True, copy=False)
    date_approved = fields.Datetime(readonly=True, copy=False)
    date_paid = fields.Date(readonly=True, copy=False)
    move_id = fields.Many2one('account.move', 'Vendor Bill', readonly=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('red.payment.certificate') or 'New'
        certificates = super().create(vals_list)
        for certificate in certificates:
            certificate.number = self.search_count([('contract_id', '=', certificate.contract_id.id),
                                                    ('id', '<=', certificate.id)])
        certificates._red_subscribe_parties()
        return certificates

    @api.depends('line_ids.current_amount', 'contract_id.retention_percent', 'contract_id.advance_recovery_percent',
                 'contract_id.tax_percent', 'contract_id.advance_amount')
    def _compute_amounts(self):
        for cert in self:
            contract = cert.contract_id
            gross = sum(cert.line_ids.mapped('current_amount'))
            retention = gross * contract.retention_percent / 100.0
            advance = gross * contract.advance_recovery_percent / 100.0
            if contract.advance_amount:
                recovered = sum(contract.certificate_ids.filtered(
                    lambda c: c.state in ('approved', 'paid') and c._origin.id != cert._origin.id
                ).mapped('advance_recovery_amount'))
                advance = min(advance, max(0.0, contract.advance_amount - recovered))
            else:
                advance = 0.0
            net = gross - retention - advance
            tax = net * contract.tax_percent / 100.0
            cert.gross_amount = gross
            cert.retention_amount = retention
            cert.advance_recovery_amount = advance
            cert.net_before_tax = net
            cert.tax_amount = tax
            cert.net_amount = net + tax

    @api.depends('gross_amount', 'contract_id.revised_amount')
    def _compute_cumulative(self):
        for cert in self:
            previous = cert.contract_id.certificate_ids.filtered(
                lambda c: c.state in ('reviewed', 'approved', 'paid')
                and c._origin.id and (not cert._origin.id or c._origin.id < cert._origin.id))
            cert.previous_gross = sum(previous.mapped('gross_amount'))
            cert.cumulative_gross = cert.previous_gross + cert.gross_amount
            revised = cert.contract_id.revised_amount
            cert.cumulative_percent = cert.cumulative_gross * 100.0 / revised if revised else 0.0

    def action_load_lines(self):
        """Add a line for every BOQ item of the contract that is not on the certificate yet."""
        for cert in self:
            existing = cert.line_ids.contract_line_id
            cert.line_ids = [fields.Command.create({'contract_line_id': line.id})
                             for line in cert.contract_id.line_ids - existing]

    def _check_editable(self):
        for cert in self:
            if cert.state not in ('draft', 'returned'):
                raise UserError(self.env._('Certificate %s can no longer be changed.', cert.name))

    def _check_quantities(self):
        for cert in self:
            if float_is_zero(cert.gross_amount, precision_rounding=cert.currency_id.rounding or 0.01):
                raise UserError(self.env._('Certificate %s has no work done this period.', cert.name))
            for line in cert.line_ids:
                if line.current_qty < 0:
                    raise ValidationError(self.env._('Quantities cannot be negative (%s).', line.name))
                if float_compare(line.cumulative_qty, line.contract_qty, precision_digits=4) > 0:
                    raise ValidationError(self.env._(
                        'Item "%(item)s": cumulative quantity %(cum)s exceeds the contract quantity %(qty)s. '
                        'A variation order is needed first.',
                        item=line.name, cum=line.cumulative_qty, qty=line.contract_qty))
            other_open = cert.contract_id.certificate_ids.filtered(
                lambda c: c != cert and c.state in ('submitted', 'reviewed'))
            if other_open:
                raise UserError(self.env._('Certificate %s of this contract is still under review.',
                                           other_open[0].name))

    def action_submit(self):
        self._check_editable()
        self.line_ids.filtered(lambda l: not l.current_qty).unlink()
        self._check_quantities()
        self.write({'state': 'submitted', 'submitted_by_id': self.env.uid,
                    'date_submitted': fields.Datetime.now()})
        for cert in self:
            cert._red_post(self.env._('Payment certificate %(name)s submitted for review: %(amount)s.',
                                      name=cert.name, amount=cert._fmt(cert.net_amount)))

    def action_consultant_approve(self):
        for cert in self:
            if cert.state != 'submitted':
                raise UserError(self.env._('Only submitted certificates can be reviewed.'))
        self.write({'state': 'reviewed', 'reviewed_by_id': self.env.uid, 'date_reviewed': fields.Datetime.now()})
        for cert in self:
            cert._red_post(self.env._('Certified by the consultant and sent to management for approval.'))
            cert._red_schedule_manager_activity(self.env._('Approve payment certificate %s', cert.name))

    def action_return(self):
        for cert in self:
            if cert.state not in ('submitted', 'reviewed'):
                raise UserError(self.env._('Only certificates under review can be returned.'))
            comment = cert.consultant_comment if cert.state == 'submitted' else cert.management_comment
            if not comment:
                raise UserError(self.env._('Write the reason for returning the certificate in the comment.'))
        for cert in self:
            comment = cert.consultant_comment if cert.state == 'submitted' else cert.management_comment
            cert.state = 'returned'
            cert._red_close_activities()
            cert._red_post(self.env._('Returned to the contractor for correction: %s', comment))

    def action_approve(self):
        self._red_check_manager()
        for cert in self:
            if cert.state != 'reviewed':
                raise UserError(self.env._('The consultant must certify the certificate before approval.'))
        self.write({'state': 'approved', 'approved_by_id': self.env.uid, 'date_approved': fields.Datetime.now()})
        for cert in self:
            cert._red_close_activities()
            cert._red_post(self.env._('Approved by management for payment.'))

    def action_create_bill(self):
        self._red_check_manager()
        for cert in self:
            if cert.state not in ('approved', 'paid') or cert.move_id:
                continue
            # Management may not have accounting rights: the bill is prepared as a draft for accounting
            Journal = self.env['account.journal'].sudo()
            journal = Journal.search([
                *Journal._check_company_domain(cert.company_id),
                ('type', '=', 'purchase')], limit=1)
            if not journal:
                raise UserError(self.env._('Create a purchase journal first.'))
            line_vals = {
                'name': self.env._('%(cert)s - %(contract)s (work done)', cert=cert.name,
                                   contract=cert.contract_id.display_name),
                'quantity': 1,
                'price_unit': cert.net_before_tax,
                'tax_ids': [fields.Command.clear()],
            }
            if cert.tax_amount:
                Tax = self.env['account.tax'].sudo()
                tax = Tax.search([
                    *Tax._check_company_domain(cert.company_id),
                    ('type_tax_use', '=', 'purchase'), ('amount_type', '=', 'percent'),
                    ('amount', '=', cert.contract_id.tax_percent), ('price_include', '=', False)], limit=1)
                if tax:
                    line_vals['tax_ids'] = [fields.Command.set(tax.ids)]
            cert.move_id = self.env['account.move'].sudo().create({
                'move_type': 'in_invoice',
                'partner_id': cert.partner_id.id,
                'journal_id': journal.id,
                'company_id': cert.company_id.id,
                'invoice_date': cert.date,
                'ref': cert.name,
                'invoice_line_ids': [fields.Command.create(line_vals)],
            })
        can_open = self.env.user.has_group('account.group_account_invoice')
        return self.action_open_bill() if len(self) == 1 and self.move_id and can_open else True

    def action_open_bill(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'res_id': self.move_id.id,
            'view_mode': 'form',
        }

    def action_mark_paid(self):
        self._red_check_manager()
        for cert in self:
            if cert.state != 'approved':
                raise UserError(self.env._('Only approved certificates can be marked as paid.'))
        self.write({'state': 'paid', 'date_paid': fields.Date.context_today(self)})
        for cert in self:
            cert._red_post(self.env._('Payment of %s has been released.', cert._fmt(cert.net_amount)))

    def action_cancel(self):
        for cert in self:
            if cert.state in ('approved', 'paid'):
                raise UserError(self.env._('Approved certificates cannot be cancelled.'))
        self.write({'state': 'cancelled'})
        self._red_close_activities()

    def action_draft(self):
        for cert in self:
            if cert.state not in ('cancelled', 'returned'):
                raise UserError(self.env._('Only cancelled or returned certificates can be reset to draft.'))
        self.write({'state': 'draft'})

    def unlink(self):
        if any(c.state not in ('draft', 'cancelled') for c in self):
            raise UserError(self.env._('Only draft or cancelled certificates can be deleted.'))
        return super().unlink()

    def _fmt(self, amount):
        return formatLang(self.env, amount, currency_obj=self.currency_id)

    def _red_party_partners(self):
        return self.partner_id | self.project_id.consultant_partner_ids


class RedPaymentCertificateLine(models.Model):
    _name = 'red.payment.certificate.line'
    _description = 'Payment Certificate Line'
    _order = 'certificate_id, sequence, id'

    certificate_id = fields.Many2one('red.payment.certificate', required=True, ondelete='cascade', index=True)
    contract_line_id = fields.Many2one('red.contract.line', 'BOQ Item', required=True, ondelete='restrict')
    currency_id = fields.Many2one(related='certificate_id.currency_id')
    sequence = fields.Integer(related='contract_line_id.sequence', store=True)
    code = fields.Char(related='contract_line_id.code')
    name = fields.Char(related='contract_line_id.name')
    uom = fields.Char(related='contract_line_id.uom')
    contract_qty = fields.Float(related='contract_line_id.quantity', digits='Product Unit')
    unit_price = fields.Monetary(related='contract_line_id.unit_price')
    previous_qty = fields.Float(compute='_compute_quantities', digits='Product Unit')
    current_qty = fields.Float('This Period', digits='Product Unit')
    cumulative_qty = fields.Float(compute='_compute_quantities', digits='Product Unit')
    cumulative_percent = fields.Float('Cumulative (%)', compute='_compute_quantities')
    current_amount = fields.Monetary(compute='_compute_current_amount', store=True)
    cumulative_amount = fields.Monetary(compute='_compute_quantities')

    _line_uniq = models.Constraint('UNIQUE(certificate_id, contract_line_id)',
                                   'A BOQ item can only appear once on a certificate.')

    @api.depends('current_qty', 'contract_line_id.unit_price')
    def _compute_current_amount(self):
        for line in self:
            line.current_amount = line.current_qty * line.contract_line_id.unit_price

    @api.depends('current_qty', 'contract_line_id', 'certificate_id.state')
    def _compute_quantities(self):
        for line in self:
            cert_id = line.certificate_id._origin.id
            domain = [('contract_line_id', '=', line.contract_line_id.id),
                      ('certificate_id.state', 'in', ('reviewed', 'approved', 'paid'))]
            if cert_id:
                domain += [('certificate_id', '<', cert_id)]
            previous = sum(self.search(domain).mapped('current_qty')) if line.contract_line_id else 0.0
            line.previous_qty = previous
            line.cumulative_qty = previous + line.current_qty
            line.cumulative_percent = line.cumulative_qty * 100.0 / line.contract_qty if line.contract_qty else 0.0
            line.cumulative_amount = line.cumulative_qty * line.unit_price

    @api.constrains('current_qty')
    def _check_current_qty(self):
        for line in self:
            if line.current_qty < 0:
                raise ValidationError(self.env._('Quantities cannot be negative.'))
