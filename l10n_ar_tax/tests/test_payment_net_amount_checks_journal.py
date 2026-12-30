from odoo import Command, fields
from odoo.addons.l10n_ar_tax.tests.common import SingleChartMixin
from odoo.addons.l10n_ar_withholding.tests.test_withholding_ar_ri import TestArWithholdingArRi
from odoo.tests import Form, tagged


@tagged("post_install_l10n", "post_install", "-at_install")
class TestPaymentNetAmountChecksJournal(SingleChartMixin, TestArWithholdingArRi):
    """A vendor payment opened from the bill with a third party checks journal
    kept the gross amount (withholdings added on top) when the journal was changed afterwards."""

    def setUp(self):
        super().setUp()
        self.today = fields.Date.today()
        self.bank_journal = self.env["account.journal"].search(
            [("company_id", "=", self.company_ri.id), ("type", "=", "bank")], limit=1
        )
        self.checks_journal = self.check_journal()
        # CABA delivery address under the RI partner: it triggers the IIBB CABA withholding position
        partner = self.env["res.partner"].create(
            {
                "name": "Vendor CABA 133451",
                "parent_id": self.res_partner_adhoc.id,
                "type": "delivery",
                "state_id": self.env.ref("base.state_ar_c").id,
                "country_id": self.env.ref("base.ar").id,
            }
        )
        wth_tax = self.tax_wth_purchase_iibb_untaxed.copy({"name": "IIBB WTH CABA 2.5%", "amount": -2.5})
        self.env["l10n_ar.partner.tax"].create({"partner_id": self.res_partner_adhoc.id, "tax_id": wth_tax.id})
        fiscal_position = self.env["account.fiscal.position"].create(
            {
                "name": "IIBB CABA",
                "auto_apply": True,
                "sequence": 10,
                "company_id": self.company_ri.id,
                "l10n_ar_afip_responsibility_type_ids": [Command.set(self.env.ref("l10n_ar.res_IVARI").ids)],
                "country_id": self.env.ref("base.ar").id,
                "state_ids": [Command.set(self.env.ref("base.state_ar_c").ids)],
            }
        )
        self.env["account.fiscal.position.l10n_ar_tax"].create(
            {
                "fiscal_position_id": fiscal_position.id,
                "default_tax_id": self.tax_wth_purchase_iibb_untaxed.id,
                "tax_type": "withholding",
            }
        )
        # net 500.000 + VAT 21% = 605.000; withholding 2.5% of the net = 12.500
        self.bill = self.env["account.move"].create(
            {
                "move_type": "in_invoice",
                "partner_id": partner.id,
                "company_id": self.company_ri.id,
                "invoice_date": self.today,
                "l10n_latam_document_number": "1-133451",
                "invoice_line_ids": [
                    Command.create(
                        {
                            "product_id": self.product_a.id,
                            "quantity": 1,
                            "price_unit": 500000,
                            "tax_ids": [Command.set(self.tax_21.ids)],
                        }
                    )
                ],
            }
        )
        self.bill.action_post()

    def _payment_form(self, journal):
        context = self.bill.line_ids.action_register_payment()["context"]
        return Form(self.env["account.payment"].with_context(**context, default_journal_id=journal.id))

    def test_opened_with_checks_journal_then_cash(self):
        form = self._payment_form(self.checks_journal)
        self.assertEqual(form.payment_method_code, "out_third_party_checks")
        self.assertEqual(form.withholding_amount, 12500)
        self.assertEqual(form.amount, 605000, "Without checks selected the gross amount follows the debt")
        self.assertEqual(form.withholding_net_amount, 592500)

        form.journal_id = self.bank_journal

        self.assertEqual(form.amount, 605000)
        self.assertEqual(form.withholding_net_amount, 592500)
        self.assertEqual(form.payment_difference, 0)

    def test_selected_checks_keep_the_amount(self):
        check = self.create_payment(
            checks={"1": 30762.71},
            amount=30762.71,
            payment_type="inbound",
            journal_id=self.checks_journal.id,
            payment_method_line_id=self.checks_journal.inbound_payment_method_line_ids[0].id,
        ).l10n_latam_new_check_ids
        payment = self.env["account.payment"].create(
            {
                "payment_type": "outbound",
                "partner_type": "supplier",
                "partner_id": self.res_partner_adhoc.id,
                "journal_id": self.checks_journal.id,
                "payment_method_line_id": self.checks_journal.outbound_payment_method_line_ids[0].id,
                "l10n_latam_move_check_ids": [Command.set(check.ids)],
            }
        )
        amount = payment.amount
        self.assertEqual(payment.withholding_net_amount, check.amount)

        payment._onchange_withholding_amount()

        self.assertEqual(payment.amount, amount)
        self.assertEqual(
            payment.withholding_net_amount, check.amount, "With checks selected the net is the checks total"
        )
