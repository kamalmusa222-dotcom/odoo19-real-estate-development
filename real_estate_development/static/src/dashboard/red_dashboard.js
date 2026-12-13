import { Component, onMounted, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { formatCurrency } from "@web/core/currency";
import { Layout } from "@web/search/layout";
import { _t } from "@web/core/l10n/translation";

export class RedDashboard extends Component {
    static template = "real_estate_development.Dashboard";
    static components = { Layout };
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ data: null, loading: false, filter: "all" });
        onWillStart(() => this.load());
        onMounted(() => {
            this.timer = setInterval(() => this.load(), 120000);
        });
        onWillUnmount(() => clearInterval(this.timer));
    }

    async load() {
        this.state.loading = true;
        try {
            this.state.data = await this.orm.call("red.dashboard", "get_dashboard_data", []);
        } finally {
            this.state.loading = false;
        }
    }

    get greeting() {
        const hour = new Date().getHours();
        if (hour < 12) {
            return _t("Good morning");
        }
        if (hour < 18) {
            return _t("Good afternoon");
        }
        return _t("Good evening");
    }

    get projects() {
        const list = this.state.data.projects;
        if (this.state.filter === "late") {
            return list.filter((p) => ["delayed", "at_risk"].includes(p.status));
        }
        return list;
    }

    setFilter(value) {
        this.state.filter = value;
    }

    get tiles() {
        return [
            { label: _t("Projects"), icon: "fa-building", action: "real_estate_development.action_red_project" },
            { label: _t("Contracts"), icon: "fa-handshake-o", action: "real_estate_development.action_red_contract" },
            { label: _t("Payment Certificates"), icon: "fa-file-text-o", action: "real_estate_development.action_red_certificate" },
            { label: _t("Variation Orders"), icon: "fa-random", action: "real_estate_development.action_red_variation" },
            { label: _t("Daily Reports"), icon: "fa-calendar-check-o", action: "real_estate_development.action_red_daily_report" },
            { label: _t("Inspection Requests"), icon: "fa-search", action: "real_estate_development.action_red_inspection" },
            { label: _t("Submittals"), icon: "fa-files-o", action: "real_estate_development.action_red_submittal" },
            { label: _t("NCRs"), icon: "fa-exclamation-triangle", action: "real_estate_development.action_red_ncr" },
            { label: _t("Units"), icon: "fa-th", action: "real_estate_development.action_red_unit" },
            { label: _t("Risk Register"), icon: "fa-shield", action: "real_estate_development.action_red_risk" },
            { label: _t("Registration Requests"), icon: "fa-user-plus", action: "real_estate_development.action_red_registration" },
        ];
    }

    format(amount) {
        return formatCurrency(amount || 0, this.state.data.currency_id);
    }

    compact(amount) {
        const abs = Math.abs(amount || 0);
        if (abs >= 1e9) {
            return `${(amount / 1e9).toFixed(1)}B`;
        }
        if (abs >= 1e6) {
            return `${(amount / 1e6).toFixed(1)}M`;
        }
        if (abs >= 1e3) {
            return `${(amount / 1e3).toFixed(0)}k`;
        }
        return `${Math.round(amount || 0)}`;
    }

    percent(part, whole) {
        return whole ? Math.min(100, Math.round((part / whole) * 100)) : 0;
    }

    barStyle(value) {
        const max = Math.max(1, ...this.state.data.monthly.map((m) => m.value));
        return `height: ${Math.max(3, Math.round((value / max) * 100))}%`;
    }

    stageStyle(count) {
        const total = this.state.data.stages.reduce((s, x) => s + x.count, 0) || 1;
        return `width: ${(count / total) * 100}%`;
    }

    ringStyle(value, color = "var(--red-accent)") {
        return `background: conic-gradient(${color} ${value * 3.6}deg, var(--red-track) 0)`;
    }

    open(xmlId, context = {}) {
        this.action.doAction(xmlId, { additionalContext: context });
    }

    openRecord(model, id) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: model,
            res_id: id,
            views: [[false, "form"]],
        });
    }

    newProject() {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "red.project",
            views: [[false, "form"]],
        });
    }
}

registry.category("actions").add("real_estate_development.dashboard", RedDashboard);
