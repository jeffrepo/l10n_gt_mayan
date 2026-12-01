# -*- coding: utf-8 -*-
{
    "name": "Mayan - Control de crédito y permisos del POS",
    "summary": "Bloqueo de ventas por facturas pendientes al cierre del mes de pago",
    "version": "18.0.2.1.1",
    "author": "SISPAV",
    "website": "https://www.sispav.com",
    "category": "Sales/Point Of Sale",
    "license": "LGPL-3",
    "depends": ["point_of_sale", "pos_hr", "mayangolf"],
    "data": [
        "security/credit_security.xml",
        "security/ir.model.access.csv",
        "views/hr_employee_views.xml",
        "views/res_partner_views.xml",
        "data/credit_cron.xml",
    ],
    "assets": {
        "point_of_sale._assets_pos": [
            "l10n_gt_mayan/static/src/overrides/pos_store.js",
            "l10n_gt_mayan/static/src/overrides/partner_list.js",
            "l10n_gt_mayan/static/src/overrides/product_screen.js",
            "l10n_gt_mayan/static/src/overrides/payment_screen.js",
            "l10n_gt_mayan/static/src/overrides/order_summary.js",
        ],
    },
    "installable": True,
}
