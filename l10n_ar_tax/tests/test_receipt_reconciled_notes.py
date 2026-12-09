"""With "Show reconciled credit and debit notes in payment receipts" on, the receipt lists under each imputed voucher
the notes reconciled with it, whether or not they were created from it, with the amount each one settled in the voucher
currency.
"""

from odoo import Command
from odoo.addons.l10n_ar_tax.tests.test_payment_withholding_multimoneda import TestPaymentWithholdingMultimoneda
from odoo.tests import tagged


@tagged("post_install", "-at_install")
class TestReceiptReconciledNotes(TestPaymentWithholdingMultimoneda):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.notes_view = cls.env.ref("l10n_ar_tax.report_payment_receipt_reversal_moves")
        cls.notes_view.active = True

    def _create_refund(self, net_amount, currency, document_type=None):
        """A posted supplier credit note of ``net_amount`` plus 21% VAT, not linked to any bill. With a debit note
        ``document_type``, a supplier debit note instead."""
        refund = self.env["account.move"].create(
            {
                "partner_id": self.partner.id,
                "invoice_date": self.today,
                "date": self.today,
                "move_type": "in_invoice" if document_type else "in_refund",
                "l10n_latam_document_type_id": document_type and document_type.id,
                "journal_id": self.purchase_journal.id,
                "currency_id": currency.id,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Test",
                            "quantity": 1,
                            "price_unit": net_amount,
                            "account_id": self.account_expense.id,
                            "tax_ids": [Command.set(self.tax_21_purchase.ids)],
                        }
                    )
                ],
            }
        )
        refund.action_post()
        return refund

    def _payable(self, moves):
        return moves.line_ids.filtered(lambda line: line.account_id.account_type == "liability_payable")

    def _pay(self, journal, moves, to_pay_amount=None):
        payment = self._create_payment(journal, moves, to_pay_amount=to_pay_amount)
        payment.action_post()
        return payment

    def _render(self, payment):
        html = self.env["ir.actions.report"]._render_qweb_html("account.action_report_payment_receipt", payment.ids)[0]
        return html.decode()

    def test_loose_refund_reconciled_before_payment(self):
        """A credit note loaded on its own and reconciled with the bill shows under it; with the option off, not."""
        bill = self._create_invoice(1000, self.ars)
        refund = self._create_refund(200, self.ars)
        self._payable(bill | refund).reconcile()
        payment = self._pay(self.bank_ars, bill)

        self.assertEqual(self._payable(bill)._get_payment_receipt_notes(), [(refund, 242.0)])
        self.assertIn(refund.name, self._render(payment))

        self.notes_view.active = False
        self.assertNotIn(refund.name, self._render(payment))

    def test_refund_paid_with_the_bill(self):
        """Bill and credit note chosen in the same payment: the note shows once, under the bill or as its own row."""
        bill = self._create_invoice(1000, self.ars)
        refund = self._create_refund(200, self.ars)
        payment = self._pay(self.bank_ars, bill | refund)

        self.assertEqual(self._render(payment).count(refund.name), 1)

    def test_notes_in_bill_currency_without_payments(self):
        """In a USD bill the note amount is in USD, and a previous payment of the bill is not listed as a note."""
        bill = self._create_invoice(100, self.usd)
        refund = self._create_refund(20, self.usd)
        self._payable(bill | refund).reconcile()
        self._pay(self.bank_usd, bill, to_pay_amount=50.0)
        payment = self._pay(self.bank_usd, bill)

        notes = self._payable(bill)._get_payment_receipt_notes(payment.move_id)
        self.assertEqual(notes, [(refund, 24.2)])
        self.assertEqual(self._payable(bill).currency_id, self.usd)

    def test_exchange_difference_wizard_note_not_listed(self):
        """A note made by the exchange difference wizard is not listed, even when reconciled with the bill."""
        partial_model = self.env["account.partial.reconcile"]
        if "exchange_diff_invoice_id" not in partial_model._fields:
            self.skipTest("account_multicurrency_ux is not installed")
        bill = self._create_invoice(1000, self.ars)
        self._pay(self.bank_ars, bill, to_pay_amount=500.0)
        refund = self._create_refund(200, self.ars)
        # The wizard links the note to the bill-payment partial it adjusts
        self._payable(bill).matched_debit_ids.exchange_diff_invoice_id = refund
        self._payable(bill | refund).reconcile()

        self.assertEqual(self._payable(bill)._get_payment_receipt_notes(), [])

    def test_debit_note_under_credit_note(self):
        """A debit note can only be reconciled with a credit note, and under it the amount has the opposite sign."""
        bill = self._create_invoice(1000, self.ars)
        refund = self._create_refund(100, self.ars)
        debit_note = self._create_refund(30, self.ars, document_type=self.env.ref("l10n_ar.dc_a_nd"))
        self._payable(refund | debit_note).reconcile()
        payment = self._pay(self.bank_ars, bill | refund)

        notes = self._payable(refund)._get_payment_receipt_notes(payment.move_id)
        self.assertEqual(notes, [(debit_note, -36.3)])
