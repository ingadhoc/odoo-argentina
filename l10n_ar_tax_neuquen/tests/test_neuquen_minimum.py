from odoo.addons.l10n_ar_tax.tests.common import L10nArTaxPaymentCommon
from odoo.tests import tagged


@tagged("post_install_l10n", "post_install", "-at_install")
class TestNeuquenMinimum(L10nArTaxPaymentCommon):
    """Acceptance tests of the IIBB base minimum of Neuquén.

    The minimum ("Minimum Base" / ``l10n_ar_base_minimum_threshold``) is evaluated per document: it is
    compared against the base of EACH invoice, not against the summed base (Res. Gral. 276/DPR/17,
    art. 10). It changes the payment of two or more invoices, and the partial payment of one that qualifies
    (the native computation would void it, see test_07). An invoice that does not reach the minimum is taken
    out of the base, so the base is 0 where the native one would show the invoice (see test_04 and test_10).
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.neuquen = cls.env.ref("base.state_ar_q")
        cls.tax_iibb_nqn = cls._create_withholding_tax(
            "IIBB Neuquén 2%",
            -2,
            l10n_ar_withholding_tax_type="iibb_untaxed",
            l10n_ar_state_id=cls.neuquen.id,
            l10n_ar_base_minimum_threshold=300000,
        )
        # same configuration on another jurisdiction: the native computation sums the bases
        cls.tax_iibb_caba = cls._create_withholding_tax(
            "IIBB Otra Jurisdicción 2%",
            -2,
            l10n_ar_withholding_tax_type="iibb_untaxed",
            l10n_ar_state_id=cls.env.ref("base.state_ar_c").id,
            l10n_ar_base_minimum_threshold=300000,
        )

    def _payment_of(self, bills, tax, **kwargs):
        return self._create_payment(bills, tax, post=False, **kwargs)

    # --- payment of two or more invoices: the minimum goes per invoice, not over the sum ---

    def test_01_two_invoices_min_per_invoice(self):
        """Bill A untaxed 250.000 (< 300.000) and bill B untaxed 350.000 (> 300.000), paid together.
        The native computation would sum them (600.000 > 300.000) and withhold over everything; in
        Neuquén only B is withheld: base 350.000, 2% = 7.000."""
        bills = self._create_bill(250000.0, "6-11") + self._create_bill(350000.0, "6-12")
        self._assert_withholding(self._payment_of(bills, self.tax_iibb_nqn), self.tax_iibb_nqn, 350000.0, 7000.0)

    def test_02_two_invoices_both_below(self):
        """Two bills below the minimum (250.000 and 280.000): nothing is withheld, even though the sum
        (530.000) is over it."""
        bills = self._create_bill(250000.0, "6-21") + self._create_bill(280000.0, "6-22")
        self._assert_withholding(self._payment_of(bills, self.tax_iibb_nqn), self.tax_iibb_nqn, 0.0, 0.0)

    def test_03_two_invoices_both_above(self):
        """Two bills over the minimum (350.000 and 400.000): both are withheld, base 750.000, 2% = 15.000."""
        bills = self._create_bill(350000.0, "6-31") + self._create_bill(400000.0, "6-32")
        self._assert_withholding(self._payment_of(bills, self.tax_iibb_nqn), self.tax_iibb_nqn, 750000.0, 15000.0)

    # --- a single invoice keeps the native behaviour ---

    def test_04_single_invoice_below(self):
        """One bill of 250.000 < 300.000: nothing is withheld. The invoice does not qualify, so it is out
        of the base as well (the native computation leaves the base at 250.000 and the gate voids it)."""
        self._assert_withholding(
            self._payment_of(self._create_bill(250000.0, "5-4"), self.tax_iibb_nqn), self.tax_iibb_nqn, 0.0, 0.0
        )

    def test_05_single_invoice_above(self):
        """One bill of 350.000 > 300.000: 2% = 7.000, and ``ref`` shows the computation."""
        line = self._assert_withholding(
            self._payment_of(self._create_bill(350000.0, "5-5"), self.tax_iibb_nqn), self.tax_iibb_nqn, 350000.0, 7000.0
        )
        self.assertTrue(line.ref, "ref shows the computation of the withholding")
        self.assertIn("2.0%", line.ref)

    # --- another jurisdiction: the bases are summed, as Odoo does ---

    def test_06_other_jurisdiction_sums_bases(self):
        """The same two bills (250.000 + 350.000) on another jurisdiction: the bases are summed
        (600.000 > 300.000) and 2% = 12.000 is withheld."""
        bills = self._create_bill(250000.0, "6-61") + self._create_bill(350000.0, "6-62")
        self._assert_withholding(self._payment_of(bills, self.tax_iibb_caba), self.tax_iibb_caba, 600000.0, 12000.0)

    # --- partial payment of an invoice over the minimum: prorated ---

    def test_07_partial_payment_of_qualifying_invoice_prorates(self):
        """Half of a bill of 350.000 (over the minimum) is paid. The base goes down to the proportional
        (175.000, below the minimum), and as the invoice qualifies it is withheld: 2% = 3.500."""
        bill = self._create_bill(350000.0, "6-71")
        payment = self._payment_of(bill, self.tax_iibb_nqn, to_pay_amount=bill.amount_total / 2)
        self._assert_withholding(payment, self.tax_iibb_nqn, 175000.0, 3500.0)

    def test_08_partial_payment_other_jurisdiction_blocks(self):
        """The same partial payment on another jurisdiction: the native base gate voids the withholding
        (175.000 <= 300.000)."""
        bill = self._create_bill(350000.0, "6-81")
        payment = self._payment_of(bill, self.tax_iibb_caba, to_pay_amount=bill.amount_total / 2)
        self._assert_withholding(payment, self.tax_iibb_caba, 175000.0, 0.0)

    # --- a posted payment keeps its withholding ---

    def test_09_posted_payment_keeps_base_on_recompute(self):
        """A posted payment of A (250.000, below) and B (350.000) withholds over 350.000. Unreconciling A
        gives it a residual again: forcing a recomputation must not take A out a second time."""
        bill_a = self._create_bill(250000.0, "6-91")
        bill_b = self._create_bill(350000.0, "6-92")
        payment = self._payment_of(bill_a + bill_b, self.tax_iibb_nqn)
        line = self._assert_withholding(payment, self.tax_iibb_nqn, 350000.0, 7000.0)
        payment.action_post()
        base_amount, amount = line.base_amount, line.amount

        bill_a.line_ids.filtered(lambda x: x.account_type == "liability_payable").remove_move_reconcile()
        self.assertFalse(bill_a.currency_id.is_zero(bill_a.amount_residual))
        self.env.invalidate_all()
        line.modified(["tax_id"])
        self.env.flush_all()

        self.assertEqual(line.base_amount, base_amount)
        self.assertEqual(line.amount, amount)

    def test_10_partial_payment_of_non_qualifying_invoice_keeps_base_at_zero(self):
        """Half of a bill of 250.000 (below the minimum) is paid. The invoice is out of the base, and what
        is left of it must not go below zero: in 20 a negative base breaks the payment with a UserError
        (l10n_account_withholding_tax/models/account_withholding_line.py:297), which 19 did not have."""
        bill = self._create_bill(250000.0, "6-101")
        payment = self._create_payment(bill, self.tax_iibb_nqn, post=False, to_pay_amount=bill.amount_total / 2)
        self._assert_withholding(payment, self.tax_iibb_nqn, 0.0, 0.0)
        payment.action_post()
        self.assertFalse(payment.withholding_line_ids, "a line left at 0 is dropped when the payment is posted")
