import logging

from odoo import _, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    arba_cit = fields.Char(
        related="company_id.arba_cit",
        readonly=False,
    )
    show_reversal_moves_in_receipts = fields.Boolean(
        compute="_compute_show_reversal_moves_in_receipts",
        inverse="_inverse_show_reversal_moves_in_receipts",
    )

    def _compute_show_reversal_moves_in_receipts(self):
        for record in self:
            report = self.env.ref("l10n_ar_tax.report_payment_receipt_reversal_moves", raise_if_not_found=False)
            record.show_reversal_moves_in_receipts = report and report.sudo().active

    def _inverse_show_reversal_moves_in_receipts(self):
        report = self.env.ref("l10n_ar_tax.report_payment_receipt_reversal_moves", raise_if_not_found=False)
        if not report:
            return
        report.sudo().active = self.show_reversal_moves_in_receipts

    def l10n_ar_arba_cit_test(self):
        self.ensure_one()
        cuit = self.company_id.partner_id.ensure_vat()
        _logger.info("Getting ARBA data for cuit %s" % (cuit))
        try:
            self.company_id.arba_consultar_contribuyente(
                cuit,
                fields.Date.start_of(fields.Date.today(), "month"),
                fields.Date.end_of(fields.Date.today(), "month"),
            )
        except Exception as exp:
            raise UserError(_("Could not connect to ARBA: %s") % str(exp))

        cit_company = self.company_id._l10n_ar_get_same_cuit_company_with("arba_cit")
        if cit_company != self.company_id:
            raise UserError(self.env._("Connection was successful with the CIT of company %s", cit_company.name))
        raise UserError(_("Connection was successful"))
