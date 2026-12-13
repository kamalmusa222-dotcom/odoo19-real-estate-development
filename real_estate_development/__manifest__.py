{
    'name': 'Real Estate Development',
    'summary': 'Real estate development projects with Management, Contractor and Consultant portals: '
               'contracts, BOQ, payment certificates, variation orders, site supervision',
    'description': """
Real Estate Development
=======================
Manage development projects from the developer's side and work with contractors and
consultants through dedicated portals.

Management (backend)
--------------------
* Modern OWL dashboard: portfolio KPIs, progress vs plan, approvals queue, monthly certified value
* Projects with phases (weighted progress), units inventory and sales, risk register
* Contracts with contractors, consultants and suppliers; BOQ lines, retention, advance
  payment and recovery, VAT
* Payment certificates (progress claims) with cumulative quantities, consultant review,
  management approval, vendor bill creation and payment tracking
* Variation orders with consultant recommendation; approved VOs extend the contract
  value, its BOQ and its end date
* Daily site reports, inspection requests (IR), submittals / shop drawings with
  review codes A/B/C/D, non-conformance reports (NCR)

Contractor portal (/my/red)
---------------------------
* Own projects and contracts only
* Submits daily reports with photos, inspection requests, submittals, payment
  certificates (quantity by quantity) and variation order requests
* Answers NCRs and consultant comments; discussion and files on every document

Consultant portal (/my/red)
---------------------------
* Supervises every contractor of the projects it is appointed to
* Reviews certificates, variation orders, inspection requests, submittals and daily reports
* Issues NCRs and closes them after the contractor's corrective action
    """,
    'version': '19.0.1.2.0',
    'category': 'Services/Real Estate',
    'author': 'Kamal',
    'license': 'LGPL-3',
    'depends': ['mail', 'portal', 'website', 'account'],
    'data': [
        'security/red_security.xml',
        'security/ir.model.access.csv',
        'data/ir_sequence_data.xml',
        'views/red_project_views.xml',
        'views/red_contract_views.xml',
        'views/red_certificate_views.xml',
        'views/red_variation_views.xml',
        'views/red_site_views.xml',
        'report/red_reports.xml',
        'views/red_menus.xml',
        'views/red_registration_views.xml',
        'views/portal_templates.xml',
        'views/red_hub_templates.xml',
    ],
    'demo': [
        'demo/red_demo.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'real_estate_development/static/src/dashboard/*',
        ],
        'web.assets_frontend': [
            'real_estate_development/static/src/portal/*',
        ],
    },
    'installable': True,
    'application': True,
}
