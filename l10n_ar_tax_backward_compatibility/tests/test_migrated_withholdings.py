from odoo import Command, fields
from odoo.addons.l10n_ar.tests.common import TestArCommon
from odoo.tests import tagged


@tagged("post_install", "-at_install")
class TestMigratedWithholdings(TestArCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_ri
        cls.today = fields.Date.today()
        cls.earnings_regime = cls._create_tax(
            "Earnings regime", l10n_ar_tax_type="earnings", l10n_ar_code="REG_TEST", l10n_ar_non_taxable_amount=224000
        )
        # Taxes of the migrated lines: the old earnings tax may come without type
        cls.old_earnings = cls._create_tax("Old earnings")
        cls.old_iibb = cls._create_tax("Old IIBB", l10n_ar_state_id=cls.env.ref("base.state_ar_c").id)
        cls.old_iibb_2 = cls._create_tax("Old IIBB 2", l10n_ar_state_id=cls.env.ref("base.state_ar_b").id)

    @classmethod
    def _create_tax(cls, name, **vals):
        repartition = [
            Command.create({"repartition_type": "base"}),
            Command.create(
                {"repartition_type": "tax", "account_id": cls.company_data["default_account_tax_purchase"].id}
            ),
        ]
        return cls.env["account.tax"].create(
            {
                "name": name,
                "amount": 2,
                "amount_type": "percent",
                "type_tax_use": "none",
                "l10n_ar_withholding_payment_type": "supplier",
                "company_id": cls.company.id,
                "invoice_repartition_line_ids": repartition,
                "refund_repartition_line_ids": repartition,
                **vals,
            }
        )

    def _create_payment(self, lines, migrated=True):
        payment = self.env["account.payment"].create(
            {
                "payment_type": "outbound",
                "partner_type": "supplier",
                "partner_id": self.res_partner_adhoc.id,
                "date": self.today,
                "journal_id": self.company_data["default_journal_bank"].id,
            }
        )
        for tax, base, amount in lines:
            line = self.env["l10n_ar.payment.withholding"].create(
                {"payment_id": payment.id, "tax_id": tax.id, "regime_code": "REG_TEST" if migrated else False}
            )
            line.base_amount = base
            if migrated:
                line.amount = amount
        if migrated:
            payment.state = "in_process"
            # At the end: rebuilding the journal entry clears it
            payment.is_backward_withholding_payment = True
        return payment

    def _new_earnings_amount(self, base):
        payment = self._create_payment([(self.earnings_regime, base, 0)], migrated=False)
        return payment.l10n_ar_withholding_line_ids.amount

    def test_earnings_and_iibb(self):
        """The base counts once and the IIBB amounts are not deducted as earnings"""
        migrated = self._create_payment(
            [(self.old_iibb, 1000000, 30000), (self.old_earnings, 1000000, 15520), (self.old_iibb_2, 1000000, 5000)]
        )
        self.assertEqual(self._new_earnings_amount(1000000), 20000)

        # Tax printed on the certificate
        for line in migrated.l10n_ar_withholding_line_ids:
            expected = self.earnings_regime if line.tax_id == self.old_earnings else line.tax_id
            self.assertEqual(line._get_withholding_tax(), expected)

    def test_only_iibb(self):
        """The base of a payment below the earnings minimum is also part of the period"""
        self._create_payment([(self.old_iibb, 200000, 1000), (self.old_iibb_2, 200000, 5000)])
        # (100000 + 200000 - 224000) * 2%
        self.assertEqual(self._new_earnings_amount(100000), 1520)
