from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError


class RedVariationOrder(models.Model):
    _name = 'red.variation.order'
    _description = 'Variation Order'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'red.party.mixin']
    _order = 'id desc'

    name = fields.Char('Reference', readonly=True, copy=False, default='New')
    title = fields.Char(required=True, tracking=True)
    contract_id = fields.Many2one('red.contract', required=True, index=True, tracking=True,
                                  domain=[('state', '=', 'active'), ('contract_type', '!=', 'supplier')])
    project_id = fields.Many2one(related='contract_id.project_id', store=True, index=True)
    partner_id = fields.Many2one(related='contract_id.partner_id', store=True, index=True, string='Contractor')
    company_id = fields.Many2one(related='contract_id.company_id', store=True)
    currency_id = fields.Many2one(related='contract_id.currency_id')
    date = fields.Date(default=fields.Date.context_today, required=True)
    origin = fields.Selection([
        ('developer', 'Developer Request'),
        ('contractor', 'Contractor Proposal'),
        ('consultant', 'Consultant Instruction'),
    ], 'Raised By', default='developer', required=True)
    reason = fields.Selection([
        ('scope', 'Scope Change'),
        ('design', 'Design Change'),
        ('site', 'Unforeseen Site Condition'),
        ('authority', 'Authority Requirement'),
        ('value', 'Value Engineering'),
        ('other', 'Other'),
    ], default='scope', required=True)
    description = fields.Text(required=True)
    amount = fields.Monetary(tracking=True, help='Positive for additions, negative for omissions.')
    extension_days = fields.Integer('Time Extension (days)', tracking=True)
    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Under Consultant Review'),
        ('reviewed', 'Awaiting Management Approval'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ], default='draft', required=True, tracking=True, group_expand=True, copy=False)
    consultant_comment = fields.Text("Consultant's Recommendation", tracking=True)
    management_comment = fields.Text("Management's Comment", tracking=True)
    contract_line_id = fields.Many2one('red.contract.line', 'BOQ Line', readonly=True, copy=False)
    approved_by_id = fields.Many2one('res.users', 'Approved By', readonly=True, copy=False)
    date_approved = fields.Date(readonly=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('red.variation.order') or 'New'
        variations = super().create(vals_list)
        variations._red_subscribe_parties()
        return variations

    def action_submit(self):
        for vo in self:
            if vo.state != 'draft':
                raise UserError(self.env._('Only draft variation orders can be submitted.'))
            if not vo.amount and not vo.extension_days:
                raise UserError(self.env._('Set the amount or the time extension of %s.', vo.name))
        self.write({'state': 'submitted'})
        self._red_post(self.env._('Variation order submitted for the consultant review.'))

    def action_consultant_review(self):
        for vo in self:
            if vo.state != 'submitted':
                raise UserError(self.env._('Only submitted variation orders can be reviewed.'))
        self.write({'state': 'reviewed'})
        for vo in self:
            vo._red_post(self.env._('Recommended by the consultant: %s', vo.consultant_comment or '-'))
            vo._red_schedule_manager_activity(self.env._('Decide on variation order %s', vo.name))

    def action_approve(self):
        self._red_check_manager()
        for vo in self:
            if vo.state not in ('submitted', 'reviewed'):
                raise UserError(self.env._('Only variation orders under review can be approved.'))
            if vo.amount:
                vo.contract_line_id = self.env['red.contract.line'].create({
                    'contract_id': vo.contract_id.id,
                    'sequence': 1000,
                    'code': vo.name,
                    'name': vo.title,
                    'uom': 'LS',
                    'quantity': 1,
                    'unit_price': vo.amount,
                    'variation_id': vo.id,
                })
            if vo.extension_days and vo.contract_id.date_end:
                vo.contract_id.date_end += timedelta(days=vo.extension_days)
            vo.write({'state': 'approved', 'approved_by_id': self.env.uid,
                      'date_approved': fields.Date.context_today(self)})
            vo._red_close_activities()
            vo._red_post(self.env._('Variation order approved; the contract has been revised.'))

    def action_reject(self):
        for vo in self:
            if vo.state not in ('submitted', 'reviewed'):
                raise UserError(self.env._('Only variation orders under review can be rejected.'))
            comment = vo.consultant_comment if vo.state == 'submitted' else vo.management_comment
            if not comment:
                raise UserError(self.env._('Write the reason for the rejection in the comment.'))
            vo.state = 'rejected'
            vo._red_close_activities()
            vo._red_post(self.env._('Variation order rejected: %s', comment))

    def action_draft(self):
        self.filtered(lambda v: v.state == 'rejected').write({'state': 'draft'})

    def unlink(self):
        if any(v.state == 'approved' for v in self):
            raise UserError(self.env._('Approved variation orders cannot be deleted.'))
        return super().unlink()
