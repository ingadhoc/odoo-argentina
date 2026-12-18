from odoo import fields, models


class AccountPaymentWithholdingLine(models.Model):
    _inherit = "account.payment.withholding.line"

    # Regime applied to an earnings withholding of 16/17, whose tax is the generic one
    regime_code = fields.Char(readonly=True)
