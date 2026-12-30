"""
Tests del monto mínimo de base en percepciones de venta AR
(`l10n_ar_base_minimum_threshold`, ver l10n_ar_tax/models/account_tax.py).

La base se evalúa por documento y por impuesto, en moneda de la compañía: se suman
las bases de las líneas que llevan la percepción (las que no la llevan no suman); si
la suma no supera el umbral, la percepción es 0; si lo supera, se calcula sobre la
base completa.

Casos (alícuota 3%, umbral 300000):
    1. Base 301000 (> umbral) → percepción 9030.
    2. Base 299000 (< umbral) → percepción 0.
    3. Sin umbral configurado (0) → percepción normal aunque la base sea baja.
    4. Dos líneas de 200000 con la percepción + dos líneas sin ella → percepción
       sobre 400000.
    5. Factura en USD con nominal < umbral pero convertido > umbral → percibe.
    6. Factura en USD cuyo valor convertido no llega al umbral → no percibe.
    7. Dos líneas con percepción de 180000 con 5% de descuento y dos líneas sin
       percepción con 10% de descuento → percepción sobre 342000.

En una factura validada o cancelada los totales (widget y PDF) muestran lo
contabilizado aunque después cambie el umbral:
    8. Validada con percepción, después se sube el umbral → sigue la percepción.
    9. Validada sin percepción, después se saca el umbral → sigue sin percepción.
   10. Igual que 8, con la factura cancelada.

Al editar un importe en la conciliación bancaria el core borra el apunte y recalcula
los impuestos con las líneas base que ya no existen:
   11. Con las líneas borradas el recálculo no falla y se evalúa el umbral vigente.
"""

from odoo import Command
from odoo.addons.l10n_ar.tests.common import TestArCommon
from odoo.addons.l10n_ar_tax.tests.common import SingleChartMixin
from odoo.tests import tagged


@tagged("-at_install", "post_install")
class TestPerceptionBaseMinimumThreshold(SingleChartMixin, TestArCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        # Percepción de venta con alícuota fija 3%. Usamos un impuesto propio y no la
        # percepción CABA "aplicada" de demo (que tiene amount=0 y resuelve su alícuota
        # vía padrón) para fijar la alícuota y aislar el gate por base mínima.
        perception_group = cls.env.ref(
            "account.%i_ri_tax_percepcion_iibb_caba_aplicada" % cls.env.company.id
        ).tax_group_id
        cls.perception_tax = cls.env["account.tax"].create(
            {
                "name": "Test Percepción IIBB 3%",
                "amount": 3.0,
                "amount_type": "percent",
                "type_tax_use": "sale",
                "country_id": cls.env.ref("base.ar").id,
                "company_id": cls.company_ri.id,
                "tax_group_id": perception_group.id,
            }
        )

        # 1 USD = 1000 ARS desde el 01/01/2025 (las facturas de los tests son del 15/01).
        cls.usd = cls.setup_other_currency("USD", rates=[("2025-01-01", 0.001)])

    def _post_invoice(self, lines, currency=None):
        """Crea y confirma una factura de cliente.

        :param lines: lista de tuplas (price_unit, lleva_percepcion[, descuento_%]). La
                      línea siempre lleva IVA 21%; la base de la percepción es el neto.
        :param currency: moneda de la factura (default: la de la compañía).
        """
        invoice = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.res_partner_adhoc.id,
                "company_id": self.company_ri.id,
                "currency_id": (currency or self.company_ri.currency_id).id,
                "invoice_date": "2025-01-15",
                "date": "2025-01-15",
                "invoice_line_ids": [
                    Command.create(
                        {
                            "product_id": self.service_iva_21.id,
                            "quantity": 1,
                            "price_unit": price_unit,
                            "discount": discount[0] if discount else 0.0,
                            "tax_ids": [
                                Command.set(
                                    (
                                        self.tax_21
                                        + (self.perception_tax if with_perception else self.env["account.tax"])
                                    ).ids
                                )
                            ],
                        }
                    )
                    for price_unit, with_perception, *discount in lines
                ],
            }
        )
        invoice.action_post()
        return invoice

    def _perception_amount(self, lines, currency=None):
        """Monto de percepción de la factura confirmada, en la moneda de la factura."""
        invoice = self._post_invoice(lines, currency=currency)
        perception_lines = invoice.line_ids.filtered(lambda line: line.tax_line_id == self.perception_tax)
        return abs(sum(perception_lines.mapped("amount_currency")))

    def test_01_base_above_threshold(self):
        """Base 301000 > umbral 300000 → percepción sobre la base completa: 9030."""
        self.perception_tax.l10n_ar_base_minimum_threshold = 300000
        self.assertAlmostEqual(self._perception_amount([(301000.0, True)]), 9030.0, places=2)

    def test_02_base_below_threshold(self):
        """Base 299000 < umbral 300000 → percepción 0."""
        self.perception_tax.l10n_ar_base_minimum_threshold = 300000
        self.assertAlmostEqual(self._perception_amount([(299000.0, True)]), 0.0, places=2)

    def test_03_no_threshold_perceives_normally(self):
        """Sin umbral configurado (0), una base baja igual percibe: 1000 * 3% = 30."""
        self.perception_tax.l10n_ar_base_minimum_threshold = 0
        self.assertAlmostEqual(self._perception_amount([(1000.0, True)]), 30.0, places=2)

    def test_04_base_is_aggregated_only_over_lines_with_the_tax(self):
        """Dos líneas de 200000 con la percepción (ninguna supera el umbral por sí sola,
        la suma sí) y dos líneas sin la percepción → percepción sobre 400000 = 12000."""
        self.perception_tax.l10n_ar_base_minimum_threshold = 300000
        amount = self._perception_amount([(200000.0, True), (200000.0, True), (500000.0, False), (500000.0, False)])
        self.assertAlmostEqual(amount, 12000.0, places=2)

    def test_05_foreign_currency_converted_base_above_threshold(self):
        """500 USD = 500000 ARS: el nominal no llega al umbral pero el convertido sí
        (el umbral está en moneda de la compañía) → percibe 500 * 3% = 15 USD."""
        self.perception_tax.l10n_ar_base_minimum_threshold = 300000
        self.assertAlmostEqual(self._perception_amount([(500.0, True)], currency=self.usd), 15.0, places=2)

    def test_06_foreign_currency_converted_base_below_threshold(self):
        """200 USD = 200000 ARS < umbral 300000 ARS → percepción 0."""
        self.perception_tax.l10n_ar_base_minimum_threshold = 300000
        self.assertAlmostEqual(self._perception_amount([(200.0, True)], currency=self.usd), 0.0, places=2)

    def test_07_base_with_discounts(self):
        """Dos líneas con percepción de 180000 con 5% de descuento (171000 cada una) y
        dos líneas sin percepción con 10% de descuento.

        La base del régimen es la neta de descuentos y solo de las líneas que llevan el
        impuesto: 342000 > umbral 300000 → percepción 342000 * 3% = 10260."""
        self.perception_tax.l10n_ar_base_minimum_threshold = 300000
        amount = self._perception_amount(
            [(180000.0, True, 5.0), (180000.0, True, 5.0), (100000.0, False, 10.0), (100000.0, False, 10.0)]
        )
        self.assertAlmostEqual(amount, 10260.0, places=2)

    def _assert_tax_totals_match_booked_total(self, invoice, expected_total):
        # `tax_totals` no se guarda: se fuerza el recálculo con la configuración actual.
        invoice.invalidate_recordset(["tax_totals"])
        self.assertAlmostEqual(invoice.amount_total, expected_total, places=2)
        self.assertAlmostEqual(invoice.tax_totals["total_amount_currency"], expected_total, places=2)

    def test_08_posted_keeps_booked_perception_when_threshold_raised(self):
        """Validada con percepción (301000 > 300000); se sube el umbral a 400000 → los
        totales siguen mostrando la percepción contabilizada: 301000 * 1.24 = 373240."""
        self.perception_tax.l10n_ar_base_minimum_threshold = 300000
        invoice = self._post_invoice([(301000.0, True)])
        self.perception_tax.l10n_ar_base_minimum_threshold = 400000
        self._assert_tax_totals_match_booked_total(invoice, 373240.0)

    def test_09_posted_keeps_no_perception_when_threshold_removed(self):
        """Validada sin percepción (299000 < 300000); se saca el umbral → los totales
        siguen sin percepción: 299000 * 1.21 = 361790."""
        self.perception_tax.l10n_ar_base_minimum_threshold = 300000
        invoice = self._post_invoice([(299000.0, True)])
        self.perception_tax.l10n_ar_base_minimum_threshold = 0
        self._assert_tax_totals_match_booked_total(invoice, 361790.0)

    def test_10_cancelled_keeps_booked_perception_when_threshold_raised(self):
        """Como el 8, con la factura cancelada: los apuntes de impuesto se conservan."""
        self.perception_tax.l10n_ar_base_minimum_threshold = 300000
        invoice = self._post_invoice([(301000.0, True)])
        invoice.button_cancel()
        self.assertEqual(invoice.state, "cancel")
        self.perception_tax.l10n_ar_base_minimum_threshold = 400000
        self._assert_tax_totals_match_booked_total(invoice, 373240.0)

    def test_11_base_lines_already_unlinked(self):
        """Las líneas base ya borradas no rompen el recálculo (widget de conciliación
        bancaria): se evalúa el umbral vigente, 301000 < 400000 → percepción en 0."""
        self.perception_tax.l10n_ar_base_minimum_threshold = 400000
        invoice = self._post_invoice([(301000.0, True)])
        invoice.button_draft()
        lines = invoice.invoice_line_ids
        AccountTax = self.env["account.tax"]
        base_lines = [AccountTax._prepare_base_line_for_taxes_computation(line) for line in lines]
        AccountTax._add_tax_details_in_base_lines(base_lines, invoice.company_id)
        lines.unlink()
        AccountTax._l10n_ar_apply_perception_base_threshold(base_lines, invoice.company_id)
        perception_data = [
            tax_data
            for base_line in base_lines
            for tax_data in base_line["tax_details"]["taxes_data"]
            if tax_data["tax"] == self.perception_tax
        ]
        self.assertTrue(perception_data)
        self.assertTrue(all(tax_data["tax_amount"] == 0.0 for tax_data in perception_data))
