##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
from odoo import api, fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    gross_income_jurisdiction_ids = fields.Many2many(
        related="partner_id.gross_income_jurisdiction_ids",
        readonly=False,
    )
    # TODO this field could be defined directly on l10n_ar_account_withholding
    arba_cit = fields.Char(
        "CIT ARBA",
        help="ARBA Tax Identification Key. A branch with the same CUIT that leaves it empty uses the one of its "
        "parent company.",
    )
    # la fecha de comienzo de actividades puede ser por cada punto de venta distinta, lo convertimos a related del
    # partner
    l10n_ar_afip_start_date = fields.Date(related="partner_id.start_date", string="Activities Start", readonly=False)
    l10n_ar_report_signature = fields.Image("Firma", copy=False, attachment=True)
    l10n_ar_report_signed_by = fields.Text("Aclaracion", copy=False)
    l10n_ar_invoice_report_ars_amount = fields.Boolean("Mostrar importe equivalente en ARS", default=False)

    @api.model_create_multi
    def create(self, vals_list):
        """New branches of an Argentinian company get "Taxes in company currency" disabled, like any AR company.

        Branches do not load a chart template, so without this they get the field default (True) and print the
        extra taxes box in ARS. The value of the parent company is not inherited on purpose.
        """
        for vals in vals_list:
            if vals.get("parent_id") and "display_invoice_tax_company_currency" not in vals:
                parent = self.browse(vals["parent_id"])
                if parent.account_fiscal_country_id.code == "AR":
                    vals["display_invoice_tax_company_currency"] = False
        return super().create(vals_list)

    def _l10n_ar_get_same_cuit_ancestors(self):
        """``self`` and its ancestors with the same CUIT, nearest first, up to the first break."""
        self.ensure_one()

        def cuit(company):
            vat = (company.vat or "").strip()
            return "" if vat == "/" else vat

        companies = self
        own_cuit = cuit(self.sudo())
        parent = self.sudo().parent_id
        while own_cuit and parent and cuit(parent) == own_cuit:
            companies |= self.browse(parent.id)
            parent = parent.parent_id
        return companies

    def _l10n_ar_get_same_cuit_company_with(self, field_name):
        """Nearest company of the same fiscal entity with ``field_name`` set, in sudo, or empty."""
        self.ensure_one()
        return self._l10n_ar_get_same_cuit_ancestors().sudo().filtered(field_name)[:1]

    @api.model
    def _l10n_ar_ux_hide_invoice_tax_company_currency(self):
        """Disable "Taxes in company currency" on Argentinian companies.

        Odoo adds this setting in 18.0 with default True, so every company gets it enabled on install or upgrade
        and the AR legal invoice report prints an extra taxes box in ARS on foreign currency invoices.
        """
        self.search([("account_fiscal_country_id.code", "=", "AR")]).write(
            {"display_invoice_tax_company_currency": False}
        )
