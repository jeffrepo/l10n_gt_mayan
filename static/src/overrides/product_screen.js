/** @odoo-module **/

import { onWillUnmount } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { ProductScreen } from "@point_of_sale/app/screens/product_screen/product_screen";

patch(ProductScreen.prototype, {
    setup() {
        super.setup(...arguments);
        this._mayanBarcodeRequest = 0;
        onWillUnmount(() => {
            this._mayanBarcodeClosed = true;
        });
    },

    async _barcodePartnerAction(code) {
        // Odoo's native handler assigns immediately after lookup. Insert the
        // asynchronous credit check before that assignment, without making the
        // synchronous order.set_partner API asynchronous for other addons.
        const request = ++this._mayanBarcodeRequest;
        const order = this.currentOrder;
        const previousPartner = order?.get_partner();
        const isCurrent = () =>
            !this._mayanBarcodeClosed &&
            request === this._mayanBarcodeRequest &&
            this.currentOrder === order &&
            order?.state === "draft" &&
            order.get_partner() === previousPartner;

        if (!isCurrent()) {
            return;
        }
        const partner = await this._getPartnerByBarcode(code);
        if (!isCurrent()) {
            return;
        }
        if (!partner) {
            this.barcodeReader.showNotFoundNotification(code);
            return;
        }
        if (await this.pos.checkMayanPartnerCredit(partner, isCurrent)) {
            if (isCurrent() && order.get_partner() !== partner) {
                order.set_partner(partner);
            }
        }
    },
});
