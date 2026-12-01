from odoo import Command, fields
from odoo.addons.l10n_ar.tests.common import TestArCommon
from odoo.exceptions import ValidationError
from odoo.tests import tagged

FORMULA = """
if partner.empleador_padron and partner.industry_id.name == 'Limpieza':
    aliquot = 0.06
elif partner.empleador_padron:
    aliquot = 0.01
"""


@tagged("-at_install", "post_install")
class TestPythonFormula(TestArCommon):
    """A withholding line with a python formula picks the aliquot from the partner.

    The real SUSS formula reads the cleaning activity from ``actividades_padron``, which lives in an enterprise
    module this one does not depend on, so here it is read from ``industry_id``:
    same formula, different partners, different aliquots.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.company_ri
        tax_group = cls.env["account.tax.group"].create(
            {"name": "Ret. SUSS (test)", "country_id": cls.env.ref("base.ar").id, "company_id": company.id}
        )
        cls.suss_tax = cls.env.ref("account.%i_ex_tax_withholding_vat_applied" % company.id).copy(
            {"name": "Retención SUSS (test)", "amount": 0.0, "tax_group_id": tax_group.id, "active": True}
        )
        cls.fiscal_position = cls.env["account.fiscal.position"].create(
            {
                "name": "SUSS (test)",
                "company_id": company.id,
                "l10n_ar_tax_ids": [
                    Command.create(
                        {
                            "default_tax_id": cls.suss_tax.id,
                            "tax_type": "withholding",
                            "webservice": "python_formula",
                            "python_formula": FORMULA,
                        }
                    )
                ],
            }
        )
        cleaning = cls.env["res.partner.industry"].create({"name": "Limpieza"})
        Partner = cls.env["res.partner"]
        cls.employer = Partner.create({"name": "Employer", "is_company": True, "empleador_padron": True})
        cls.other_employer = Partner.create({"name": "Other employer", "is_company": True, "empleador_padron": True})
        cls.cleaning_employer = Partner.create(
            {"name": "Cleaning employer", "is_company": True, "empleador_padron": True, "industry_id": cleaning.id}
        )
        cls.not_employer = Partner.create({"name": "Not employer", "is_company": True})
        cls.date = fields.Date.from_string("2026-11-15")

    def _withholdings(self, partner):
        return self.fiscal_position._l10n_ar_add_taxes(partner, self.company_ri, self.date, "withholding")

    def test_formula_picks_aliquot_by_partner(self):
        with self.subTest("an employer is withheld 1%"):
            tax = self._withholdings(self.employer)
            self.assertEqual(len(tax), 1)
            self.assertEqual(tax.amount, 1.0)
            self.assertEqual(tax.tax_group_id, self.suss_tax.tax_group_id)
            self.assertNotEqual(tax, self.suss_tax)

        with self.subTest("a cleaning employer is withheld 6%"):
            cleaning_tax = self._withholdings(self.cleaning_employer)
            self.assertEqual(len(cleaning_tax), 1)
            self.assertEqual(cleaning_tax.amount, 6.0)
            self.assertNotEqual(cleaning_tax, tax)

        with self.subTest("a partner that is not an employer is not withheld"):
            self.assertFalse(self._withholdings(self.not_employer))

        with self.subTest("two employers share the same 1% tax"):
            taxes_before = self.env["account.tax"].with_context(active_test=False).search_count([])
            self.assertEqual(self._withholdings(self.other_employer), tax)
            self.assertEqual(self.env["account.tax"].with_context(active_test=False).search_count([]), taxes_before)

        with self.subTest("the formula is evaluated on the commercial partner"):
            contact = self.env["res.partner"].create({"name": "Contact", "parent_id": self.cleaning_employer.id})
            self.assertEqual(self._withholdings(contact), cleaning_tax)

        with self.subTest("the formula receives the payment"):
            fp_tax = self.fiscal_position.l10n_ar_tax_ids
            fp_tax.python_formula = "aliquot = 0.03 if payment and payment.amount == 1234 else 0"
            payment = self.env["account.payment"].new(
                {"payment_type": "outbound", "partner_type": "supplier", "amount": 1234}
            )
            add_taxes = self.fiscal_position._l10n_ar_add_taxes
            self.assertEqual(
                add_taxes(self.not_employer, self.company_ri, self.date, "withholding", payment=payment).amount, 3.0
            )
            self.assertFalse(add_taxes(self.not_employer, self.company_ri, self.date, "withholding"))

    def test_formula_only_for_withholding(self):
        fiscal_position = self.env["account.fiscal.position"].create(
            {"name": "Formula", "company_id": self.company_ri.id}
        )
        line_vals = {"fiscal_position_id": fiscal_position.id, "webservice": "python_formula"}
        FpTax = self.env["account.fiscal.position.l10n_ar_tax"]

        with self.subTest("a withholding line with a formula can be saved"):
            line = FpTax.create(dict(line_vals, default_tax_id=self.suss_tax.id, tax_type="withholding"))
            self.assertEqual(line.webservice, "python_formula")

        with self.subTest("a perception line with a formula cannot be saved"):
            perception = self.env.ref("account.%i_ri_tax_percepcion_iibb_caba_aplicada" % self.company_ri.id)
            with self.assertRaises(ValidationError):
                FpTax.create(dict(line_vals, default_tax_id=perception.id, tax_type="perception"))
