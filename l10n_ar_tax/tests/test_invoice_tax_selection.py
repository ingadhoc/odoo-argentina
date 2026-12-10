from odoo import Command
from odoo.tests import tagged

from .common import L10nArTaxPaymentCommon


@tagged("post_install_l10n", "post_install", "-at_install")
class TestInvoiceTaxSelection(L10nArTaxPaymentCommon):
    """Argentine withholdings are applied on the payment: the tax selectors of an invoice do not offer them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company_id = cls.env.company.id
        cls.tax_no_gravado = cls.env.ref("account.%s_ri_tax_vat_no_gravado_compras" % company_id)
        cls.tax_perception_vat = cls.env.ref("account.%s_ri_tax_percepcion_iva_sufrida" % company_id)
        us = cls.env.ref("base.us")
        cls.foreign_withholding = cls.env["account.tax"].create(
            {
                "name": "Foreign withholding",
                "amount_type": "percent",
                "amount": -2,
                "type_tax_use": "purchase",
                "is_withholding_tax": True,
                "country_id": us.id,
                "tax_group_id": cls.env["account.tax.group"]
                .create({"name": "Foreign withholding", "country_id": us.id, "company_id": company_id})
                .id,
                "company_id": company_id,
                "invoice_repartition_line_ids": [
                    Command.create({"repartition_type": "base"}),
                    Command.create({"repartition_type": "tax", "account_id": cls.withholding_account.id}),
                ],
                "refund_repartition_line_ids": [
                    Command.create({"repartition_type": "base"}),
                    Command.create({"repartition_type": "tax", "account_id": cls.withholding_account.id}),
                ],
            }
        )
        cls.taxes = (
            cls.tax_earnings
            | cls.tax_iibb_untaxed
            | cls.tax_21_purchase
            | cls.tax_no_gravado
            | cls.tax_perception_vat
            | cls.foreign_withholding
        )

    def _selectable(self, **context):
        Tax = self.env["account.tax"].with_context(active_test=False, **context)
        domain = [("id", "in", self.taxes.ids)]
        searched = Tax.search(domain)
        name_searched = Tax.browse([tax_id for tax_id, _name in Tax.name_search("", domain, limit=None)])
        self.assertEqual(searched, name_searched)
        return searched

    def test_invoice_selection_hides_argentine_withholdings(self):
        self.assertEqual(
            self._selectable(invoice_tax_selection=True),
            self.tax_21_purchase | self.tax_no_gravado | self.tax_perception_vat | self.foreign_withholding,
        )

    def test_other_selections_keep_withholdings(self):
        self.assertEqual(self._selectable(), self.taxes)

    def test_invoice_line_selectors_ask_for_invoice_taxes(self):
        arch = self.env["account.move"].get_views([(False, "form")])["views"]["form"]["arch"]
        self.assertEqual(arch.count("'invoice_tax_selection': True"), 2)
