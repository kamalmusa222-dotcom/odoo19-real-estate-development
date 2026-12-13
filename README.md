# Real Estate Development Management for Odoo 19

`real_estate_development` is a module for property developers. It manages development projects from the developer's side, with three portals: **Management** (in the Odoo backend), **Contractor** and **Consultant** (on the website). It ships with a full Arabic translation and supports right-to-left layouts.

## Portals

All three portals are reached from one entry page, `/red`. Visitors who are not logged in are taken to the login page, then straight to their own portal.

| Portal | Where | Who | What they do |
|---|---|---|---|
| Management | Odoo backend (OWL dashboard) | Developer's team | Follow the portfolio, approve payment certificates, variation orders and registrations |
| Contractor | `/my/red` | Contractor companies | Daily reports with photos, inspection requests, submittals, payment certificates, variation requests, NCR answers |
| Consultant | `/my/red` | Supervising consultant | Certify certificates, answer inspections, code submittals, recommend variations, issue and close NCRs |

Roles come from **active contracts**. A portal user whose company holds a consultant contract on a project supervises every contractor on that project. A contractor sees only its own documents.

## Features

- **Dashboard** with portfolio KPIs (contracted, certified, paid, units sold), actual vs. planned progress per project, an approvals queue, monthly certified value and projects by stage.
- **Projects** with weighted phases, schedule status (on track, at risk, delayed), a units inventory with reservations and sales, and a risk register (probability × impact).
- **Contracts** for contractors, consultants and suppliers. Each has a bill of quantities, retention, advance payment and its recovery, and VAT. The contract value is revised by approved variation orders.
- **Payment certificates** with cumulative quantities per BOQ item. The flow is: contractor submits, consultant certifies, management approves, then a vendor bill is created and the certificate is marked paid. Cumulative quantities cannot exceed the contract quantities. Only one certificate per contract can be under review at a time. The certificate prints as a PDF.
- **Variation orders** with the consultant's recommendation. Approval adds a BOQ line and extends the contract end date.
- **Site supervision**:
  - daily reports
  - inspection requests, with re-inspection revisions
  - submittals with review codes A/B/C/D and resubmission
  - non-conformance reports with corrective action, close or reject
- **Self-registration** of contractors and consultants at `/red/register`:
  - The form collects company data, the commercial registration and documents, and creates a portal account.
  - Management approves or rejects the request.
  - Only approved companies can be picked on contracts.
- **Discussion and files** on every portal document. Notifications go to the contractor and the consultants who follow each document.

Models use the `red.*` prefix.

## Installation

1. Copy `real_estate_development` into your addons path.
2. Update the apps list and install **Real Estate Development**. It depends on `mail`, `portal`, `website` and `account`.
3. Give your team the *Project Engineer* or *Management* group.
4. Create a project and the contracts. Give contractors and consultants portal access with the **Portal Access** button on the contract, or let them register at `/red/register`.

A purchase journal is required to create vendor bills from payment certificates.

## Tests

```
odoo -d <test_db> -i real_estate_development --test-tags=/real_estate_development --stop-after-init
```

There are 17 tests. They cover the certificate calculations and workflow, variation orders, site documents, access rights, the portals (including isolation between contractors), the entry page and self-registration.

## License

LGPL-3
