import { Interaction } from "@web/public/interaction";
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";

const fmt = new Intl.NumberFormat(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** Live totals on the contractor's payment certificate form. */
export class RedCertificateForm extends Interaction {
    static selector = ".o_red_cert_form";
    dynamicContent = {
        ".o_red_qty": { "t-on-input": this.compute },
        ".o_red_contract_select": { "t-on-change.withTarget": this.onContractChange },
    };

    setup() {
        this.compute();
    }

    onContractChange(ev, select) {
        window.location = select.dataset.url + select.value;
    }

    compute() {
        let gross = 0;
        for (const input of this.el.querySelectorAll(".o_red_qty")) {
            const qty = parseFloat(input.value) || 0;
            const max = parseFloat(input.max);
            const amount = qty * (parseFloat(input.dataset.price) || 0);
            input.classList.toggle("is-invalid", qty < 0 || (!Number.isNaN(max) && qty > max + 1e-9));
            input.closest("tr").querySelector(".o_red_line_amount").textContent = fmt.format(amount);
            gross += amount;
        }
        const pct = (name) => (parseFloat(this.el.dataset[name]) || 0) / 100;
        const retention = gross * pct("retention");
        const advance = gross * pct("advance");
        const tax = (gross - retention - advance) * pct("tax");
        const totals = { gross, retention, advance, tax, net: gross - retention - advance + tax };
        for (const [key, value] of Object.entries(totals)) {
            const cell = this.el.querySelector(`[data-red-total="${key}"]`);
            if (cell) {
                cell.textContent = (key === "retention" || key === "advance" ? "- " : "") + fmt.format(value);
            }
        }
    }
}

/** Actions that need a comment cannot be sent with an empty comment. */
export class RedActionForm extends Interaction {
    static selector = ".o_red_action_form";
    dynamicContent = {
        "button[data-needs-comment]": { "t-on-click.withTarget": this.onActionClick },
        "textarea[name=comment]": { "t-on-input.withTarget": this.clearError },
    };

    onActionClick(ev) {
        const textarea = this.el.querySelector("textarea[name=comment]");
        if (!textarea.value.trim()) {
            ev.preventDefault();
            textarea.classList.add("is-invalid");
            textarea.focus();
        }
    }

    clearError(ev, textarea) {
        textarea.classList.remove("is-invalid");
    }
}

/** Show the chosen file names on file pickers. */
export class RedFilePicker extends Interaction {
    static selector = ".o_red_files";
    dynamicContent = {
        "input[type=file]": { "t-on-change.withTarget": this.onChange },
    };

    setup() {
        this.label = this.el.querySelector("span");
        this.initial = this.label?.textContent;
    }

    onChange(ev, input) {
        const count = input.files.length;
        this.el.classList.toggle("o_red_has_files", count > 0);
        if (this.label) {
            this.label.textContent = count
                ? count === 1
                    ? input.files[0].name
                    : _t("%s files selected", count)
                : this.initial;
        }
    }
}

/** Whole table rows open their document. */
export class RedRowLink extends Interaction {
    static selector = ".o_red_row";
    dynamicContent = {
        _root: { "t-on-click": this.onClick },
    };

    onClick(ev) {
        if (!ev.target.closest("a")) {
            window.location = this.el.dataset.href;
        }
    }
}

registry
    .category("public.interactions")
    .add("real_estate_development.certificate_form", RedCertificateForm)
    .add("real_estate_development.action_form", RedActionForm)
    .add("real_estate_development.file_picker", RedFilePicker)
    .add("real_estate_development.row_link", RedRowLink);
