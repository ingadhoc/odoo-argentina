from odoo import models


class AccountPaymentWithholdingLine(models.Model):
    _inherit = "account.payment.withholding.line"

    def _l10n_ar_is_neuquen_iibb(self):
        """An IIBB withholding of the Neuquén jurisdiction with a base minimum configured."""
        self.ensure_one()
        neuquen = self.env.ref("base.state_ar_q", raise_if_not_found=False)
        tax = self.tax_id
        return bool(
            neuquen
            and tax.l10n_ar_state_id == neuquen
            and tax.l10n_ar_base_minimum_threshold
            and tax.l10n_ar_withholding_tax_type in ("iibb_untaxed", "iibb_total")
        )

    def _l10n_ar_neuquen_excluded_base(self):
        """What the invoices that do not reach the minimum contribute to the selected debt, in the
        currency the debt is measured in.

        Neuquén evaluates the IIBB base minimum per document: it is compared against the base of EACH
        invoice, not against the summed base (Res. Gral. 276/DPR/17, art. 10). The base compared is the
        untaxed amount for ``iibb_untaxed`` and the total for ``iibb_total``, as the base of the line is
        built. Both are read in company currency, the one the minimum is configured in.
        """
        self.ensure_one()
        pay = self.payment_id
        tax = self.tax_id
        is_total = tax.l10n_ar_withholding_tax_type == "iibb_total"
        in_payment_currency = pay.destination_currency_id and pay.destination_currency_id != pay.company_currency_id
        excluded = 0.0
        for line in pay.to_pay_move_line_ids._origin:
            invoice = line.move_id
            if not invoice or not invoice.is_invoice():
                continue
            invoice_base = abs(invoice.amount_total_signed if is_total else invoice.amount_untaxed_signed)
            if invoice_base > tax.l10n_ar_base_minimum_threshold:
                continue
            # same factor and sign the selected debt added it with
            factor = 1.0 if is_total else (invoice._get_tax_factor() or 1.0)
            residual = line.amount_residual_currency if in_payment_currency else line.amount_residual
            excluded += residual * factor
        return excluded * (-1.0 if pay.payment_type == "outbound" else 1.0)

    def _l10n_ar_get_base_company_currency(self):
        """Take out of the base what the invoices below the minimum contribute, so only the ones over it
        are withheld. A payment of a single invoice keeps the native base when the invoice qualifies."""
        base_in_c = super()._l10n_ar_get_base_company_currency()
        if not self._l10n_ar_is_neuquen_iibb():
            return base_in_c
        excluded_in_b = self._l10n_ar_neuquen_excluded_base()
        if not excluded_in_b:
            return base_in_c
        pay = self.payment_id
        # converted at the rate of the payment, as the base is. The ratio of the tax is NOT applied to it: in 19
        # the base was already multiplied by it before this subtraction, and the behaviour is kept as it was.
        excluded_in_c = pay.company_currency_id.round(excluded_in_b * pay._get_withholding_rate())
        # a partial payment can leave less base than what the invoice takes out of it, and since 20 a negative
        # base breaks the payment (_constrains_base_amount of l10n_account_withholding_tax). Zero is the same
        # result as in 19, where nothing was withheld, and the line is dropped when the payment is posted.
        return max(base_in_c - excluded_in_c, 0.0)

    def _l10n_ar_compute_withholding(self):
        """Withhold over the qualified base even on a partial payment, and show the computation in ``ref``.

        The base now only holds the invoices over the minimum. On a partial payment that base is
        proportional to what is being paid and can fall below the minimum, which the native base gate
        would void: as the qualification was already resolved per document, the prorated base is withheld.
        The payment gate, the minimum withholding and the advances without invoices keep the native
        behaviour. ``ref`` shows the computation, as earnings do (for IIBB the native leaves it empty).
        """
        tax_amount, ref = super()._l10n_ar_compute_withholding()
        if not self._l10n_ar_is_neuquen_iibb():
            return tax_amount, ref
        tax = self.tax_id
        company_currency = self.comodel_company_currency_id
        base_amount = self.l10n_ar_base_amount
        payment_gate_blocks = (
            tax.l10n_ar_payment_minimum_threshold
            and self.payment_id.to_pay_amount <= tax.l10n_ar_payment_minimum_threshold
        )
        invoices = self.payment_id.to_pay_move_line_ids._origin.move_id.filtered(lambda m: m.is_invoice())
        if not tax_amount and invoices and base_amount > 0 and not payment_gate_blocks:
            tax_amount = self._l10n_ar_apply_withholding_tax(custom_base_amount=base_amount, currency=company_currency)
            if tax.l10n_ar_minimum_threshold > tax_amount:
                tax_amount = 0.0
        if tax_amount:
            f = company_currency.format
            ref = f"{f(base_amount)} * {abs(tax.amount)}% = {f(tax_amount)}"
        return tax_amount, ref
