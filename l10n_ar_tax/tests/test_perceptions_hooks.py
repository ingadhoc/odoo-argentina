from unittest.mock import patch

from odoo import Command, fields
from odoo.addons.l10n_ar_tax.models.res_company import ResCompany
from odoo.addons.l10n_ar_withholding.tests.test_withholding_ar_ri import TestArWithholdingArRi
from odoo.exceptions import UserError
from odoo.tests import tagged


@tagged("-at_install", "post_install")
class TestPerceptionsHooks(TestArWithholdingArRi):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company_id = cls.env.company.id
        cls.perc_caba = cls.env.ref("account.%i_ri_tax_percepcion_iibb_caba_aplicada" % company_id).copy(
            {"amount_type": "percent", "amount": 1, "l10n_ar_state_id": cls.env.ref("base.state_ar_c").id}
        )
        cls.perc_arba = cls.env.ref("account.%i_ri_tax_percepcion_iibb_ba_aplicada" % company_id).copy(
            {"amount_type": "percent", "amount": 1, "l10n_ar_state_id": cls.env.ref("base.state_ar_b").id}
        )
        cls.fiscal_position = cls.env["account.fiscal.position"].create(
            {
                "name": "Percepciones CABA + ARBA",
                "l10n_ar_tax_ids": [
                    Command.create({"default_tax_id": tax.id, "tax_type": "perception"})
                    for tax in cls.perc_caba | cls.perc_arba
                ],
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
            {"tax_id": cls.perc_caba.id, "partner_id": cls.partner.id, "company_id": company_id}
        )

    def _create_invoice(self):
        return self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.partner.id,
                "fiscal_position_id": self.fiscal_position.id,
                "invoice_date": fields.Date.today(),
                "invoice_line_ids": [
                    Command.create(
                        {
                            "product_id": self.product_a.id,
                            "price_unit": 1000.0,
                            "tax_ids": [Command.set(self.tax_21.ids)],
                        }
                    )
                ],
            }
        )

    def test_perception_tax_groups_default(self):
        groups = self.perc_caba.tax_group_id | self.perc_arba.tax_group_id
        self.assertEqual(self.fiscal_position._l10n_ar_perception_tax_groups(), groups)

    def test_perception_tax_groups_exclude_jurisdictions(self):
        caba_code = self.perc_caba.l10n_ar_state_id.jurisdiction_code
        groups = self.fiscal_position._l10n_ar_perception_tax_groups(exclude_jurisdictions=(caba_code,))
        self.assertEqual(groups, self.perc_arba.tax_group_id)

    def test_get_fp_tax_taxes_uses_partner_aliquot(self):
        fp_tax = self.fiscal_position.l10n_ar_tax_ids.filtered(lambda x: x.default_tax_id == self.perc_caba)
        taxes = self.fiscal_position._l10n_ar_get_fp_tax_taxes(
            fp_tax, self.partner, self.env.company, fields.Date.today(), "perception"
        )
        self.assertEqual(taxes, self.perc_caba)

    def test_add_taxes_excludes_jurisdictions(self):
        caba_code = self.perc_caba.l10n_ar_state_id.jurisdiction_code
        taxes = self.fiscal_position._l10n_ar_add_taxes(
            self.partner,
            self.env.company,
            fields.Date.today(),
            "perception",
            exclude_jurisdictions=(caba_code,),
        )
        self.assertNotIn(self.perc_caba, taxes)

    def test_can_load_test_data_by_default(self):
        # Call the base implementation: another module may override the hook in the database
        self.assertTrue(ResCompany._l10n_ar_can_load_test_data(self.env.company))

    def test_action_post_without_messages_posts(self):
        invoice = self._create_invoice()
        invoice.action_post()
        self.assertEqual(invoice.state, "posted")

    def test_action_post_asks_confirmation_from_a_button(self):
        invoice = self._create_invoice()
        confirm_model = type(self.env["l10n_ar.perceptions.confirm"])
        with (
            patch.object(type(self.fiscal_position), "_l10n_ar_check_perceptions", return_value=["Aviso"]),
            patch.object(confirm_model, "_is_button_call", return_value=True),
        ):
            action = invoice.action_post()
        self.assertEqual(action["res_model"], "l10n_ar.perceptions.confirm")
        self.assertEqual(invoice.state, "draft")
        wizard = self.env["l10n_ar.perceptions.confirm"].browse(action["res_id"])
        self.assertEqual(wizard.message, "Aviso")
        with patch.object(type(self.fiscal_position), "_l10n_ar_check_perceptions", return_value=["Aviso"]):
            wizard.action_confirm()
        self.assertEqual(invoice.state, "posted")

    def test_action_post_does_not_ask_outside_a_button(self):
        invoice = self._create_invoice()
        with patch.object(type(self.fiscal_position), "_l10n_ar_check_perceptions", return_value=["Aviso"]):
            invoice.action_post()
        self.assertEqual(invoice.state, "posted")

    def test_confirm_wizard_rejects_methods_not_allowed(self):
        wizard = self.env["l10n_ar.perceptions.confirm"].create(
            {"message": "x", "res_model": "res.partner", "res_ids": self.partner.ids, "method": "unlink"}
        )
        with self.assertRaises(UserError):
            wizard.action_confirm()
        self.assertTrue(self.partner.exists())
