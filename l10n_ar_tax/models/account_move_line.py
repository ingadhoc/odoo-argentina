from odoo import _, fields, models
from odoo.exceptions import UserError

from .account_move import AGIP_ARBA


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    # the AR exports (odoo-argentina-ee) reach the withholding line of a tax line through this field
    withholding_id = fields.Many2one("account.payment.withholding.line", compute="_compute_withholding")

    def _compute_withholding(self):
        for rec in self:
            if rec.tax_line_id and rec.payment_id:
                rec.withholding_id = rec.payment_id.withholding_line_ids.filtered(
                    lambda x: x.tax_id == rec.tax_line_id
                )[:1]
            else:
                rec.withholding_id = False

    def _get_payment_receipt_notes(self, exclude_moves=None):
        """Credit and debit notes reconciled with this line, for the receipt.

        Returns a list of (move, amount) where amount is what the note settled of this line, in the line currency, with
        the sign opposite to the line's. Payments, exchange difference entries and the notes of the exchange difference
        wizard are not listed, and ``exclude_moves`` (the receipt rows) are skipped.
        """
        self.ensure_one()
        exclude_moves = exclude_moves or self.env["account.move"]
        amounts = {}
        for partial in self.matched_debit_ids | self.matched_credit_ids:
            if partial.debit_move_id == self:
                move, amount = partial.credit_move_id.move_id, partial.debit_amount_currency
            else:
                move, amount = partial.debit_move_id.move_id, partial.credit_amount_currency
            is_note = (
                move.move_type in ("out_refund", "in_refund")
                or move.l10n_latam_document_type_id.internal_type == "debit_note"
            )
            if is_note and move not in exclude_moves:
                amounts[move] = amounts.get(move, 0.0) + amount
        partial_model = self.env["account.partial.reconcile"].sudo()
        # exchange_diff_invoice_id comes from account_multicurrency_ux, which is not a dependency
        if amounts and "exchange_diff_invoice_id" in partial_model._fields:
            wizard_notes = partial_model.search(
                [("exchange_diff_invoice_id", "in", [move.id for move in amounts])]
            ).exchange_diff_invoice_id
            amounts = {move: amount for move, amount in amounts.items() if move not in wizard_notes}
        sign = -1 if self.amount_currency > 0 else 1
        notes = sorted(amounts, key=lambda m: (m.invoice_date or m.date, m.id))
        return [(move, self.currency_id.round(sign * amounts[move])) for move in notes]

    def _get_computed_taxes(self):
        taxes = super()._get_computed_taxes()
        # heredamos este metodo y no map_tax de fiscal positions porque el metod map_tax recibe solo taxes y no sabe
        # partner ni fecha y estos datos son necesarios para computar correctamente la alicuota
        if self.move_id.is_sale_document(include_receipts=True) and self.move_id.fiscal_position_id.l10n_ar_tax_ids:
            date = self.move_id.date if not self.move_id.reversed_entry_id else self.move_id.reversed_entry_id.date
            # On credit notes with the rules active, AGIP and ARBA are decided by the rules, not by the fiscal position
            skip = (
                AGIP_ARBA
                if self.move_id.move_type == "out_refund"
                and self.move_id._l10n_ar_credit_note_perception_rules_enabled()
                else ()
            )
            taxes += self.move_id.fiscal_position_id._l10n_ar_add_taxes(
                self.partner_id, self.company_id, date, "perception", exclude_jurisdictions=skip
            )
        return taxes

    def action_register_payment(self, ctx=None):
        to_pay_partners = self.mapped("move_id.commercial_partner_id") or self.mapped("partner_id")
        company_pay_pro = len(self.mapped("company_id").ids) == 1 and self.mapped("company_id").use_payment_pro
        payment_pro = self.env.context.get("force_payment_pro")

        # Payment pro con múltiples partners → wizard account.payment.register con retenciones
        if payment_pro is not False and (payment_pro or company_pay_pro) and len(to_pay_partners) > 1:
            to_pay_move_lines = self.filtered(
                lambda r: not r.reconciled and r.account_id.account_type in ["asset_receivable", "liability_payable"]
            )
            if not to_pay_move_lines:
                raise UserError(_("Nothing to be paid on selected entries"))
            return {
                "name": _("Register Payment"),
                "type": "ir.actions.act_window",
                "res_model": "account.payment.register",
                "view_mode": "form",
                "views": [[False, "form"]],
                "target": "new",
                "context": {
                    "active_model": "account.move.line",
                    "active_ids": to_pay_move_lines.ids,
                    "default_company_id": self.company_id.id,
                    "payment_pro": True,
                },
            }
        return super().action_register_payment(ctx=ctx)
