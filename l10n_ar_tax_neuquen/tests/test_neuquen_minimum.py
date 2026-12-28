from odoo.addons.l10n_ar_tax.tests.common import L10nArTaxPaymentCommon
from odoo.tests import tagged


@tagged("post_install_l10n", "post_install", "-at_install")
class TestNeuquenMinimum(L10nArTaxPaymentCommon):
    """Acceptance tests of the IIBB base minimum of Neuquén.

    The minimum ("Minimum Base" / ``l10n_ar_base_minimum_threshold``) is evaluated per document: it is
    compared against the base of EACH invoice, not against the summed base (Res. Gral. 276/DPR/17,
    art. 10). It changes the payment of two or more invoices, and the partial payment of one that qualifies
    (the native computation would void it, see test_07). An invoice that does not reach the minimum is taken
    out of the base WHOLE, even when the payment settles only part of it (see test_11), so the base is 0 where
    the native one would show the invoice (see test_04 and test_10).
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
        # the same tax with a ratio: only part of the base is withheld
        cls.tax_iibb_nqn_ratio = cls._create_withholding_tax(
            "IIBB Neuquén 2% ratio 50",
            -2,
            l10n_ar_withholding_tax_type="iibb_untaxed",
            l10n_ar_state_id=cls.neuquen.id,
            l10n_ar_base_minimum_threshold=300000,
            ratio=50,
        )
        # same configuration on another jurisdiction: the native computation sums the bases
        cls.tax_iibb_caba = cls._create_withholding_tax(
            "IIBB Otra Jurisdicción 2%",
            -2,
            l10n_ar_withholding_tax_type="iibb_untaxed",
            l10n_ar_state_id=cls.env.ref("base.state_ar_c").id,
            l10n_ar_base_minimum_threshold=300000,
        )
        cls.tax_105_purchase = cls.env.ref("account.%s_ri_tax_vat_10_compras" % cls.env.company.id)
        # 1 USD = 100 ARS when the foreign currency bills are issued, 200 when they are paid (a rate applies
        # from the day after the one it is dated on)
        cls.usd = cls.setup_other_currency("USD", rates=[("2022-12-01", 0.01), ("2022-12-31", 0.005)])
        cls.usd_bank_journal = cls.env["account.journal"].create(
            {"name": "Bank USD", "type": "bank", "code": "BUSD", "currency_id": cls.usd.id}
        )

    def _payment_of(self, bills, tax, **kwargs):
        return self._create_payment(bills, tax, post=False, **kwargs)

    def _payment_of_lines(self, lines, tax, journal=None):
        """A draft payment of journal items that are not all of invoices (an advance, a residual), which the
        helper of the common does not build: it registers the payment from the bill."""
        context = lines.action_register_payment()["context"]
        payment = (
            self.env["account.payment"]
            .with_context(**context)
            .create({"journal_id": (journal or self.bank_journal).id, "date": "2023-01-01"})
        )
        payment.l10n_ar_fiscal_position_id = self._fiscal_position(tax)
        return payment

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

    def test_09_posted_payment_keeps_its_withholding(self):
        """A posted payment of A (250.000, below) and B (350.000) withholds over 350.000, and unreconciling A
        does not move it.

        What holds the withholding is no longer this module: since 20 a posted payment is out of
        ``_l10n_ar_get_computable_withholdings`` of ``l10n_ar_tax``, so the recomputation never reaches the
        exclusion and the entry keeps what it booked. In 19 there was no such gate and the module had to be
        idempotent by itself. The test pins the result the user sees, and that the gate is the one holding it.
        """
        bill_a = self._create_bill(250000.0, "6-91")
        bill_b = self._create_bill(350000.0, "6-92")
        payment = self._payment_of(bill_a + bill_b, self.tax_iibb_nqn)
        line = self._assert_withholding(payment, self.tax_iibb_nqn, 350000.0, 7000.0)
        payment.action_post()
        base_amount, amount = line.base_amount, line.amount
        self.assertFalse(line._l10n_ar_get_computable_withholdings(), "a posted payment is no longer computed")

        bill_a.line_ids.filtered(lambda x: x.account_type == "liability_payable").remove_move_reconcile()
        self.assertFalse(bill_a.currency_id.is_zero(bill_a.amount_residual))
        self.env.invalidate_all()
        line.modified(["tax_id"])
        self.env.flush_all()

        self.assertEqual(line.base_amount, base_amount)
        self.assertEqual(line.amount, amount)

    def test_10_partial_payment_of_non_qualifying_invoice_keeps_base_at_zero(self):
        """Half of a bill of 250.000 (below the minimum) is paid. The invoice is out of the base, and what
        is left of it is zero, since the exclusion only takes out the 125.000 the payment settles. The clamp
        of the base guards the rounding: in 20 a negative base breaks the payment with a UserError
        (l10n_account_withholding_tax/models/account_withholding_line.py:297), which 19 did not have."""
        bill = self._create_bill(250000.0, "6-101")
        payment = self._create_payment(bill, self.tax_iibb_nqn, post=False, to_pay_amount=bill.amount_total / 2)
        self._assert_withholding(payment, self.tax_iibb_nqn, 0.0, 0.0)
        payment.action_post()
        self.assertFalse(payment.withholding_line_ids, "a line left at 0 is dropped when the payment is posted")

    # --- the exclusion travels with the base: proration, ratio and currency ---

    def test_11_partially_paid_invoice_below_the_minimum_comes_out_whole(self):
        """A (350.000, over the minimum) and B (250.000, below it), paying less than the two: the core settles A
        and leaves B short (the user does not choose which one). B comes out of the base WHOLE, for its 250.000
        and not for the 125.000 the payment settles of it, so the base is left at 225.000 and 2% = 4.500, less
        than the invoice that qualifies. It withholds less and it comes like this from 19, which the task puts
        out of scope to change (decision of pam, 23/12)."""
        bill_a = self._create_bill(350000.0, "6-111", invoice_date_due="2023-01-10")
        bill_b = self._create_bill(250000.0, "6-112", invoice_date_due="2023-01-20")
        to_pay = bill_a.amount_total + bill_b.amount_total / 2
        payment = self._payment_of(bill_a + bill_b, self.tax_iibb_nqn, to_pay_amount=to_pay)
        self._assert_withholding(payment, self.tax_iibb_nqn, 225000.0, 4500.0)

    def test_12_ratio_reduces_the_exclusion_with_the_base(self):
        """The same two bills with a tax of ratio 50: the base is 300.000 (600.000 * 50%) and the 250.000 of A
        comes out reduced by the same ratio (125.000), so 175.000 is left - half of B, which is what the ratio
        means. 2% = 3.500. Taking A out at 100% left 50.000 and withheld 1.000."""
        bills = self._create_bill(250000.0, "6-121") + self._create_bill(350000.0, "6-122")
        payment = self._payment_of(bills, self.tax_iibb_nqn_ratio)
        self._assert_withholding(payment, self.tax_iibb_nqn_ratio, 175000.0, 3500.0)

    def test_13_foreign_currency_excludes_at_the_rate_of_the_payment(self):
        """Two USD bills issued at 100 ARS and paid at 200, from a USD journal. The minimum is compared in ARS,
        the currency it is configured in, at the rate of each bill (2.500 USD = 250.000 ARS is below, 3.500 USD =
        350.000 ARS is over), and the exclusion goes to ARS at the rate of the payment, the same one the base
        uses: base 3.500 USD, which at 200 is 700.000 ARS, 2% = 70 USD. The two rates are what tells them apart:
        at the rate of the bills the ARS base would be 350.000."""
        bills = self._create_bill(
            2500.0, "6-131", currency_id=self.usd.id, invoice_date="2022-12-15"
        ) + self._create_bill(3500.0, "6-132", currency_id=self.usd.id, invoice_date="2022-12-15")
        payment = self._payment_of(
            bills, self.tax_iibb_nqn, journal=self.usd_bank_journal, amount=sum(bills.mapped("amount_total"))
        )
        line = self._assert_withholding(payment, self.tax_iibb_nqn, 3500.0, 70.0)
        self.assertEqual(line.l10n_ar_base_amount, 700000.0)
        self.assertEqual(line.l10n_ar_amount, 14000.0)

    def test_14_partial_payment_with_mixed_vat(self):
        """The same payment with mixed VAT rates: A at 21% (over the minimum) and B at 10,5% (below it). What stays
        unpaid leaves the base at the average tax factor of the debt, which is how ``super()`` takes it out, and B
        comes out whole at its own factor: base 231.564,84 and 2% = 4.631,30. The two factors are not the same one,
        so the base is not the 225.000 of the payment at a single rate."""
        bill_a = self._create_bill(350000.0, "6-141", invoice_date_due="2023-01-10")
        bill_b = self._create_bill(250000.0, "6-142", tax_ids=self.tax_105_purchase, invoice_date_due="2023-01-20")
        to_pay = bill_a.amount_total + bill_b.amount_total / 2
        payment = self._payment_of(bill_a + bill_b, self.tax_iibb_nqn, to_pay_amount=to_pay)
        self._assert_withholding(payment, self.tax_iibb_nqn, 231564.84, 4631.30)

    def test_15_partial_payment_with_mixed_vat_none_qualifies(self):
        """The same partial payment with both bills below the minimum: nothing is withheld. A remainder of the
        base would be withheld, as the qualified base skips the native minimum."""
        bill_a = self._create_bill(250000.0, "6-151", invoice_date_due="2023-01-10")
        bill_b = self._create_bill(200000.0, "6-152", tax_ids=self.tax_105_purchase, invoice_date_due="2023-01-20")
        to_pay = bill_a.amount_total + bill_b.amount_total / 2
        payment = self._payment_of(bill_a + bill_b, self.tax_iibb_nqn, to_pay_amount=to_pay)
        self._assert_withholding(payment, self.tax_iibb_nqn, 0.0, 0.0)

    def test_16_partial_payment_with_a_credit_note_due_last(self):
        """A bill of 350.000 and a later credit note of 100.000, paying 200.000. The one left short is the bill, not
        the credit note: 102.500 of it stay unpaid, so 350.000 - 102.500 / 1.21 = 265.289,26 is withheld."""
        bill = self._create_bill(350000.0, "6-161", invoice_date_due="2023-01-10")
        refund = self._create_bill(100000.0, "6-162", move_type="in_refund", invoice_date_due="2023-01-20")
        payment = self._payment_of(bill + refund, self.tax_iibb_nqn, to_pay_amount=200000.0)
        self._assert_withholding(payment, self.tax_iibb_nqn, 265289.26, 5305.79)

    # --- the exclusion does not overshoot the base: it leaves it at 0, as 19 did ---

    def test_17_two_invoices_due_the_same_day(self):
        """The same payment with the two bills due the SAME day: 225.000 and 4.500, the same as test_11. Which
        invoice the core leaves short does not change the result, because the one below the minimum comes out
        whole either way, so neither the maturity nor the order the bills were loaded in moves the withholding.
        Reading the short one off the order of the lines did move it."""
        bill_a = self._create_bill(350000.0, "6-171", invoice_date_due="2023-01-10")
        bill_b = self._create_bill(250000.0, "6-172", invoice_date_due="2023-01-10")
        to_pay = bill_a.amount_total + bill_b.amount_total / 2
        payment = self._payment_of(bill_a + bill_b, self.tax_iibb_nqn, to_pay_amount=to_pay)
        self._assert_withholding(payment, self.tax_iibb_nqn, 225000.0, 4500.0)
        payment.action_post()
        self.assertTrue(payment.currency_id.is_zero(bill_a.amount_residual), "the core settles A and leaves B short")

    def test_18_invoice_below_the_minimum_with_an_unapplied_advance(self):
        """A bill of 250.000 (below the minimum) and an advance of 100.000 that is not applied to any invoice, paid
        together. The bill comes out of the base whole (250.000) and the base only holds 150.000, so the exclusion
        overshoots it: nothing is withheld and the base is left at 0. 19 left it at -100.000, withheld nothing and
        let the payment through; in 20 a negative base breaks it on the constraint of the core."""
        bill = self._create_bill(250000.0, "6-181")
        advance = self.env["account.payment"].create(
            {
                "partner_id": self.res_partner_adhoc.id,
                "partner_type": "supplier",
                "payment_type": "outbound",
                "journal_id": self.bank_journal.id,
                "amount": 100000.0,
                "date": "2023-01-01",
                # without this the advance reconciles itself against the bill when it is posted
                "skip_to_pay_autofill": True,
            }
        )
        advance.action_post()
        payable = lambda move: move.line_ids.filtered(lambda x: x.account_type == "liability_payable")  # noqa: E731
        payment = self._payment_of_lines(payable(bill) + payable(advance.move_id), self.tax_iibb_nqn)
        self._assert_withholding(payment, self.tax_iibb_nqn, 0.0, 0.0)
        payment.action_post()
        self.assertEqual(payment.state, "paid")

    def test_19_residual_of_a_foreign_currency_invoice(self):
        """A USD bill of 2.500 (250.000 ARS at the rate of the bill, below the minimum) already paid 1.000 USD, and
        now its residual of 2.025 USD is paid. The base reads the untaxed debt rounded to the cent (1.673,55 USD)
        and the exclusion reads it unrounded (1.673,5537), so at the rate of the payment the exclusion overshoots
        the base by 0,74 ARS. Nothing is withheld and the base is left at 0, instead of breaking the payment."""
        bill = self._create_bill(2500.0, "6-191", currency_id=self.usd.id, invoice_date="2022-12-15")
        self._create_payment(bill, self.tax_iibb_nqn, journal=self.usd_bank_journal, amount=1000.0)
        self.assertEqual(bill.amount_residual, 2025.0)
        payable = bill.line_ids.filtered(lambda x: x.account_type == "liability_payable")
        payment = self._payment_of_lines(payable, self.tax_iibb_nqn, journal=self.usd_bank_journal)
        self._assert_withholding(payment, self.tax_iibb_nqn, 0.0, 0.0)
        payment.action_post()
        # a journal without an outstanding account goes straight to the bank, so the payment may be born reconciled
        self.assertIn(payment.state, ("paid", "reconciled"))
