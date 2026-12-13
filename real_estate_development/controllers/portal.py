import base64
import re
from datetime import datetime

import pytz

from odoo import fields, http
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.http import request
from odoo.tools import plaintext2html

from odoo.addons.portal.controllers.portal import CustomerPortal

FLASH_KEY = 'red_portal_flash'
MAX_FILE_SIZE = 25 * 1024 * 1024

KINDS = {
    'certificate': 'red.payment.certificate',
    'variation': 'red.variation.order',
    'daily': 'red.daily.report',
    'ir': 'red.inspection.request',
    'submittal': 'red.submittal',
    'ncr': 'red.ncr',
}
MODEL_KIND = {model: kind for kind, model in KINDS.items()}

# What each party may create from its portal
CREATE_RIGHTS = {
    'contractor': ('daily', 'ir', 'submittal', 'variation', 'certificate'),
    'consultant': ('ncr',),
}

# kind -> role -> [(key, method, allowed states, comment field or None, comment required, style)]
ACTIONS = {
    'certificate': {
        'contractor': [('submit', 'action_submit', ('draft', 'returned'), 'note', False, 'primary')],
        'consultant': [('certify', 'action_consultant_approve', ('submitted',), 'consultant_comment', False, 'success'),
                       ('return', 'action_return', ('submitted',), 'consultant_comment', True, 'warning')],
    },
    'variation': {
        'contractor': [('submit', 'action_submit', ('draft',), None, False, 'primary')],
        'consultant': [('recommend', 'action_consultant_review', ('submitted',), 'consultant_comment', False, 'success'),
                       ('reject', 'action_reject', ('submitted',), 'consultant_comment', True, 'danger')],
    },
    'daily': {
        'contractor': [('submit', 'action_submit', ('draft',), None, False, 'primary')],
        'consultant': [('review', 'action_review', ('submitted',), 'consultant_comment', False, 'success')],
    },
    'ir': {
        'contractor': [('submit', 'action_submit', ('draft',), None, False, 'primary'),
                       ('resubmit', 'action_resubmit', ('rejected',), None, False, 'primary')],
        'consultant': [('approve', 'action_approve', ('submitted',), 'consultant_comment', False, 'success'),
                       ('approve_comments', 'action_approve_comments', ('submitted',), 'consultant_comment', True,
                        'info'),
                       ('reject', 'action_reject', ('submitted',), 'consultant_comment', True, 'danger')],
    },
    'submittal': {
        'contractor': [('submit', 'action_submit', ('draft',), None, False, 'primary'),
                       ('resubmit', 'action_resubmit', ('revise', 'rejected'), None, False, 'primary')],
        'consultant': [('code_a', 'action_code_a', ('submitted',), 'consultant_comment', False, 'success'),
                       ('code_b', 'action_code_b', ('submitted',), 'consultant_comment', True, 'info'),
                       ('code_c', 'action_code_c', ('submitted',), 'consultant_comment', True, 'warning'),
                       ('code_d', 'action_code_d', ('submitted',), 'consultant_comment', True, 'danger')],
    },
    'ncr': {
        'contractor': [('respond', 'action_respond', ('open',), 'corrective_action', True, 'primary')],
        'consultant': [('close', 'action_close', ('open', 'responded'), 'consultant_comment', False, 'success'),
                       ('reopen', 'action_reopen', ('responded',), 'consultant_comment', True, 'warning')],
    },
}

TONES = {
    'draft': 'secondary', 'submitted': 'info', 'reviewed': 'primary', 'approved': 'success',
    'approved_comments': 'success', 'approved_noted': 'success', 'paid': 'success', 'returned': 'warning',
    'revise': 'warning', 'rejected': 'danger', 'cancelled': 'secondary', 'open': 'danger',
    'responded': 'info', 'closed': 'success', 'active': 'success', 'completed': 'secondary',
}

# Main workflow shown as a stepper; off-flow states are drawn on one of its steps
STEPS = {
    'certificate': ['draft', 'submitted', 'reviewed', 'approved', 'paid'],
    'variation': ['draft', 'submitted', 'reviewed', 'approved'],
    'daily': ['draft', 'submitted', 'reviewed'],
    'ir': ['draft', 'submitted', 'approved'],
    'submittal': ['draft', 'submitted', 'approved'],
    'ncr': ['open', 'responded', 'closed'],
}
OFF_FLOW = {
    'returned': ('submitted', 'warning'), 'revise': ('submitted', 'warning'), 'rejected': ('submitted', 'danger'),
    'approved_comments': ('approved', 'success'), 'approved_noted': ('approved', 'success'),
}

# Fields shown on the detail page of each kind
DETAIL_FIELDS = {
    'certificate': ['contract_id', 'date', 'period_start', 'period_end', 'note', 'consultant_comment'],
    'variation': ['contract_id', 'date', 'origin', 'reason', 'amount', 'extension_days', 'description',
                  'consultant_comment'],
    'daily': ['date', 'weather', 'temperature', 'manpower', 'engineers', 'safety_incidents', 'work_done',
              'work_planned', 'equipment', 'issues', 'consultant_comment'],
    'ir': ['discipline', 'location', 'requested_datetime', 'inspection_datetime', 'revision', 'description',
           'consultant_comment'],
    'submittal': ['submittal_type', 'discipline', 'revision', 'date_submitted', 'due_date', 'date_reviewed',
                  'description', 'consultant_comment'],
    'ncr': ['date', 'severity', 'discipline', 'location', 'due_date', 'issued_by_id', 'description',
            'corrective_action', 'consultant_comment', 'date_closed'],
}


class RedPortal(CustomerPortal):

    # ------------------------------------------------------------------
    # Scope: which projects the logged-in party works on, and as what
    # ------------------------------------------------------------------
    def _red_partner(self):
        return request.env.user.partner_id.commercial_partner_id

    def _red_contracts(self):
        return request.env['red.contract'].sudo().search([
            ('partner_id', 'child_of', self._red_partner().id),
            ('contract_type', 'in', ('contractor', 'consultant')),
            ('state', 'in', ('active', 'completed')),
        ])

    def _red_scope(self):
        """{project: role} where role is 'consultant' (supervises everyone) or 'contractor' (own documents)."""
        scope = {}
        for contract in self._red_contracts():
            if contract.contract_type == 'consultant' or contract.project_id not in scope:
                scope[contract.project_id] = contract.contract_type
        return scope

    def _red_project_role(self, project):
        return self._red_scope().get(project.sudo())

    def _red_record_role(self, record):
        role = self._red_project_role(record.project_id)
        if role == 'consultant':
            return role
        if role == 'contractor' and record.partner_id.commercial_partner_id == self._red_partner():
            return role
        return None

    def _red_domain(self, project, role):
        domain = [('project_id', '=', project.id)]
        if role == 'contractor':
            domain.append(('partner_id', 'child_of', self._red_partner().id))
        return domain

    def _red_actions(self, kind, record, role):
        return [{'key': key, 'label': self._red_action_label(kind, key), 'style': style,
                 'comment_field': comment_field, 'needs_comment': required}
                for key, _method, states, comment_field, required, style in ACTIONS[kind].get(role, [])
                if record.state in states]

    def _red_action_label(self, kind, key):
        _ = request.env._
        labels = {
            'submit': _('Submit'), 'resubmit': _('Resubmit'), 'certify': _('Certify'),
            'return': _('Return for Correction'), 'recommend': _('Recommend Approval'), 'reject': _('Reject'),
            'review': _('Mark Reviewed'), 'approve': _('Approve'), 'approve_comments': _('Approve with Comments'),
            'code_a': _('A - Approved'), 'code_b': _('B - Approved as Noted'), 'code_c': _('C - Revise & Resubmit'),
            'code_d': _('D - Rejected'), 'respond': _('Submit Corrective Action'), 'close': _('Close NCR'),
            'reopen': _('Reject Corrective Action'),
        }
        return labels.get(key, key)

    def _red_steps(self, kind, record):
        labels = dict(record._fields['state']._description_selection(request.env))
        flow = STEPS[kind]
        state, tone = record.state, 'primary'
        if state in OFF_FLOW:
            anchor, tone = OFF_FLOW[state]
            if kind == 'variation' and state == 'rejected':
                anchor = 'reviewed'
        elif state == 'cancelled':
            anchor, tone = flow[-1], 'secondary'
        else:
            anchor = state
        index = flow.index(anchor) if anchor in flow else 0
        steps = []
        for i, key in enumerate(flow):
            current = i == index
            steps.append({
                'label': labels[state] if current and state not in flow else labels[key],
                'done': i < index or (current and i == len(flow) - 1 and tone in ('primary', 'success')),
                'current': current,
                'tone': tone if current else '',
            })
        return steps

    def _red_kind_labels(self):
        _ = request.env._
        return {
            'certificate': _('Payment Certificates'), 'variation': _('Variation Orders'),
            'daily': _('Daily Reports'), 'ir': _('Inspection Requests'), 'submittal': _('Submittals'),
            'ncr': _('NCRs'),
        }

    def _red_kind_icons(self):
        return {'certificate': 'fa-file-text-o', 'variation': 'fa-random', 'daily': 'fa-calendar-check-o',
                'ir': 'fa-search', 'submittal': 'fa-files-o', 'ncr': 'fa-exclamation-triangle'}

    def _red_inbox(self, scope):
        """Documents waiting for the logged-in party, newest first."""
        env = request.env
        result = []
        partner = self._red_partner()
        consultant_projects = [p.id for p, r in scope.items() if r == 'consultant']
        contractor_projects = [p.id for p, r in scope.items() if r == 'contractor']
        if consultant_projects:
            wanted = [
                ('certificate', [('state', '=', 'submitted')]),
                ('variation', [('state', '=', 'submitted')]),
                ('ir', [('state', '=', 'submitted')]),
                ('submittal', [('state', '=', 'submitted')]),
                ('daily', [('state', '=', 'submitted')]),
                ('ncr', [('state', '=', 'responded')]),
            ]
            for kind, domain in wanted:
                for rec in env[KINDS[kind]].sudo().search(
                        domain + [('project_id', 'in', consultant_projects)], limit=50):
                    result.append((kind, rec, 'consultant'))
        if contractor_projects:
            own = [('project_id', 'in', contractor_projects), ('partner_id', 'child_of', partner.id)]
            for kind, domain in [
                ('certificate', [('state', 'in', ('draft', 'returned'))]),
                ('variation', [('state', '=', 'draft')]),
                ('ir', [('state', '=', 'rejected')]),
                ('submittal', [('state', 'in', ('revise', 'rejected'))]),
                ('ncr', [('state', '=', 'open')]),
            ]:
                for rec in env[KINDS[kind]].sudo().search(domain + own, limit=50):
                    result.append((kind, rec, 'contractor'))
        result.sort(key=lambda r: r[1].write_date, reverse=True)
        return result

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _red_flash(self, message, level='success'):
        request.session[FLASH_KEY] = {'message': message, 'level': level}

    def _red_selection(self, model, field):
        return request.env[model]._fields[field]._description_selection(request.env)

    def _red_sel_value(self, model, field, value):
        keys = [k for k, _l in request.env[model]._fields[field].selection]
        return value if value in keys else keys[0]

    def _red_int(self, value, default=0):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def _red_float(self, value, default=0.0):
        try:
            return float(str(value).replace(',', '')) if value not in (None, '') else default
        except (TypeError, ValueError):
            return default

    def _red_date(self, value):
        try:
            return fields.Date.to_date(value) if value else False
        except ValueError:
            return False

    def _red_datetime(self, value):
        """datetime-local input (user's time zone) -> naive UTC datetime."""
        if not value:
            return fields.Datetime.now()
        try:
            local = datetime.strptime(value[:16], '%Y-%m-%dT%H:%M')
        except ValueError:
            return fields.Datetime.now()
        tz = pytz.timezone(request.env.user.tz or 'Asia/Riyadh')
        return tz.localize(local).astimezone(pytz.utc).replace(tzinfo=None)

    def _red_save_files(self, record, files):
        attachments = request.env['ir.attachment'].sudo()
        for upload in files:
            if not upload or not upload.filename:
                continue
            content = upload.read()
            if not content:
                continue
            if len(content) > MAX_FILE_SIZE:
                raise UserError(request.env._('"%s" is larger than 25 MB.', upload.filename))
            attachments |= attachments.create({
                'name': upload.filename,
                'datas': base64.b64encode(content),
                'res_model': record._name,
                'res_id': record.id,
                'mimetype': upload.mimetype,
            })
        return attachments

    def _red_messages(self, record):
        return record.sudo().message_ids.filtered(
            lambda m: m.message_type == 'comment' and not m.subtype_id.internal
            and not m.is_internal).sorted('id')

    def _red_values(self, **values):
        base = self._prepare_portal_layout_values()
        base.update({
            'red_flash': request.session.pop(FLASH_KEY, None),
            'red_tone': lambda state: TONES.get(state, 'secondary'),
            'red_kind_labels': self._red_kind_labels(),
            'red_kind_icons': self._red_kind_icons(),
            'red_display': self._red_display,
            'red_label': lambda rec, fname: rec._fields[fname]._description_string(request.env),
            'red_state_label': lambda rec: dict(
                rec._fields['state']._description_selection(request.env)).get(rec.state),
        })
        base.update(values)
        return base

    def _red_display(self, record, fname):
        field = record._fields[fname]
        converter = request.env.get(f'ir.qweb.field.{field.type}', request.env['ir.qweb.field'])
        if field.type == 'datetime':
            converter = request.env['ir.qweb.field.datetime']
        return converter.record_to_html(record, fname, {})

    def _red_redirect_record(self, kind, record):
        return request.redirect(f'/my/red/{kind}/{record.id}')

    # ------------------------------------------------------------------
    # Portal home counter
    # ------------------------------------------------------------------
    def _prepare_home_portal_values(self, counters):
        values = super()._prepare_home_portal_values(counters)
        if 'red_action_count' in counters:
            scope = self._red_scope()
            values['red_action_count'] = len(self._red_inbox(scope)) if scope else 0
        return values

    # ------------------------------------------------------------------
    # Pages
    # ------------------------------------------------------------------
    @http.route('/my/red', type='http', auth='user', website=True)
    def red_home(self, **kwargs):
        scope = self._red_scope()
        inbox = self._red_inbox(scope)
        projects = sorted(scope, key=lambda p: (p.state in ('closed', 'cancelled'), p.sequence, -p.id))
        roles = set(scope.values())
        stats = {}
        for project in projects:
            role = scope[project]
            domain = self._red_domain(project, role)
            stats[project.id] = {
                'ncr': request.env['red.ncr'].sudo().search_count(domain + [('state', 'in', ('open', 'responded'))]),
                'pending': len([i for i in inbox if i[1].project_id == project]),
            }
        values = self._red_values(
            page_name='red',
            scope=scope,
            projects=projects,
            roles=roles,
            inbox=inbox[:12],
            inbox_count=len(inbox),
            stats=stats,
            partner=self._red_partner(),
            registration=self._red_registration(),
        )
        return request.render('real_estate_development.portal_red_home', values)

    @http.route('/my/red/project/<int:project_id>', type='http', auth='user', website=True)
    def red_project(self, project_id, tab='overview', **kwargs):
        project = request.env['red.project'].sudo().browse(project_id).exists()
        role = project and self._red_project_role(project)
        if not role:
            return request.not_found()
        domain = self._red_domain(project, role)
        documents = {kind: request.env[model].sudo().search(domain, limit=200) for kind, model in KINDS.items()}
        contracts = project.contract_ids.filtered(lambda c: c.state in ('active', 'completed'))
        if role == 'contractor':
            contracts = contracts.filtered(lambda c: c.partner_id.commercial_partner_id == self._red_partner())
        values = self._red_values(
            page_name='red_project',
            project=project,
            role=role,
            tab=tab if tab in KINDS or tab == 'overview' else 'overview',
            documents=documents,
            contracts=contracts,
            my_contracts=contracts.filtered(lambda c: c.state == 'active' and c.contract_type == 'contractor'),
            can_create=CREATE_RIGHTS.get(role, ()),
            status_label=dict(project._fields['schedule_status']._description_selection(request.env)).get(
                project.schedule_status),
        )
        return request.render('real_estate_development.portal_red_project', values)

    @http.route('/my/red/<string:kind>/<int:record_id>', type='http', auth='user', website=True)
    def red_record(self, kind, record_id, **kwargs):
        if kind not in KINDS:
            return request.not_found()
        record = request.env[KINDS[kind]].sudo().browse(record_id).exists()
        role = record and self._red_record_role(record)
        if not role:
            return request.not_found()
        values = self._red_values(
            page_name='red_record',
            kind=kind,
            record=record,
            project=record.project_id,
            role=role,
            actions=self._red_actions(kind, record, role),
            steps=self._red_steps(kind, record),
            detail_fields=[f for f in DETAIL_FIELDS[kind] if record[f] or f == 'consultant_comment'],
            attachments=record.env['ir.attachment'].sudo().search(
                [('res_model', '=', record._name), ('res_id', '=', record.id)], order='id'),
            messages=self._red_messages(record),
            can_edit_lines=kind == 'certificate' and role == 'contractor' and record.state in ('draft', 'returned'),
        )
        return request.render('real_estate_development.portal_red_record', values)

    # ------------------------------------------------------------------
    # Creating documents
    # ------------------------------------------------------------------
    @http.route('/my/red/<string:kind>/new', type='http', auth='user', website=True, methods=['GET'])
    def red_new(self, kind, project_id=None, contract_id=None, **kwargs):
        if kind not in KINDS:
            return request.not_found()
        project = request.env['red.project'].sudo().browse(self._red_int(project_id)).exists()
        role = project and self._red_project_role(project)
        if not role or kind not in CREATE_RIGHTS.get(role, ()):
            return request.not_found()
        partner = self._red_partner()
        contracts = project.contract_ids.filtered(
            lambda c: c.state == 'active' and c.contract_type == 'contractor'
            and c.partner_id.commercial_partner_id == partner)
        contract = contracts.filtered(lambda c: c.id == self._red_int(contract_id))[:1] or contracts[:1]
        if kind in ('certificate', 'variation') and not contract:
            self._red_flash(request.env._('You have no active contract on this project.'), 'warning')
            return request.redirect(f'/my/red/project/{project.id}')
        values = self._red_values(
            page_name='red_new',
            kind=kind,
            project=project,
            role=role,
            contracts=contracts,
            contract=contract,
            boq=self._red_boq_rows(contract) if kind == 'certificate' else [],
            contractors=project.contractor_partner_ids,
            sel=self._red_selection,
            today=fields.Date.context_today(request.env.user),
            now_local=fields.Datetime.context_timestamp(request.env.user, fields.Datetime.now()).strftime(
                '%Y-%m-%dT%H:%M'),
        )
        return request.render('real_estate_development.portal_red_new', values)

    def _red_boq_rows(self, contract, certificate=None):
        """BOQ items with previous quantities, for the contractor's certificate form."""
        CertLine = request.env['red.payment.certificate.line'].sudo()
        current = {l.contract_line_id.id: l.current_qty for l in certificate.line_ids} if certificate else {}
        rows = []
        for line in contract.line_ids:
            domain = [('contract_line_id', '=', line.id),
                      ('certificate_id.state', 'in', ('reviewed', 'approved', 'paid'))]
            if certificate:
                domain.append(('certificate_id', '<', certificate.id))
            previous = sum(CertLine.search(domain).mapped('current_qty'))
            rows.append({'line': line, 'previous': previous, 'current': current.get(line.id, 0.0),
                         'remaining': max(0.0, line.quantity - previous)})
        return rows

    @http.route('/my/red/<string:kind>/new', type='http', auth='user', website=True, methods=['POST'])
    def red_create(self, kind, project_id=None, **post):
        if kind not in KINDS:
            return request.not_found()
        project = request.env['red.project'].sudo().browse(self._red_int(project_id)).exists()
        role = project and self._red_project_role(project)
        if not role or kind not in CREATE_RIGHTS.get(role, ()):
            return request.not_found()
        partner = self._red_partner()
        Model = request.env[KINDS[kind]].sudo()
        files = request.httprequest.files.getlist('attachments')
        submit_now = kind != 'certificate' or post.get('submit_now') == '1'
        try:
            vals = self._red_create_vals(kind, project, partner, post)
            if vals is None:
                return request.not_found()
            record = Model.create(vals)
            attachments = self._red_save_files(record, files)
            if attachments:
                record.message_post(body=request.env._('Files attached.'), attachment_ids=attachments.ids,
                                    message_type='comment', subtype_xmlid='mail.mt_comment',
                                    author_id=request.env.user.partner_id.id)
        except (UserError, ValidationError) as e:
            self._red_flash(e.args[0], 'danger')
            return request.redirect(request.httprequest.referrer or f'/my/red/project/{project.id}')
        if submit_now and kind != 'ncr':
            try:
                record.action_submit()
                self._red_flash(request.env._('%s has been submitted.', record.name))
            except (UserError, ValidationError) as e:
                self._red_flash(e.args[0], 'danger')
        else:
            self._red_flash(request.env._('%s has been saved.', record.name))
        return self._red_redirect_record(kind, record)

    def _red_create_vals(self, kind, project, partner, post):
        get = post.get
        if kind in ('certificate', 'variation'):
            contract = request.env['red.contract'].sudo().browse(self._red_int(get('contract_id'))).exists()
            if not contract or contract.project_id != project or contract.state != 'active' \
                    or contract.contract_type != 'contractor' \
                    or contract.partner_id.commercial_partner_id != partner:
                return None
            if kind == 'certificate':
                lines = []
                for line in contract.line_ids:
                    qty = self._red_float(get(f'qty_{line.id}'))
                    if qty:
                        lines.append(fields.Command.create({'contract_line_id': line.id, 'current_qty': qty}))
                if not lines:
                    raise UserError(request.env._('Enter the quantities done this period.'))
                return {'contract_id': contract.id, 'line_ids': lines,
                        'period_start': self._red_date(get('period_start')),
                        'period_end': self._red_date(get('period_end')), 'note': get('note') or False}
            return {
                'contract_id': contract.id, 'title': (get('title') or '').strip() or '-',
                'origin': 'contractor',
                'reason': self._red_sel_value('red.variation.order', 'reason', get('reason')),
                'description': get('description') or '-',
                'amount': self._red_float(get('amount')),
                'extension_days': self._red_int(get('extension_days')),
            }
        base = {'project_id': project.id}
        if kind == 'daily':
            return base | {
                'partner_id': partner.id,
                'date': self._red_date(get('date')) or fields.Date.context_today(request.env.user),
                'weather': self._red_sel_value('red.daily.report', 'weather', get('weather')),
                'temperature': self._red_int(get('temperature')),
                'manpower': self._red_int(get('manpower')),
                'engineers': self._red_int(get('engineers')),
                'safety_incidents': self._red_int(get('safety_incidents')),
                'work_done': get('work_done') or '-',
                'work_planned': get('work_planned') or False,
                'equipment': get('equipment') or False,
                'issues': get('issues') or False,
            }
        if kind == 'ir':
            return base | {
                'partner_id': partner.id,
                'discipline': self._red_sel_value('red.inspection.request', 'discipline', get('discipline')),
                'location': get('location') or '-',
                'description': get('description') or '-',
                'requested_datetime': self._red_datetime(get('requested_datetime')),
            }
        if kind == 'submittal':
            return base | {
                'partner_id': partner.id,
                'title': (get('title') or '').strip() or '-',
                'submittal_type': self._red_sel_value('red.submittal', 'submittal_type', get('submittal_type')),
                'discipline': self._red_sel_value('red.submittal', 'discipline', get('discipline')),
                'description': get('description') or False,
            }
        if kind == 'ncr':
            contractor = project.contractor_partner_ids.filtered(lambda p: p.id == self._red_int(get('partner_id')))
            if not contractor:
                raise UserError(request.env._('Choose the contractor concerned.'))
            return base | {
                'partner_id': contractor.id,
                'title': (get('title') or '').strip() or '-',
                'severity': self._red_sel_value('red.ncr', 'severity', get('severity')),
                'discipline': self._red_sel_value('red.ncr', 'discipline', get('discipline')),
                'location': get('location') or False,
                'description': get('description') or '-',
                'due_date': self._red_date(get('due_date')),
            }
        return None

    @http.route('/my/red/certificate/<int:record_id>/edit', type='http', auth='user', website=True,
                methods=['GET', 'POST'])
    def red_certificate_edit(self, record_id, **post):
        cert = request.env['red.payment.certificate'].sudo().browse(record_id).exists()
        if not cert or self._red_record_role(cert) != 'contractor':
            return request.not_found()
        if cert.state not in ('draft', 'returned'):
            return self._red_redirect_record('certificate', cert)
        if request.httprequest.method == 'GET':
            values = self._red_values(
                page_name='red_new', kind='certificate', project=cert.project_id, role='contractor',
                contracts=cert.contract_id, contract=cert.contract_id, certificate=cert,
                boq=self._red_boq_rows(cert.contract_id, cert), sel=self._red_selection,
                today=fields.Date.context_today(request.env.user), now_local='')
            return request.render('real_estate_development.portal_red_new', values)
        try:
            commands = []
            existing = {l.contract_line_id.id: l for l in cert.line_ids}
            for line in cert.contract_id.line_ids:
                qty = self._red_float(post.get(f'qty_{line.id}'))
                if line.id in existing:
                    commands.append(fields.Command.update(existing[line.id].id, {'current_qty': qty}))
                elif qty:
                    commands.append(fields.Command.create({'contract_line_id': line.id, 'current_qty': qty}))
            cert.write({'line_ids': commands, 'note': post.get('note') or False,
                        'period_start': self._red_date(post.get('period_start')),
                        'period_end': self._red_date(post.get('period_end'))})
            if post.get('submit_now') == '1':
                cert.action_submit()
                self._red_flash(request.env._('%s has been submitted.', cert.name))
            else:
                self._red_flash(request.env._('%s has been saved.', cert.name))
        except (UserError, ValidationError) as e:
            self._red_flash(e.args[0], 'danger')
        return self._red_redirect_record('certificate', cert)

    # ------------------------------------------------------------------
    # Workflow actions, discussion and files
    # ------------------------------------------------------------------
    @http.route('/my/red/<string:kind>/<int:record_id>/do', type='http', auth='user', website=True,
                methods=['POST'])
    def red_do(self, kind, record_id, action=None, comment=None, **post):
        if kind not in KINDS:
            return request.not_found()
        record = request.env[KINDS[kind]].sudo().browse(record_id).exists()
        role = record and self._red_record_role(record)
        if not role:
            return request.not_found()
        spec = next((a for a in ACTIONS[kind].get(role, []) if a[0] == action), None)
        if not spec or record.state not in spec[2]:
            self._red_flash(request.env._('This action is not available anymore.'), 'warning')
            return self._red_redirect_record(kind, record)
        _key, method, _states, comment_field, required, _style = spec
        comment = (comment or '').strip()
        if required and not comment:
            self._red_flash(request.env._('Please write a comment for this action.'), 'warning')
            return self._red_redirect_record(kind, record)
        try:
            files = request.httprequest.files.getlist('attachments')
            attachments = self._red_save_files(record, files)
            if comment_field and comment:
                record.write({comment_field: comment})
            elif comment or attachments:
                record.message_post(body=plaintext2html(comment) if comment else '',
                                    attachment_ids=attachments.ids, message_type='comment',
                                    subtype_xmlid='mail.mt_comment', author_id=request.env.user.partner_id.id)
                attachments = attachments.browse()
            if attachments:
                record.message_post(body=request.env._('Files attached.'), attachment_ids=attachments.ids,
                                    message_type='comment', subtype_xmlid='mail.mt_comment',
                                    author_id=request.env.user.partner_id.id)
            getattr(record, method)()
            self._red_flash(request.env._('Done: %s', self._red_action_label(kind, action)))
        except (UserError, ValidationError, AccessError) as e:
            self._red_flash(e.args[0], 'danger')
        return self._red_redirect_record(kind, record)

    @http.route('/my/red/<string:kind>/<int:record_id>/comment', type='http', auth='user', website=True,
                methods=['POST'])
    def red_comment(self, kind, record_id, message=None, **post):
        if kind not in KINDS:
            return request.not_found()
        record = request.env[KINDS[kind]].sudo().browse(record_id).exists()
        if not record or not self._red_record_role(record):
            return request.not_found()
        message = (message or '').strip()
        try:
            attachments = self._red_save_files(record, request.httprequest.files.getlist('attachments'))
            if message or attachments:
                record.message_post(body=plaintext2html(message) if message else '',
                                    attachment_ids=attachments.ids, message_type='comment',
                                    subtype_xmlid='mail.mt_comment', author_id=request.env.user.partner_id.id)
        except UserError as e:
            self._red_flash(e.args[0], 'danger')
        return request.redirect(f'/my/red/{kind}/{record.id}#red-discussion')

    @http.route('/my/red/file/<int:attachment_id>', type='http', auth='user', website=True)
    def red_file(self, attachment_id, download=None, **kwargs):
        attachment = request.env['ir.attachment'].sudo().browse(attachment_id).exists()
        if not attachment or attachment.res_model not in MODEL_KIND or not attachment.res_id:
            return request.not_found()
        record = request.env[attachment.res_model].sudo().browse(attachment.res_id).exists()
        if not record or not self._red_record_role(record):
            return request.not_found()
        stream = request.env['ir.binary']._get_stream_from(attachment)
        return stream.get_response(as_attachment=bool(download))

    @http.route('/my/red/project/<int:project_id>/cover', type='http', auth='user', website=True)
    def red_project_cover(self, project_id, **kwargs):
        project = request.env['red.project'].sudo().browse(project_id).exists()
        if not project or not self._red_project_role(project) or not project.image_512:
            return request.not_found()
        stream = request.env['ir.binary']._get_image_stream_from(project, 'image_512')
        return stream.get_response()

    @http.route('/my/red/certificate/<int:record_id>/pdf', type='http', auth='user', website=True)
    def red_certificate_pdf(self, record_id, **kwargs):
        cert = request.env['red.payment.certificate'].sudo().browse(record_id).exists()
        if not cert or not self._red_record_role(cert):
            return request.not_found()
        pdf, _type = request.env['ir.actions.report'].sudo()._render_qweb_pdf(
            'real_estate_development.action_report_red_certificate', cert.ids)
        return request.make_response(pdf, headers=[
            ('Content-Type', 'application/pdf'),
            ('Content-Disposition', f'inline; filename="{cert.name}.pdf"'),
        ])

    # ------------------------------------------------------------------
    # Unified entry page: one address for management, contractors and consultants
    # ------------------------------------------------------------------
    def _red_hub_access(self):
        user = request.env.user
        if user._is_public():
            return {'logged': False, 'management': False, 'contractor': False, 'consultant': False}
        roles = set(self._red_scope().values())
        return {
            'logged': True,
            'management': not user.share and user.has_group('real_estate_development.group_red_user'),
            'contractor': 'contractor' in roles,
            'consultant': 'consultant' in roles,
        }

    @http.route('/red', type='http', auth='public', website=True, sitemap=True)
    def red_hub(self, denied=None, **kwargs):
        _ = request.env._
        values = {
            'access': self._red_hub_access(),
            'denied': denied if denied in ('management', 'contractor', 'consultant') else None,
            'user': request.env.user,
            'registration': self._red_registration(),
            'hub_items': {
                'management': [_('Dashboard: progress, budget and payments'),
                               _('Approve payment certificates and variation orders'),
                               _('Contracts, units, sales and risks')],
                'contractor': [_('Daily reports with site photos'),
                               _('Inspection requests and submittals'),
                               _('Payment certificates and variation requests')],
                'consultant': [_('Certify payment certificates'),
                               _('Answer inspections and code submittals'),
                               _('Issue and close NCRs')],
            },
        }
        return request.render('real_estate_development.red_hub', values)

    @http.route('/red/go/<string:role>', type='http', auth='public', website=True, sitemap=False)
    def red_hub_go(self, role, **kwargs):
        if role not in ('management', 'contractor', 'consultant'):
            return request.not_found()
        if request.env.user._is_public():
            return request.redirect(f'/web/login?redirect=/red/go/{role}')
        if not self._red_hub_access()[role]:
            return request.redirect(f'/red?denied={role}')
        if role == 'management':
            return request.redirect('/odoo/action-real_estate_development.action_red_dashboard', local=True)
        return request.redirect('/my/red')

    # ------------------------------------------------------------------
    # Self-registration of contractors and consultants
    # ------------------------------------------------------------------
    REGISTER_FIELDS = ('party_type', 'company_name', 'cr_number', 'vat', 'city', 'specialty', 'classification',
                       'years_experience', 'website', 'contact_name', 'contact_position', 'phone', 'email', 'note')

    def _red_registration(self):
        user = request.env.user
        if user._is_public():
            return request.env['red.registration']
        return request.env['red.registration'].sudo().search(
            [('user_id', '=', user.id)], order='id desc', limit=1)

    @http.route('/red/register', type='http', auth='public', website=True, sitemap=True, methods=['GET', 'POST'])
    def red_register(self, **post):
        if not request.env.user._is_public():
            return request.redirect('/my/red')
        errors = []
        if request.httprequest.method == 'POST':
            errors = self._red_register_check(post)
            if not errors:
                try:
                    return self._red_register_create(post)
                except (UserError, ValidationError) as e:
                    request.env.cr.rollback()
                    errors = [e.args[0]]
        values = {
            'post': post if request.httprequest.method == 'POST' else {'party_type': post.get('type')},
            'errors': errors,
        }
        return request.render('real_estate_development.red_register', values)

    def _red_register_check(self, post):
        _ = request.env._
        errors = []
        if post.get('hp_website'):  # honeypot filled by bots
            errors.append(_('Your request could not be sent.'))
        if post.get('party_type') not in ('contractor', 'consultant'):
            errors.append(_('Choose whether you register as a contractor or as a consultant.'))
        for field, label in (('company_name', _('Company name')), ('cr_number', _('Commercial registration')),
                             ('contact_name', _('Contact person')), ('phone', _('Mobile')),
                             ('email', _('E-mail'))):
            if not (post.get(field) or '').strip():
                errors.append(_('%s is required.', label))
        email = (post.get('email') or '').strip().lower()
        if email and not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
            errors.append(_('The e-mail address is not valid.'))
        elif email and request.env['res.users'].sudo().with_context(active_test=False).search_count(
                [('login', '=ilike', email)]):
            errors.append(_('An account already exists with this e-mail. Log in instead.'))
        password = post.get('password') or ''
        if len(password) < 8:
            errors.append(_('The password must have at least 8 characters.'))
        elif password != post.get('password_confirm'):
            errors.append(_('The two passwords do not match.'))
        cr_number = (post.get('cr_number') or '').strip()
        if cr_number and request.env['red.registration'].sudo().search_count(
                [('cr_number', '=', cr_number), ('state', '!=', 'rejected')]):
            errors.append(_('This commercial registration is already registered.'))
        if not post.get('accept'):
            errors.append(_('Please confirm that the information is correct.'))
        return errors

    def _red_register_create(self, post):
        env = request.env
        clean = {f: (post.get(f) or '').strip() for f in self.REGISTER_FIELDS}
        email = clean['email'].lower()
        company = env['res.partner'].sudo().create({
            'name': clean['company_name'],
            'is_company': True,
            'company_registry': clean['cr_number'] or False,
            'city': clean['city'] or False,
            'phone': clean['phone'],
            'email': email,
            'website': clean['website'] or False,
            'red_party_type': clean['party_type'],
            'red_registration_state': 'pending',
        })
        contact = env['res.partner'].sudo().create({
            'name': clean['contact_name'],
            'parent_id': company.id,
            'function': clean['contact_position'] or False,
            'phone': clean['phone'],
            'email': email,
        })
        user = env['res.users'].sudo().with_context(no_reset_password=True).create({
            'name': clean['contact_name'],
            'login': email,
            'email': email,
            'password': post['password'],
            'partner_id': contact.id,
            'lang': request.lang.code,
            'group_ids': [fields.Command.set([env.ref('base.group_portal').id])],
        })
        registration = env['red.registration'].sudo().create({
            'party_type': clean['party_type'],
            'company_name': clean['company_name'],
            'cr_number': clean['cr_number'] or False,
            'vat': clean['vat'] or False,
            'city': clean['city'] or False,
            'specialty': clean['specialty'] or False,
            'classification': clean['classification'] or False,
            'years_experience': self._red_int(clean['years_experience']),
            'website': clean['website'] or False,
            'contact_name': clean['contact_name'],
            'contact_position': clean['contact_position'] or False,
            'phone': clean['phone'],
            'email': email,
            'note': clean['note'] or False,
            'partner_id': company.id,
            'user_id': user.id,
        })
        registration.message_subscribe(partner_ids=contact.ids)
        attachments = self._red_save_files(registration, request.httprequest.files.getlist('documents'))
        if attachments:
            registration.message_post(body=env._('Company documents attached.'), attachment_ids=attachments.ids,
                                      message_type='comment', subtype_xmlid='mail.mt_note',
                                      author_id=contact.id)
        request.session.authenticate(env, {'login': email, 'password': post['password'], 'type': 'password'})
        self._red_flash(env._('Your registration %s has been received. We will review it shortly.',
                              registration.name))
        return request.redirect('/my/red')
