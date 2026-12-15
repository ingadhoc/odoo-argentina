from odoo import fields, models


class AccountPayment(models.Model):
    _inherit = "account.payment"

    is_backward_withholding_payment = fields.Boolean()

    # A payment that gets a new journal entry is no longer a backward one
    def _prepare_move_line_default_vals(self, write_off_line_vals=None, force_balance=None):
        self.filtered("is_backward_withholding_payment").is_backward_withholding_payment = False
        return super()._prepare_move_line_default_vals(write_off_line_vals, force_balance=force_balance)
