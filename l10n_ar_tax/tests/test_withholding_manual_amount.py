from odoo import Command
from odoo.tests import Form, tagged

from .common import L10nArTaxPaymentCommon


@tagged("post_install_l10n", "post_install", "-at_install")
class TestWithholdingManualAmount(L10nArTaxPaymentCommon):
    """A withholding line the user adds by hand keeps the amount they type, as in 19.

    The base and the amount of a supplier withholding follow the debt of the payment, and the computation also
    ran over the line the user had added, replacing what they wrote. An amount left at 0 by that computation is
    then dropped when the payment is confirmed, so the line the user added disappeared.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tax_iibb_one = cls._create_withholding_tax(
            "Test IIBB WTH 1%",
            -1,
            l10n_ar_withholding_tax_type="iibb_untaxed",
            l10n_ar_state_id=cls.env.ref("base.state_ar_c").id,
        )

    def _payment_form(self, document_number):
        bill = self._create_bill(100.0, document_number)
        context = bill.line_ids.action_register_payment()["context"]
        form = Form(self.env["account.payment"].with_context(**context))
        form.journal_id = self.bank_journal
        return form

    def test_typed_amount_survives_save_and_post(self):
        form = self._payment_form("1-1")
        with form.withholding_line_ids.new() as line:
            line.tax_id = self.tax_iibb_untaxed
            self.assertAlmostEqual(line.amount, 3.0, places=2, msg="choosing the tax still computes the amount")
            line.amount = 25.0
        payment = form.save()
        line = self._assert_withholding(payment, self.tax_iibb_untaxed, 100.0, 25.0)
        payment.action_post()
        self.assertTrue(line.exists(), "the line the user added is not dropped when confirming")
        self.assertAlmostEqual(line.amount, 25.0, places=2)
        aml = payment.move_id.line_ids.filtered(lambda x: x.tax_line_id == self.tax_iibb_untaxed)
        self.assertAlmostEqual(abs(aml.balance), 25.0, places=2, msg="the typed amount reaches the entry")

    def test_proposed_line_keeps_computing(self):
        """The mark does not leak: the line the fiscal position proposes still follows the base."""
        form = self._payment_form("1-2")
        form.l10n_ar_fiscal_position_id = self._fiscal_position(self.tax_iibb_untaxed)
        with form.withholding_line_ids.new() as line:
            line.tax_id = self.tax_earnings
            line.amount = 25.0
        payment = form.save()
        self._assert_withholding(payment, self.tax_iibb_untaxed, 100.0, 3.0)
        self._assert_withholding(payment, self.tax_earnings, 100.0, 25.0)

    def test_changing_the_tax_computes_again(self):
        """The typed amount belongs to the tax that was chosen: another one asks for its own computation."""
        form = self._payment_form("1-3")
        with form.withholding_line_ids.new() as line:
            line.tax_id = self.tax_iibb_untaxed
            line.amount = 25.0
            line.tax_id = self.tax_iibb_one
            self.assertAlmostEqual(line.amount, 1.0, places=2)
        payment = form.save()
        self._assert_withholding(payment, self.tax_iibb_one, 100.0, 1.0)

    def test_typing_back_the_computed_amount_gives_the_line_back(self):
        """The mark is only the two amounts differing, so going back to the computed one computes again."""
        form = self._payment_form("1-4")
        with form.withholding_line_ids.new() as line:
            line.tax_id = self.tax_iibb_untaxed
            line.amount = 25.0
            line.amount = 3.0
        payment = form.save()
        line = self._assert_withholding(payment, self.tax_iibb_untaxed, 100.0, 3.0)
        self.assertFalse(line.comodel_currency_id.compare_amounts(line.amount, line.l10n_ar_computed_amount))

    def test_a_line_created_by_code_is_still_computed(self):
        """A line created without an amount of its own is not one the user typed, so it keeps being computed."""
        payment = self._create_payment(self._create_bill(100.0, "1-5"), post=False)
        payment.write({"withholding_line_ids": [Command.create({"tax_id": self.tax_iibb_untaxed.id})]})
        self._assert_withholding(payment, self.tax_iibb_untaxed, 100.0, 3.0)
