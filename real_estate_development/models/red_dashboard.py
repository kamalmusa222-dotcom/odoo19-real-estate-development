from odoo import api, fields, models

from .red_project import months_back


class RedDashboard(models.AbstractModel):
    _name = 'red.dashboard'
    _description = 'Real Estate Development Dashboard'

    @api.model
    def get_dashboard_data(self):
        env = self.env
        Project = env['red.project']
        projects = Project.search([('state', 'not in', ('closed', 'cancelled'))])
        all_projects = Project.search([])
        Certificate = env['red.payment.certificate']
        Variation = env['red.variation.order']
        today = fields.Date.context_today(self)
        state_labels = dict(Project._fields['state']._description_selection(env))
        status_labels = dict(Project._fields['schedule_status']._description_selection(env))

        cert_waiting = Certificate.search([('state', '=', 'reviewed')], order='date_reviewed')
        vo_waiting = Variation.search([('state', '=', 'reviewed')], order='id')
        approvals = []
        for cert in cert_waiting[:6]:
            approvals.append({'model': cert._name, 'id': cert.id, 'kind': env._('Payment certificate'),
                              'icon': 'fa-file-text-o', 'name': cert.name, 'project': cert.project_id.name,
                              'partner': cert.partner_id.name, 'amount': cert.net_amount})
        for vo in vo_waiting[:6]:
            approvals.append({'model': vo._name, 'id': vo.id, 'kind': env._('Variation order'),
                              'icon': 'fa-random', 'name': vo.name, 'project': vo.project_id.name,
                              'partner': vo.partner_id.name, 'amount': vo.amount})

        registrations = env['red.registration'].search([('state', '=', 'pending')], order='id')
        type_labels = dict(env['red.registration']._fields['party_type']._description_selection(env))
        for reg in registrations[:6]:
            approvals.append({'model': reg._name, 'id': reg.id, 'kind': env._('Registration'),
                              'icon': 'fa-user-plus', 'name': reg.name, 'project': type_labels.get(reg.party_type),
                              'partner': reg.company_name, 'amount': None})

        months = months_back(today, 6)
        certified = Certificate._read_group(
            [('state', 'in', ('approved', 'paid')), ('date', '>=', months[0])],
            ['date:month'], ['gross_amount:sum'])
        by_month = {d.replace(day=1) if d else None: amount for d, amount in certified}
        monthly = [{'label': m.strftime('%b'), 'value': by_month.get(m, 0.0)} for m in months]

        stages = [{'code': code, 'label': state_labels[code],
                   'count': len(all_projects.filtered(lambda p, c=code: p.state == c))}
                  for code, _label in Project._fields['state'].selection if code != 'cancelled']

        ncrs = env['red.ncr'].search([('state', 'in', ('open', 'responded'))])
        units = env['red.unit'].search([('project_id', 'in', projects.ids)])
        sold = units.filtered(lambda u: u.state == 'sold')

        return {
            'user': env.user.name,
            'company': env.company.name,
            'currency_id': env.company.currency_id.id,
            'is_manager': env.user.has_group('real_estate_development.group_red_manager'),
            'kpis': {
                'projects': len(projects),
                'construction': len(projects.filtered(lambda p: p.state == 'construction')),
                'budget': sum(projects.mapped('budget')),
                'contracted': sum(projects.mapped('contracted_amount')),
                'certified': sum(projects.mapped('certified_amount')),
                'paid': sum(projects.mapped('paid_amount')),
                'approvals': len(cert_waiting) + len(vo_waiting) + len(registrations),
                'registrations': len(registrations),
                'consultant_queue': Certificate.search_count([('state', '=', 'submitted')])
                + env['red.inspection.request'].search_count([('state', '=', 'submitted')])
                + env['red.submittal'].search_count([('state', '=', 'submitted')]),
                'ncr_open': len(ncrs),
                'ncr_overdue': len(ncrs.filtered('is_overdue')),
                'units': len(units),
                'units_sold': len(sold),
                'sales': sum(sold.mapped('price')),
                'delayed': len(projects.filtered(lambda p: p.schedule_status in ('delayed', 'at_risk'))),
            },
            'projects': [{
                'id': p.id,
                'name': p.name,
                'code': p.code,
                'city': p.city or '',
                'state': state_labels.get(p.state),
                'status': p.schedule_status,
                'status_label': status_labels.get(p.schedule_status),
                'progress': round(p.progress, 1),
                'planned': round(p.planned_progress, 1),
                'budget': p.budget,
                'certified': p.certified_amount,
                'manager': p.manager_id.name or '',
                'has_image': bool(p.image_512),
                'ncr': p.open_ncr_count,
            } for p in projects[:12]],
            'approvals': approvals,
            'monthly': monthly,
            'stages': stages,
        }
