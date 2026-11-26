/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { AlertDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { PosStore } from "@point_of_sale/app/store/pos_store";

patch(PosStore.prototype, {
    async checkMayanCredit(order) {
        const partner = order?.get_partner();
        if (!partner || !order.lines.some((line) => line.qty > 0)) {
            return true;
        }
        const allowed = await this.checkMayanPartnerCredit(
            partner,
            () => order.get_partner()?.id === partner.id
        );
        // The customer can change while the request is in flight.
        if (order.get_partner()?.id !== partner.id) {
            return this.checkMayanCredit(order);
        }
        return allowed;
    },

    async checkMayanPartnerCredit(partner, isCurrent = () => true) {
        // Selection must check the candidate even before products are added.
        if (!partner) {
            return isCurrent();
        }
        let blocked;
        try {
            // Do not queue this check or reuse a cached result when disconnected.
            if (this.data.network.offline) {
                throw new Error("offline");
            }
            blocked = await this.data.call("res.partner", "get_mayan_credit_status", [
                partner.id,
                this.config.id,
            ]);
            if (typeof blocked !== "boolean") {
                throw new Error("Invalid credit status");
            }
        } catch {
            if (!isCurrent()) {
                return false;
            }
            this.dialog.add(AlertDialog, {
                title: _t("No se pudo verificar el crédito"),
                body: _t("Compruebe la conexión y vuelva a intentar. Se necesita consultar el estado de crédito antes de continuar."),
            });
            return false;
        }
        if (!isCurrent()) {
            return false;
        }
        if (blocked) {
            this.dialog.add(AlertDialog, {
                title: _t("Crédito bloqueado"),
                body: _t("Este cliente tiene el crédito bloqueado. Consulte al personal autorizado."),
            });
            return false;
        }
        return true;
    },

    async pay() {
        const order = this.get_order();
        if (!(await this.checkMayanCredit(order)) || this.get_order() !== order) {
            return;
        }
        return super.pay(...arguments);
    },

    async sendOrderInPreparationUpdateLastChange(order, cancelled = false) {
        if (!cancelled && !(await this.checkMayanCredit(order))) {
            return;
        }
        return super.sendOrderInPreparationUpdateLastChange(...arguments);
    },

    async sendOrderInPreparation(order, cancelled = false) {
        if (!cancelled && !(await this.checkMayanCredit(order))) {
            return;
        }
        return super.sendOrderInPreparation(...arguments);
    },
});
