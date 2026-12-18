from unittest.mock import patch

from dateutil.relativedelta import relativedelta
from odoo import Command, fields
from odoo.addons.l10n_ar_withholding.tests.test_withholding_ar_ri import TestArWithholdingArRi
from odoo.tests import Form, tagged


@tagged("-at_install", "post_install")
class TestCreditNotePerceptionRules(TestArWithholdingArRi):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_param("l10n_ar_tax.credit_note_perception_rules", "True")
        # First day of a month, so each refund falls in a known monthly period after the invoice
        cls.invoice_date = fields.Date.today().replace(day=1) - relativedelta(months=6)
        company_id = cls.env.company.id
        cls.perc_caba = cls.env.ref("account.%i_ri_tax_percepcion_iibb_caba_aplicada" % company_id).copy(
            {"amount_type": "percent", "amount": 1, "l10n_ar_state_id": cls.env.ref("base.state_ar_c").id}
        )
        cls.perc_arba = cls.env.ref("account.%i_ri_tax_percepcion_iibb_ba_aplicada" % company_id).copy(
            {"amount_type": "percent", "amount": 1, "l10n_ar_state_id": cls.env.ref("base.state_ar_b").id}
        )
        cls.perc_cordoba = cls.env.ref("account.%i_ri_tax_percepcion_iibb_co_aplicada" % company_id).copy(
            {"amount_type": "percent", "amount": 1, "l10n_ar_state_id": cls.env.ref("base.state_ar_x").id}
        )
        cls.perceptions = cls.perc_caba | cls.perc_arba
        cls.fiscal_position = cls.env["account.fiscal.position"].create(
            {
                "name": "Percepciones CABA + ARBA + Córdoba",
                "l10n_ar_tax_ids": [
                    Command.create({"default_tax_id": tax.id, "tax_type": "perception"})
                    for tax in cls.perceptions | cls.perc_cordoba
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
        for tax in cls.perceptions | cls.perc_cordoba:
            cls.env["l10n_ar.partner.tax"].create(
                {"tax_id": tax.id, "partner_id": cls.partner.id, "company_id": company_id}
            )
        cls.invoice = cls._create_document("out_invoice", cls.invoice_date)
        cls.invoice.action_post()

    @classmethod
    def _create_document(cls, move_type, date, taxes=None, sale_line=None, quantity=1.0, fiscal_position=True):
        """Without a date the document gets none (the date defaults to today); 'sale_line' links its line to a sale."""
        line_vals = {
            "product_id": cls.product_a.id,
            "price_unit": 1000.0,
            "quantity": quantity,
            "tax_ids": [Command.set((cls.tax_21 | (cls.perceptions if taxes is None else taxes)).ids)],
        }
        if sale_line:
            line_vals["sale_line_ids"] = [Command.set(sale_line.ids)]
        vals = {
            "move_type": move_type,
            "partner_id": cls.partner.id,
            "fiscal_position_id": cls.fiscal_position.id if fiscal_position else False,
            "invoice_line_ids": [Command.create(line_vals)],
        }
        if date:
            vals.update({"invoice_date": date, "date": date})
        return cls.env["account.move"].create(vals)

    def _reverse_invoice(self, months_after, price_unit=None, invoice=None, quantity=None):
        """Reverse the invoice and, for a partial refund, edit the price (and quantity) as the form would."""
        invoice = invoice or self.invoice
        refund_date = self.invoice_date + relativedelta(months=months_after)
        wizard = (
            self.env["account.move.reversal"]
            .with_context(active_ids=invoice.ids, active_model="account.move")
            .create({"reason": "Devolución", "journal_id": invoice.journal_id.id, "date": refund_date})
        )
        refund = self.env["account.move"].browse(wizard.refund_moves()["res_id"])
        if price_unit:
            line = refund.invoice_line_ids
            vals = {"price_unit": price_unit} | ({"quantity": quantity} if quantity else {})
            refund.write({"invoice_line_ids": [Command.update(line.id, vals)]})
        return refund

    def _manual_refund(self, months_after):
        return self._create_document("out_refund", self.invoice_date + relativedelta(months=months_after))

    def _reverse_invoice_without_arba(self):
        """Reverse an invoice whose ARBA perception was removed by hand."""
        invoice = self._create_document("out_invoice", self.invoice_date, taxes=self.perc_caba)
        invoice.action_post()
        return self._reverse_invoice(1, invoice=invoice)

    def test_credit_note_perceptions_by_jurisdiction(self):
        """AGIP and ARBA perceptions only stay on credit notes that fully refund an invoice, as the invoice had them;
        AGIP only up to the 2 monthly periods after it. VAT is never touched and the tax lines follow the line taxes.
        """
        cases = [
            (
                "NC total en el segundo período siguiente: AGIP y ARBA",
                lambda: self._reverse_invoice(2),
                self.perceptions,
            ),
            ("NC total en el tercer período siguiente: solo ARBA", lambda: self._reverse_invoice(3), self.perc_arba),
            (
                "NC parcial: sin percepciones",
                lambda: self._reverse_invoice(1, price_unit=500.0),
                self.perc_caba.browse(),
            ),
            (
                "NC por el mismo importe con el doble de unidades a mitad de precio: no anula la factura",
                lambda: self._reverse_invoice(1, price_unit=500.0, quantity=2.0),
                self.perc_caba.browse(),
            ),
            (
                "NC total de una factura sin ARBA: no la agrega",
                self._reverse_invoice_without_arba,
                self.perc_caba,
            ),
            (
                "NC manual sin factura que anule: sin percepciones",
                lambda: self._manual_refund(1),
                self.perc_caba.browse(),
            ),
        ]
        for label, create_refund, expected in cases:
            with self.subTest(label):
                refund = create_refund()
                self.assertEqual(refund.invoice_line_ids.tax_ids & self.perceptions, expected)
                self.assertIn(self.tax_21, refund.invoice_line_ids.tax_ids)
                self.assertEqual(refund.line_ids.tax_line_id & self.perceptions, expected)

        with self.subTest("NC total de una factura con percepciones en una sola línea: las respeta por línea"):
            invoice = self._create_document("out_invoice", self.invoice_date)
            invoice.invoice_line_ids = [
                Command.create(
                    {"product_id": self.product_b.id, "price_unit": 500.0, "tax_ids": [Command.set(self.tax_21.ids)]}
                )
            ]
            invoice.action_post()
            refund = self._reverse_invoice(1, invoice=invoice)
            for product, expected in ((self.product_a, self.perceptions), (self.product_b, self.perc_caba.browse())):
                line = refund.invoice_line_ids.filtered(lambda x, product=product: x.product_id == product)
                self.assertEqual(line.tax_ids & self.perceptions, expected)
            self.assertEqual(refund.line_ids.tax_line_id & self.perceptions, self.perceptions)
            # 1% over the 1000 of the product A line only
            caba_amount = sum(refund.line_ids.filtered(lambda x: x.tax_line_id == self.perc_caba).mapped("balance"))
            self.assertAlmostEqual(abs(caba_amount), 10.0)

        with self.subTest("Las percepciones de otras jurisdicciones (Córdoba) quedan igual que sin el parámetro"):
            taxes = self.perceptions | self.perc_cordoba
            invoice = self._create_document("out_invoice", self.invoice_date, taxes=taxes)
            invoice.action_post()
            refunds = {
                "total": lambda: self._reverse_invoice(1, invoice=invoice),
                "parcial": lambda: self._reverse_invoice(1, price_unit=500.0, invoice=invoice),
                "manual": lambda: self._create_document("out_refund", self.invoice_date, taxes=taxes),
            }
            for kind, create_refund in refunds.items():
                cordoba = {}
                for flag in ("False", "True"):
                    self.env["ir.config_parameter"].sudo().set_param("l10n_ar_tax.credit_note_perception_rules", flag)
                    cordoba[flag] = create_refund().invoice_line_ids.tax_ids & self.perc_cordoba
                self.assertEqual(cordoba["True"], cordoba["False"], kind)
            self.assertTrue(cordoba["True"], "the manual credit note keeps the Córdoba perception")

        with self.subTest("Desde el formulario, pasar la fecha al tercer período siguiente quita AGIP"):
            refund = self._reverse_invoice(1)
            with Form(refund) as refund_form:
                refund_form.invoice_date = self.invoice_date + relativedelta(months=3)
                # Before saving: the onchange already applied the rules
                with refund_form.invoice_line_ids.edit(0) as line_form:
                    self.assertNotIn(self.perc_caba, line_form.tax_ids)
                    self.assertIn(self.perc_arba, line_form.tax_ids)
            self.assertEqual(refund.invoice_line_ids.tax_ids & self.perceptions, self.perc_arba)
            self.assertEqual(refund.line_ids.tax_line_id & self.perceptions, self.perc_arba)

        with self.subTest("Sin el parámetro, la NC manual conserva las percepciones"):
            self.env["ir.config_parameter"].sudo().set_param("l10n_ar_tax.credit_note_perception_rules", "False")
            refund = self._manual_refund(1)
            self.assertEqual(refund.invoice_line_ids.tax_ids & self.perceptions, self.perceptions)
            self.assertEqual(refund.line_ids.tax_line_id & self.perceptions, self.perceptions)

    def test_credit_note_keeps_manual_taxes_of_other_jurisdictions(self):
        """Editing the lines of a manual credit note does not bring back the perceptions of other jurisdictions that
        the user removed, and AGIP/ARBA are removed even if the fiscal position has no perceptions.
        """
        taxes = self.perceptions | self.perc_cordoba
        refund = self._create_document("out_refund", self.invoice_date + relativedelta(months=1), taxes=taxes)
        self.assertEqual(refund.invoice_line_ids.tax_ids & self.perc_cordoba, self.perc_cordoba)
        line = refund.invoice_line_ids
        refund.write({"invoice_line_ids": [Command.update(line.id, {"tax_ids": [Command.set(self.tax_21.ids)]})]})
        self.assertFalse(refund.invoice_line_ids.tax_ids & self.perc_cordoba)

        refund = self._create_document("out_refund", self.invoice_date + relativedelta(months=1), fiscal_position=False)
        self.assertFalse(refund.invoice_line_ids.tax_ids & self.perceptions)
        self.assertFalse(refund.line_ids.tax_line_id & self.perceptions)

    def test_credit_note_keeps_manual_agip_arba(self):
        """The rules run again only when what they decide on changes: an AGIP/ARBA perception the user adds or
        removes by hand is kept when editing other things and when posting."""
        with self.subTest("NC parcial: la percepción agregada a mano queda, también al validarla"):
            refund = self._reverse_invoice(1, price_unit=500.0)
            self.assertFalse(refund.invoice_line_ids.tax_ids & self.perceptions)
            line = refund.invoice_line_ids
            refund.write(
                {"invoice_line_ids": [Command.update(line.id, {"tax_ids": [Command.link(self.perc_caba.id)]})]}
            )
            refund.write({"invoice_line_ids": [Command.update(line.id, {"name": "Otra descripción"})]})
            self.assertEqual(refund.invoice_line_ids.tax_ids & self.perceptions, self.perc_caba)
            refund.action_post()
            self.assertEqual(refund.invoice_line_ids.tax_ids & self.perceptions, self.perc_caba)
            self.assertEqual(refund.line_ids.tax_line_id & self.perceptions, self.perc_caba)

        with self.subTest("NC total: la percepción quitada a mano no vuelve"):
            refund = self._reverse_invoice(1)
            line = refund.invoice_line_ids
            refund.write(
                {"invoice_line_ids": [Command.update(line.id, {"tax_ids": [Command.unlink(self.perc_arba.id)]})]}
            )
            self.assertEqual(refund.invoice_line_ids.tax_ids & self.perceptions, self.perc_caba)

        with self.subTest("Si la NC pasa de parcial a total, las reglas vuelven a aplicarse"):
            refund = self._reverse_invoice(1, price_unit=500.0)
            line = refund.invoice_line_ids
            refund.write({"invoice_line_ids": [Command.update(line.id, {"price_unit": 1000.0})]})
            self.assertEqual(refund.invoice_line_ids.tax_ids & self.perceptions, self.perceptions)
            self.assertEqual(refund.line_ids.tax_line_id & self.perceptions, self.perceptions)

    def test_total_credit_note_after_partial_one_debited_back(self):
        """An invoice with a partial credit note (e.g. a commission) that is cancelled with a debit note can still be
        fully refunded, with its perceptions; without the debit note, it cannot."""
        if "debit_origin_id" not in self.env["account.move"]._fields:
            self.skipTest("account_debit_note is not installed")
        invoice = self._create_document("out_invoice", self.invoice_date)
        invoice.action_post()
        commission = self._reverse_invoice(1, price_unit=100.0, invoice=invoice)
        commission.action_post()
        with self.subTest("Con la NC de comisión vigente: no es anulación total"):
            refund = self._reverse_invoice(1, invoice=invoice)
            self.assertFalse(refund.invoice_line_ids.tax_ids & self.perceptions)
            self.assertIn("No anula totalmente", refund.l10n_ar_credit_note_perception_info)
            refund.button_cancel()

        debit = self._create_document("out_invoice", self.invoice_date + relativedelta(months=1), taxes=self.tax_21)
        debit.write(
            {
                "debit_origin_id": commission.id,
                "invoice_line_ids": [Command.update(debit.invoice_line_ids.id, {"price_unit": 100.0})],
            }
        )
        debit.action_post()
        with self.subTest("Con la NC de comisión anulada por una ND: anulación total con percepciones"):
            refund = self._reverse_invoice(1, invoice=invoice)
            self.assertEqual(refund.invoice_line_ids.tax_ids & self.perceptions, self.perceptions)
            self.assertIn("Anula totalmente", refund.l10n_ar_credit_note_perception_info)

    def test_credit_note_perception_info(self):
        """The credit note explains what the rules decided."""
        self.assertIn("Anula totalmente", self._reverse_invoice(1).l10n_ar_credit_note_perception_info)
        self.assertIn("fuera del plazo de AGIP", self._reverse_invoice(3).l10n_ar_credit_note_perception_info)
        partial = self._reverse_invoice(1, price_unit=500.0)
        self.assertIn("No anula totalmente", partial.l10n_ar_credit_note_perception_info)
        self.assertNotIn("cargada a mano", partial.l10n_ar_credit_note_perception_info)
        line = partial.invoice_line_ids
        partial.write({"invoice_line_ids": [Command.update(line.id, {"tax_ids": [Command.link(self.perc_arba.id)]})]})
        self.assertIn("cargada a mano", partial.l10n_ar_credit_note_perception_info)
        self.env["ir.config_parameter"].sudo().set_param("l10n_ar_tax.credit_note_perception_rules", "False")
        self.assertFalse(self._reverse_invoice(1).l10n_ar_credit_note_perception_info)

    def test_credit_note_manual_does_not_look_for_agip_arba(self):
        """On a credit note the rules decide AGIP and ARBA, so the recompute does not look them up (padron)."""
        refund = self._manual_refund(1)
        fiscal_position_model = type(self.env["account.fiscal.position"])
        add_taxes = fiscal_position_model._l10n_ar_add_taxes
        with patch.object(fiscal_position_model, "_l10n_ar_add_taxes", autospec=True, side_effect=add_taxes) as spy:
            refund.invoice_date = self.invoice_date + relativedelta(months=2)
        self.assertTrue(spy.called)
        for call in spy.call_args_list:
            self.assertEqual(call.kwargs["exclude_jurisdictions"], ("901", "902"))
        self.assertEqual(refund.invoice_line_ids.tax_ids & self.perc_cordoba, self.perc_cordoba)

    def test_credit_note_keeps_taxes_that_are_not_perceptions(self):
        """A tax of CABA that is not an IIBB perception is not touched by the rules."""
        other_tax = self.tax_21.copy(
            {"name": "Otro impuesto CABA", "l10n_ar_state_id": self.perc_caba.l10n_ar_state_id.id}
        )
        refund = self._create_document(
            "out_refund", self.invoice_date + relativedelta(months=1), taxes=self.perceptions | other_tax
        )
        self.assertIn(other_tax, refund.invoice_line_ids.tax_ids)
        self.assertFalse(refund.invoice_line_ids.tax_ids & self.perceptions)

    def test_reversal_with_section_and_line_without_product(self):
        """Sections and lines without product are not matched to a line of the invoice: they get no perceptions."""
        invoice = self._create_document("out_invoice", self.invoice_date)
        invoice.invoice_line_ids = [
            Command.create({"display_type": "line_section", "name": "Sección"}),
            Command.create(
                {
                    "name": "Sin producto",
                    "price_unit": 500.0,
                    "tax_ids": [Command.set((self.tax_21 | self.perc_arba).ids)],
                }
            ),
        ]
        invoice.action_post()
        refund = self._reverse_invoice(1, invoice=invoice)
        section = refund.invoice_line_ids.filtered(lambda x: x.display_type == "line_section")
        no_product = refund.invoice_line_ids.filtered(lambda x: x.display_type == "product" and not x.product_id)
        self.assertFalse(section.tax_ids)
        self.assertFalse(no_product.tax_ids & self.perceptions)
        product_line = refund.invoice_line_ids.filtered("product_id")
        self.assertEqual(product_line.tax_ids & self.perceptions, self.perceptions)

    def test_reversal_does_not_look_for_new_perceptions(self):
        """The perceptions of a reversal come from the reversed invoice: the partner taxes (and the padron
        webservices) are not looked up."""
        fiscal_position_model = type(self.env["account.fiscal.position"])
        add_taxes = fiscal_position_model._l10n_ar_add_taxes
        with patch.object(fiscal_position_model, "_l10n_ar_add_taxes", autospec=True, side_effect=add_taxes) as spy:
            refund = self._reverse_invoice(1)
        spy.assert_not_called()
        self.assertEqual(refund.invoice_line_ids.tax_ids & self.perceptions, self.perceptions)

    def test_reverse_and_create_invoice_out_of_period(self):
        """'Revertir y crear factura' with AGIP out of period: the credit note has no AGIP, so the invoice keeps a
        balance equal to that perception."""
        wizard = (
            self.env["account.move.reversal"]
            .with_context(active_ids=self.invoice.ids, active_model="account.move")
            .create(
                {
                    "reason": "Corrección",
                    "journal_id": self.invoice.journal_id.id,
                    "date": self.invoice_date + relativedelta(months=3),
                }
            )
        )
        wizard.modify_moves()
        refund = self.invoice.reversal_move_ids
        self.assertEqual(refund.state, "posted")
        self.assertEqual(refund.invoice_line_ids.tax_ids & self.perceptions, self.perc_arba)
        self.assertEqual(self.invoice.payment_state, "partial")
        # 1% of the 1000 of the line
        self.assertAlmostEqual(self.invoice.amount_residual, 10.0)

    def _sale_line(self):
        if "sale_line_ids" not in self.env["account.move.line"]._fields:
            self.skipTest("sale is not installed")
        order = self.env["sale.order"].create(
            {
                "partner_id": self.partner.id,
                "order_line": [
                    Command.create({"product_id": self.product_a.id, "product_uom_qty": 1.0, "price_unit": 1000.0})
                ],
            }
        )
        return order.order_line

    def _sale_credit_note(self, sale_line):
        """Credit note as the sale creates it for a return: an invoice with negative amounts, switched afterwards,
        with no date and not linked to the invoice it refunds."""
        credit_note = self._create_document("out_invoice", False, sale_line=sale_line, quantity=-1.0)
        credit_note.action_switch_move_type()
        self.assertEqual(credit_note.move_type, "out_refund")
        self.assertFalse(credit_note.reversed_entry_id)
        self.assertFalse(credit_note.invoice_date)
        return credit_note

    def test_credit_note_from_sale_without_date(self):
        """A credit note created from a sale has no date: it is evaluated as of today, without setting the date, and it
        takes the perceptions of the latest invoice of its sale lines."""
        sale_line = self._sale_line()
        old_invoice = self._create_document("out_invoice", self.invoice_date, sale_line=sale_line)
        old_invoice.action_post()
        credit_note = self._sale_credit_note(sale_line)
        with self.subTest("Only an invoice out of the AGIP period: no AGIP"):
            self.assertEqual(credit_note.invoice_line_ids.tax_ids & self.perceptions, self.perc_arba)
            self.assertEqual(credit_note.line_ids.tax_line_id & self.perceptions, self.perc_arba)
            self.assertIn(self.tax_21, credit_note.invoice_line_ids.tax_ids)

        with self.subTest("The latest invoice decides, not the oldest one"):
            last_month = fields.Date.today().replace(day=1) - relativedelta(months=1)
            last_invoice = self._create_document("out_invoice", last_month, sale_line=sale_line)
            last_invoice.action_post()
            credit_note = self._sale_credit_note(sale_line)
            self.assertEqual(credit_note.invoice_line_ids.tax_ids & self.perceptions, self.perceptions)
            self.assertEqual(credit_note.line_ids.tax_line_id & self.perceptions, self.perceptions)

        with self.subTest("An invoice that already has a posted credit note is not picked again"):
            self._reverse_invoice(5, invoice=last_invoice).action_post()
            credit_note = self._sale_credit_note(sale_line)
            self.assertEqual(credit_note.invoice_line_ids.tax_ids & self.perceptions, self.perc_arba)
