/** @odoo-module **/

import { onWillUnmount } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { PartnerList } from "@point_of_sale/app/screens/partner_list/partner_list";

patch(PartnerList.prototype, {
    setup() {
        super.setup(...arguments);
        this._mayanSelectionOrder = this.pos.get_order();
        this._mayanSelectionRequest = 0;
        onWillUnmount(() => {
            this._mayanSelectionClosed = true;
        });
    },

    async clickPartner(partner) {
        const request = ++this._mayanSelectionRequest;
        const order = this._mayanSelectionOrder;
        const previousPartner = order?.get_partner();
        const isCurrent = () =>
            !this._mayanSelectionClosed &&
            request === this._mayanSelectionRequest &&
            this.pos.get_order() === order &&
            (!order || order.state === "draft") &&
            order?.get_partner() === previousPartner;

        if (!isCurrent()) {
            return;
        }
        // Clearing the customer stays synchronous and cancels earlier requests.
        if (partner && !(await this.pos.checkMayanPartnerCredit(partner, isCurrent))) {
            return;
        }
        if (isCurrent()) {
            // The normal callback updates the customer, pricelist and fiscal position.
            // A rejected candidate never reaches it and the selector stays open.
            return super.clickPartner(...arguments);
        }
    },
});
