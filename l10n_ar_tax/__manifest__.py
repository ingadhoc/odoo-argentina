##############################################################################
#
#    Copyright (C) 2015  ADHOC SA  (http://www.adhoc.com.ar)
#    All Rights Reserved.
#
#    This program is free software: you can redistribute it and/or modify
#    it under the terms of the GNU Affero General Public License as
#    published by the Free Software Foundation, either version 3 of the
#    License, or (at your option) any later version.
#
#    This program is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU Affero General Public License for more details.
#
#    You should have received a copy of the GNU Affero General Public License
#    along with this program.  If not, see <http://www.gnu.org/licenses/>.
#
##############################################################################
{
    "name": "Automatic Argentinian Withholdings on Payments",
    "version": "20.0.1.3.0",
    "author": "ADHOC SA,Odoo Community Association (OCA)",
    "website": "www.adhoc.com.ar",
    "license": "AGPL-3",
    "category": "Accounting & Finance",
    "data": [
<<<<<<< 63838f28dc41de5ac844ee95ab228221acc89f1a
        "security/ir.access.csv",
||||||| 541a5dd668e809e90fde80bb89e5308cb917e412
        "security/ir.model.access.csv",
=======
        "security/ir.model.access.csv",
        "security/ir_rule.xml",
>>>>>>> 5a3bf3d6b0d9120aaa2439e6183ccab9263af2c5
        "data/ir_cron_data.xml",
        "views/report_withholding_certificate_templates.xml",
        "views/account_payment_view.xml",
        "views/res_company_jurisdiction_padron_view.xml",
        "views/res_partner_view.xml",
        "views/account_tax_view.xml",
        "views/account_tax_group_view.xml",
        "views/account_move_views.xml",
        "views/report_payment_receipt_templates.xml",
        "views/l10n_ar_payment_withholding_views.xml",
        "views/arba_request.xml",
        "views/l10n_ar_partner_tax_views.xml",
        "views/account_fiscal_position_view.xml",
        "wizard/account_payment_register_views.xml",
        "wizard/res_config_settings_views.xml",
        "wizard/l10n_ar_perceptions_confirm_views.xml",
    ],
    "demo": [
        "demo/ir_parameter.xml",
        "demo/account_fiscal_position_demo.xml",
        "demo/account_tax_demo.xml",
        "demo/res_partner_demo.xml",
        "demo/account_move_demo.xml",
        "demo/l10n_ar_tax_demo.xml",
    ],
    "depends": [
        "l10n_ar",
        "l10n_ar_ux",
        "l10n_account_withholding_tax",
        "l10n_ar_withholding",
        "account_payment_pro",
        "account_payment_pro_withholding",
        "l10n_latam_check",  # para reporte de pagos/recibos
    ],
    "installable": True,
    "auto_install": ["l10n_ar"],
    "post_init_hook": "_l10n_ar_update_taxes",
}
