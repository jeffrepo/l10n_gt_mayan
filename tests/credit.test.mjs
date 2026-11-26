import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import vm from "node:vm";

const root = fileURLToPath(new URL("../", import.meta.url));
const source = process.env.ODOO_SOURCE_DIR;
assert.ok(source, "Set ODOO_SOURCE_DIR to the official Odoo 18 source tree.");

function evaluate(context, filename, exports = []) {
    const code = readFileSync(filename, "utf8")
        .replace(/^import\b[\s\S]*?;\s*$/gm, "")
        .replace(/^export\s+(?=class |function |const |let )/gm, "");
    return vm.runInContext(`(() => {${code}\nreturn {${exports.join(",")}};})()`, context, { filename });
}

function runtime() {
    const context = vm.createContext({
        Reactive: class {}, Component: class {},
        registry: { category: () => ({ add() {} }) },
        luxon: { DateTime: {} }, _t: (text) => text,
        AlertDialog: class {}, OrderReceipt: class {}, Numpad: class {},
        PaymentScreenPaymentLines: class {}, PaymentScreenStatus: class {},
        Input: class {}, PartnerLine: class {}, Orderline: class {}, OrderWidget: class {},
        Dialog: class {}, CategorySelector: class {}, ActionpadWidget: class {},
        ControlButtons: class {}, ProductCard: class {}, CameraBarcodeScanner: class {},
        onWillUnmount() {},
        floatIsZero: (number) => Math.abs(number) < 1e-8,
        console,
    });
    for (const [file, names] of [
        ["addons/web/static/src/core/utils/patch.js", ["patch"]],
        ["addons/point_of_sale/static/src/app/store/pos_store.js", ["PosStore"]],
        ["addons/point_of_sale/static/src/app/screens/payment_screen/payment_screen.js", ["PaymentScreen"]],
        ["addons/point_of_sale/static/src/app/screens/product_screen/order_summary/order_summary.js", ["OrderSummary"]],
        ["addons/point_of_sale/static/src/app/screens/partner_list/partner_list.js", ["PartnerList"]],
        ["addons/point_of_sale/static/src/app/screens/product_screen/product_screen.js", ["ProductScreen"]],
        ["addons/point_of_sale/static/src/app/store/make_awaitable_dialog.js", ["makeAwaitable"]],
    ]) {
        Object.assign(context, evaluate(context, join(source, file), names));
    }
    // Only replace terminal/finalization side effects; execute the real pay,
    // validateOrder, preparation, and line-edit methods from Odoo 18 unchanged.
    context.patch(context.PaymentScreen.prototype, {
        async _finalizeValidation() { this.finalized = true; },
        async sendPaymentRequest() { this.terminalStarted = true; },
    });
    // OWL mounting and service wiring are replaced; selection handlers stay native.
    context.patch(context.PartnerList.prototype, { setup() {} });
    context.patch(context.ProductScreen.prototype, { setup() {} });
    for (const file of ["pos_store", "payment_screen", "order_summary", "partner_list", "product_screen"]) {
        evaluate(context, join(root, `static/src/overrides/${file}.js`));
    }
    return context;
}

function fixture({ blocked = false, qty = [1], partner = { id: 7 }, offline = false } = {}) {
    const ctx = runtime();
    const order = {
        partner, id: "local-order", state: "draft",
        lines: qty.map((q) => ({ qty: q, product_id: { uom_id: { rounding: 1 } },
            get_product: () => ({ tracking: "none" }) })),
        get_partner() { return this.partner; }, canPay: () => true,
        set_partner(partner) { this.partner = partner; this.assignments = (this.assignments || 0) + 1; },
        getHasRefundLines: () => false,
        updateLastOrderChange() { this.prepared = true; },
    };
    const pos = Object.create(ctx.PosStore.prototype);
    pos.currentOrder = order;
    pos.get_order = () => pos.currentOrder;
    pos.config = { id: 3 };
    pos.dialogs = [];
    pos.dialog = { add: (_, values) => pos.dialogs.push(values) };
    pos.calls = [];
    pos.data = {
        network: { offline },
        call: async (...args) => { pos.calls.push(args); return blocked; },
    };
    pos.env = { services: { pos } };
    pos.showScreen = (name) => { pos.screen = name; };
    pos.printers_category_ids_set = new Set();
    const payment = Object.create(ctx.PaymentScreen.prototype);
    Object.defineProperty(payment, "currentOrder", { get: () => pos.currentOrder });
    Object.defineProperty(payment, "paymentLines", { get: () => [] });
    payment.pos = pos;
    payment.numberBuffer = { capture() {} };
    payment.check_cash_rounding_has_been_well_applied = () => true;
    payment._isOrderValid = async () => true;
    return { ctx, pos, order, payment };
}

for (const action of ["pay", "prepare", "submit", "validate", "finalize", "terminal"]) {
    test(`overdue customer blocks ${action}`, async () => {
        const { pos, order, payment } = fixture({ blocked: true });
        if (action === "pay") await pos.pay();
        if (action === "prepare") await pos.sendOrderInPreparation(order);
        if (action === "submit") await pos.sendOrderInPreparationUpdateLastChange(order);
        if (action === "validate") await payment.validateOrder();
        if (action === "finalize") await payment._finalizeValidation();
        if (action === "terminal") await payment.sendPaymentRequest();
        assert.equal(pos.screen, undefined);
        assert.equal(order.prepared, undefined);
        assert.equal(payment.finalized, undefined);
        assert.equal(payment.terminalStarted, undefined);
        assert.equal(pos.dialogs[0].title, "Crédito bloqueado");
        assert.equal(pos.calls[0][0], "res.partner");
        assert.equal(pos.calls[0][1], "get_mayan_credit_status");
        assert.deepEqual(Array.from(pos.calls[0][2]), [7, 3]);
    });
}

test("current customer proceeds through native pay, preparation, and validation", async () => {
    const { pos, order, payment } = fixture();
    await pos.pay();
    assert.equal(pos.screen, "PaymentScreen");
    await pos.sendOrderInPreparationUpdateLastChange(order);
    assert.equal(order.prepared, true);
    await payment.validateOrder();
    assert.equal(payment.finalized, true);
    assert.equal(pos.dialogs.length, 0);
});

test("offline cannot authorize a customer's sale", async () => {
    const { pos, payment } = fixture({ offline: true });
    await payment.validateOrder();
    assert.equal(payment.finalized, undefined);
    assert.equal(pos.calls.length, 0);
    assert.equal(pos.dialogs[0].title, "No se pudo verificar el crédito");
});

test("RPC failures cannot authorize a sale", async () => {
    const { pos } = fixture();
    pos.data.call = async () => { throw new Error("server disconnected"); };
    await pos.pay();
    assert.equal(pos.screen, undefined);
    assert.equal(pos.dialogs[0].title, "No se pudo verificar el crédito");
});

test("authorized release immediately unlocks the next attempt, without reopening POS", async () => {
    const { pos } = fixture({ blocked: true });
    await pos.pay();
    assert.equal(pos.screen, undefined);
    pos.data.call = async () => false;
    await pos.pay();
    assert.equal(pos.screen, "PaymentScreen");
});

test("pure refunds remain possible for blocked customers", async () => {
    const { pos, payment } = fixture({ blocked: true, qty: [-1, -2] });
    await payment.validateOrder();
    assert.equal(payment.finalized, true);
    assert.equal(pos.calls.length, 0);
});

test("mixed sale and refund still checks credit", async () => {
    const { pos, payment } = fixture({ blocked: true, qty: [-10, 1] });
    await payment.validateOrder();
    assert.equal(payment.finalized, undefined);
    assert.equal(pos.dialogs[0].title, "Crédito bloqueado");
});

test("anonymous sales keep standard behavior", async () => {
    const { pos, payment } = fixture({ partner: null });
    await payment.validateOrder();
    assert.equal(payment.finalized, true);
    assert.equal(pos.calls.length, 0);
});

test("kitchen cancellations do not require credit clearance", async () => {
    const { pos, order } = fixture({ blocked: true });
    await pos.sendOrderInPreparationUpdateLastChange(order, true);
    assert.equal(order.prepared, true);
    assert.equal(pos.calls.length, 0);
});

test("customer changed during request is checked again", async () => {
    const { pos, order } = fixture();
    let calls = 0;
    pos.data.call = async (model, method, args) => {
        calls++;
        if (args[0] === 7) {
            order.partner = { id: 8 };
            return false;
        }
        return true;
    };
    await pos.pay();
    assert.equal(calls, 2);
    assert.equal(pos.screen, undefined);
    assert.equal(pos.dialogs[0].body, "Este cliente tiene el crédito bloqueado. Consulte al personal autorizado.");
});

test("switching the current order while checking does not pay another order", async () => {
    const { pos } = fixture();
    pos.data.call = async () => { pos.currentOrder = {}; return false; };
    await pos.pay();
    assert.equal(pos.screen, undefined);
});

test("customer selected by native order validation is checked before finalizing", async () => {
    const { pos, order, payment } = fixture({ partner: null, blocked: true });
    payment._isOrderValid = async () => { order.partner = { id: 7 }; return true; };
    await payment.validateOrder();
    assert.equal(payment.finalized, undefined);
    assert.equal(pos.dialogs[0].title, "Crédito bloqueado");
});

for (const [permission, hr, removed] of [[false, true, false], [true, true, true], [false, false, true]]) {
    test(`line removal: permission=${permission}, employee login=${hr}`, () => {
        const { ctx, pos, order } = fixture();
        pos.config.module_pos_hr = hr;
        pos.numpadMode = "quantity";
        pos.get_cashier = () => ({ allow_delete_line: permission });
        const line = { combo_line_ids: [], set_quantity() { this.changed = true; return true; } };
        order.get_selected_orderline = () => line;
        order.removeOrderline = () => { order.removed = true; };
        const summary = Object.create(ctx.OrderSummary.prototype);
        summary.pos = pos;
        summary.dialog = pos.dialog;
        summary.numberBuffer = { reset() {} };
        summary._setValue("2");
        assert.equal(line.changed, true, "normal quantity edits must remain usable");
        summary._setValue("remove");
        assert.equal(Boolean(order.removed), removed);
    });
}

for (const action of ["_finalizeValidation", "sendPaymentRequest"]) {
    test(`switching orders during ${action} does not act on the other order`, async () => {
        const { pos, payment } = fixture();
        pos.data.call = async () => { pos.currentOrder = {}; return false; };
        await payment[action]();
        assert.equal(payment.finalized, undefined);
        assert.equal(payment.terminalStarted, undefined);
    });
}

for (const response of [undefined, null, "false", { blocked: false }]) {
    test(`invalid stored credit response ${JSON.stringify(response)} cannot authorize a sale`, async () => {
        const { pos } = fixture();
        pos.data.call = async () => response;
        await pos.pay();
        assert.equal(pos.screen, undefined);
        assert.equal(pos.dialogs[0].title, "No se pudo verificar el crédito");
    });
}

test("POS receives no restricted balance or invoice details", async () => {
    const { pos } = fixture({ blocked: true });
    await pos.pay();
    assert.equal(pos.dialogs[0].body, "Este cliente tiene el crédito bloqueado. Consulte al personal autorizado.");
});

function selectionFixture(options = {}) {
    const f = fixture(options);
    const { ctx, pos, order } = f;
    const list = Object.create(ctx.PartnerList.prototype);
    const unmount = [];
    ctx.onWillUnmount = (callback) => unmount.push(callback);
    list.pos = pos;
    list.props = {
        partner: order.get_partner(),
        getPayload: (partner) => order.set_partner(partner),
        close: () => { list.closed = true; },
    };
    list.setup();
    const screen = Object.create(ctx.ProductScreen.prototype);
    screen.pos = pos;
    screen.barcodeReader = { showNotFoundNotification: () => { screen.notFound = true; } };
    screen._getPartnerByBarcode = async (code) => code.partner;
    screen.setup();
    return { ...f, list, screen, unmount };
}

function deferred() {
    let resolve;
    const promise = new Promise((done) => { resolve = done; });
    return { promise, resolve };
}

for (const qty of [[], [1], [-1]]) {
    test(`blocked candidate cannot be selected from list, quantities=${qty}`, async () => {
        const { pos, order, list } = selectionFixture({ blocked: true, qty });
        const previous = order.get_partner();
        await list.clickPartner({ id: 8 });
        assert.equal(order.get_partner(), previous);
        assert.equal(order.assignments, undefined);
        assert.equal(list.closed, undefined);
        assert.equal(pos.dialogs[0].title, "Crédito bloqueado");
        assert.deepEqual(Array.from(pos.calls[0][2]), [8, 3]);
    });
}

test("unblocked candidate uses native callback and closes the selector", async () => {
    const { pos, order, list } = selectionFixture({ qty: [] });
    const candidate = { id: 8 };
    await list.clickPartner(candidate);
    assert.equal(order.get_partner(), candidate);
    assert.equal(order.assignments, 1);
    assert.equal(list.closed, true);
    assert.equal(pos.dialogs.length, 0);
});

test("manual release allows selection on the next attempt without reopening POS", async () => {
    const { pos, order, list } = selectionFixture({ blocked: true, qty: [] });
    const candidate = { id: 8 };
    await list.clickPartner(candidate);
    assert.equal(list.closed, undefined);
    pos.data.call = async () => false;
    await list.clickPartner(candidate);
    assert.equal(order.get_partner(), candidate);
    assert.equal(list.closed, true);
});

for (const mode of ["offline", "error", "invalid"]) {
    test(`${mode} cannot select an unchecked customer`, async () => {
        const { pos, order, list } = selectionFixture({ offline: mode === "offline" });
        const previous = order.get_partner();
        if (mode === "error") pos.data.call = async () => { throw new Error("RPC failure"); };
        if (mode === "invalid") pos.data.call = async () => undefined;
        await list.clickPartner({ id: 8 });
        assert.equal(order.get_partner(), previous);
        assert.equal(order.assignments, undefined);
        assert.equal(list.closed, undefined);
        assert.equal(pos.dialogs[0].title, "No se pudo verificar el crédito");
    });
}

test("a slower earlier selection cannot overwrite the latest choice or show a stale alert", async () => {
    const { pos, order, list } = selectionFixture();
    const first = deferred();
    pos.data.call = async (model, method, args) => args[0] === 8 ? first.promise : false;
    const pending = list.clickPartner({ id: 8 });
    const latest = { id: 9 };
    await list.clickPartner(latest);
    first.resolve(true);
    await pending;
    assert.equal(order.get_partner(), latest);
    assert.equal(order.assignments, 1);
    assert.equal(pos.dialogs.length, 0);
});

test("closing the selector while checking cannot assign a customer", async () => {
    const { pos, order, list, unmount } = selectionFixture();
    const request = deferred();
    pos.data.call = () => request.promise;
    const pending = list.clickPartner({ id: 8 });
    unmount[0]();
    request.resolve(false);
    await pending;
    assert.equal(order.assignments, undefined);
    assert.equal(list.closed, undefined);
});

test("switching orders after opening the list cannot assign to the original order", async () => {
    const { pos, order, list } = selectionFixture();
    pos.currentOrder = { state: "draft", get_partner: () => null };
    await list.clickPartner({ id: 8 });
    assert.equal(order.assignments, undefined);
    assert.equal(pos.calls.length, 0);
});

test("clearing the customer cancels an in-flight selection without a credit query", async () => {
    const { pos, order, list } = selectionFixture();
    const request = deferred();
    let calls = 0;
    pos.data.call = () => { calls++; return request.promise; };
    const pending = list.clickPartner({ id: 8 });
    await list.clickPartner(null);
    request.resolve(false);
    await pending;
    assert.equal(order.get_partner(), null);
    assert.equal(order.assignments, 1);
    assert.equal(calls, 1);
    assert.equal(list.closed, true);
});

test("a newly created or edited partner uses the same guarded list handler", async () => {
    const { pos, order, list } = selectionFixture({ blocked: true });
    pos.editPartner = async () => ({ id: 8 });
    const finished = deferred();
    const nativeClick = list.clickPartner.bind(list);
    list.clickPartner = async (...args) => { await nativeClick(...args); finished.resolve(); };
    await list.editPartner();
    await finished.promise;
    assert.equal(order.assignments, undefined);
    assert.equal(list.closed, undefined);
});

test("native selectPartner dialog cannot resolve or assign a blocked candidate", async () => {
    const { ctx, pos, order } = fixture({ blocked: true, qty: [] });
    const previous = order.get_partner();
    let list;
    pos.dialog.add = (component, props, options) => {
        if (component !== ctx.PartnerList) {
            pos.dialogs.push(props);
            return;
        }
        list = Object.create(ctx.PartnerList.prototype);
        list.pos = pos;
        list.props = { ...props, close: () => options.onClose() };
        list.setup();
    };
    const selecting = pos.selectPartner();
    await list.clickPartner({ id: 8 });
    assert.equal(order.get_partner(), previous);
    assert.equal(order.assignments, undefined);
    pos.data.call = async () => false;
    const allowed = { id: 9 };
    await list.clickPartner(allowed);
    await selecting;
    assert.equal(order.get_partner(), allowed);
    assert.equal(order.assignments, 1);
});

test("barcode cannot select a blocked customer even on an empty order", async () => {
    const { pos, order, screen } = selectionFixture({ blocked: true, qty: [] });
    const previous = order.get_partner();
    await screen._barcodePartnerAction({ partner: { id: 8 } });
    assert.equal(order.get_partner(), previous);
    assert.equal(order.assignments, undefined);
    assert.equal(screen.notFound, undefined);
    assert.equal(pos.dialogs[0].title, "Crédito bloqueado");
});

test("barcode selects an unblocked customer through the standard setter", async () => {
    const { order, screen } = selectionFixture({ qty: [] });
    const candidate = { id: 8 };
    await screen._barcodePartnerAction({ partner: candidate });
    assert.equal(order.get_partner(), candidate);
    assert.equal(order.assignments, 1);
});

test("unknown barcode preserves Odoo's not-found notification", async () => {
    const { pos, order, screen } = selectionFixture();
    await screen._barcodePartnerAction({ partner: false });
    assert.equal(screen.notFound, true);
    assert.equal(order.assignments, undefined);
    assert.equal(pos.calls.length, 0);
});

test("switching customers while a scanned customer is checked preserves the newer choice", async () => {
    const { pos, order, screen } = selectionFixture();
    const request = deferred();
    const started = deferred();
    pos.data.call = () => { started.resolve(); return request.promise; };
    const pending = screen._barcodePartnerAction({ partner: { id: 8 } });
    await started.promise;
    const latest = { id: 9 };
    order.set_partner(latest);
    request.resolve(false);
    await pending;
    assert.equal(order.get_partner(), latest);
    assert.equal(order.assignments, 1);
});

test("leaving the product screen while checking a barcode cannot assign a customer", async () => {
    const { pos, order, screen, unmount } = selectionFixture();
    const request = deferred();
    const started = deferred();
    pos.data.call = () => { started.resolve(); return request.promise; };
    const pending = screen._barcodePartnerAction({ partner: { id: 8 } });
    await started.promise;
    unmount[1]();
    request.resolve(false);
    await pending;
    assert.equal(order.assignments, undefined);
});
