from odoo import Command, fields
from odoo.addons.l10n_ar_withholding.tests.test_withholding_ar_ri import TestArWithholdingArRi
from odoo.tests import tagged


@tagged("-at_install", "post_install")
class TestForeignCurrencyRounding(TestArWithholdingArRi):
    """Peso balances of a foreign currency invoice stay rounded when perceptions change on posting."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.company
        cls.usd = cls.env.ref("base.USD")
        cls.usd.active = True
        cls.env["res.currency.rate"].create(
            {"currency_id": cls.usd.id, "company_id": company.id, "name": fields.Date.today(), "rate": 0.001}
        )
        cls.perception = cls.env.ref("account.%i_ri_tax_percepcion_iibb_caba_aplicada" % company.id).copy(
            {"amount_type": "percent", "amount": 1, "l10n_ar_state_id": cls.env.ref("base.state_ar_c").id}
        )
        cls.fiscal_position = cls.env["account.fiscal.position"].create(
            {
                "name": "Percepciones CABA",
                "l10n_ar_tax_ids": [Command.create({"default_tax_id": cls.perception.id, "tax_type": "perception"})],
            }
        )
        cls.partner = cls.env["res.partner"].create(
            {
                "name": "Cliente CABA",
                "country_id": cls.env.ref("base.ar").id,
                "state_id": cls.env.ref("base.state_ar_c").id,
                "l10n_ar_afip_responsibility_type_id": cls.env.ref("l10n_ar.res_IVARI").id,
                "l10n_latam_identification_type_id": cls.env.ref("l10n_ar.it_cuit").id,
                "vat": "20055361682",
                "is_company": True,
            }
        )
        cls.env["l10n_ar.partner.tax"].create(
            {"tax_id": cls.perception.id, "partner_id": cls.partner.id, "company_id": company.id}
        )

    def _post_invoice(self, invoice_date=False):
        # The perception comes from the partner at posting time, so the lines are created without it
        invoice = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.partner.id,
                "fiscal_position_id": self.fiscal_position.id,
                "currency_id": self.usd.id,
                "invoice_date": invoice_date,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "product_id": self.product_a.id,
                            "price_unit": 14566.86,
                            "tax_ids": [Command.set(self.tax_21.ids)],
                        }
                    )
                ],
            }
        )
        invoice.action_post()
        return invoice

    def _assert_rounded(self, invoice):
        lines = invoice.line_ids.filtered(lambda x: x.tax_line_id or x.id in invoice.invoice_line_ids.ids)
        self.assertTrue(lines)
        for line in lines:
            self.assertEqual(line.balance, invoice.company_currency_id.round(line.amount_currency / line.currency_rate))

    def test_rounding_kept_when_perceptions_change_without_invoice_date(self):
        invoice = self._post_invoice()
        self.assertIn(self.perception, invoice.invoice_line_ids.tax_ids)
        self._assert_rounded(invoice)

    def test_rounding_kept_with_invoice_date(self):
        invoice = self._post_invoice(invoice_date=fields.Date.today())
        self._assert_rounded(invoice)
