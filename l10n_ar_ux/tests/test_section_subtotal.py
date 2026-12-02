from odoo.addons.l10n_ar.tests.common import TestArCommon
from odoo.fields import Command
from odoo.tests import tagged


@tagged("post_install", "-at_install")
class TestSectionSubtotal(TestArCommon):
    """The subtotal printed on a section must match the sum of the amounts printed on its lines."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.perception = cls.tax_perc_iibb.copy({"amount_type": "percent", "amount": 3.0})

    def _create_invoice_with_sections(self, partner, lines):
        return self._create_invoice_ar(
            partner_id=partner,
            invoice_line_ids=[
                Command.create({"sequence": sequence, **vals}) for sequence, vals in enumerate(lines, start=1)
            ],
        )

    def _product_line(self, price_unit, taxes=None):
        return {
            "product_id": self.product_iva_21.id,
            "price_unit": price_unit,
            "quantity": 1,
            "tax_ids": [Command.set((taxes or self.tax_21).ids)],
        }

    def _section(self, name, display_type="line_section"):
        return {"display_type": display_type, "name": name}

    def test_section_subtotal_vat_included(self):
        invoice = self._create_invoice_with_sections(
            self.partner_cf,
            [self._section("Section"), self._product_line(100.0), self._product_line(50.0)],
        )
        self.assertTrue(invoice._l10n_ar_include_vat())
        section = invoice.invoice_line_ids.filtered(lambda line: line.display_type == "line_section")
        self.assertEqual(section.get_section_subtotal(), 150.0)
        self.assertEqual(section._l10n_ar_get_section_subtotal(), 181.5)

    def test_section_subtotal_vat_detailed(self):
        invoice = self._create_invoice_with_sections(
            self.res_partner_adhoc,
            [self._section("Section"), self._product_line(100.0), self._product_line(50.0)],
        )
        self.assertFalse(invoice._l10n_ar_include_vat())
        section = invoice.invoice_line_ids.filtered(lambda line: line.display_type == "line_section")
        self.assertEqual(section._l10n_ar_get_section_subtotal(), 150.0)

    def test_section_subtotal_excludes_perceptions(self):
        invoice = self._create_invoice_with_sections(
            self.partner_cf,
            [self._section("Section"), self._product_line(100.0, self.tax_21 | self.perception)],
        )
        section = invoice.invoice_line_ids.filtered(lambda line: line.display_type == "line_section")
        self.assertEqual(section.get_section_total(), 124.0)
        self.assertEqual(section._l10n_ar_get_section_subtotal(), 121.0)

    def test_section_subtotal_with_subsections(self):
        invoice = self._create_invoice_with_sections(
            self.partner_cf,
            [
                self._section("Section"),
                self._product_line(100.0),
                self._section("Subsection", "line_subsection"),
                self._product_line(50.0),
            ],
        )
        section = invoice.invoice_line_ids.filtered(lambda line: line.display_type == "line_section")
        subsection = invoice.invoice_line_ids.filtered(lambda line: line.display_type == "line_subsection")
        self.assertEqual(section._l10n_ar_get_section_subtotal(), 181.5)
        self.assertEqual(subsection._l10n_ar_get_section_subtotal(), 60.5)
