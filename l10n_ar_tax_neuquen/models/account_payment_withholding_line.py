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

        The residual is read the way ``_compute_selected_debt_untaxed`` reads it, since that is the amount
        this one is taken out of: in the payment currency when the payment is in another one. 19 read the
        company currency residual instead, at the rate of the invoice, against a base converted at the rate
        of the payment.
        """
        self.ensure_one()
        pay = self.payment_id
        tax = self.tax_id
        is_total = tax.l10n_ar_withholding_tax_type == "iibb_total"
        in_payment_currency = pay.destination_currency_id and pay.destination_currency_id != pay.company_currency_id
        sign = -1.0 if pay.payment_type == "outbound" else 1.0
        partial_line, unpaid = self._l10n_ar_neuquen_partial_line()
        excluded = 0.0
        for line in pay.to_pay_move_line_ids._origin:
            invoice = line.move_id
            if not invoice or not invoice.is_invoice():
                continue
            invoice_base = abs(invoice.amount_total_signed if is_total else invoice.amount_untaxed_signed)
            if invoice_base > tax.l10n_ar_base_minimum_threshold:
                continue
            # same factor the selected debt added it with, over what the payment settles of the line
            factor = 1.0 if is_total else (invoice._get_tax_factor() or 1.0)
            residual = line.amount_residual_currency if in_payment_currency else line.amount_residual
            paid = residual * sign - (unpaid if line == partial_line else 0.0)
            excluded += paid * factor
        return excluded

    def _l10n_ar_neuquen_partial_line(self):
        """The line the payment settles partially and how much of it stays unpaid, as ``super()`` reads them.

        A partial payment does not pay a bit of each invoice: the core settles them all and leaves the last one
        by maturity short, and refuses the payment when the shortfall is bigger than that line (the UserError of
        ``_l10n_ar_get_base_company_currency`` in ``l10n_ar_tax``). An invoice below the minimum has to come out
        of the base for what the payment settles of it, not for its whole residual.
        """
        self.ensure_one()
        pay = self.payment_id
        if pay.withholdable_advanced_amount >= 0.0 or not pay.to_pay_move_line_ids:
            return self.env["account.move.line"], 0.0
        partial_line = sorted(pay.to_pay_move_line_ids._origin, key=lambda a: a.date_maturity or a.date)[-1]
        return partial_line, abs(pay.unreconciled_amount)

    def _l10n_ar_neuquen_base_ratio_factor(self):
        """The ratio of the tax, the one ``super()`` already applied to the base. What comes out of that base
        carries it too: an exclusion at 100% against a base already reduced by the ratio takes out more than
        the invoice contributed to it."""
        self.ensure_one()
        tax = self.tax_id
        if tax.amount_type != "percent" or tax.ratio == 100:
            return 1.0
        return tax.ratio / 100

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
        # converted at the rate of the payment, as the base is
        excluded_in_c = pay.company_currency_id.round(excluded_in_b * pay._get_withholding_rate())
        # the ratio comes last, the way super() applies it to the base: after rounding, without rounding again
        excluded_in_c *= self._l10n_ar_neuquen_base_ratio_factor()
        # the exclusion now takes out what the payment settles of the invoice, so it cannot overshoot the base.
        # The clamp stays for the rounding, and because since 20 a negative base breaks the payment
        # (_constrains_base_amount of the core).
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
