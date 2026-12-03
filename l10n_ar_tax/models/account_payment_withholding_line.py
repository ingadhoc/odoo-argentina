import json

from dateutil.relativedelta import relativedelta
from odoo import Command, _, api, fields, models
from odoo.addons.l10n_ar_withholding.models.account_tax import EARNINGS_TAX_TYPES
from odoo.exceptions import RedirectWarning, UserError


class AccountPaymentWithholdingLine(models.Model):
    _inherit = "account.payment.withholding.line"

    l10n_ar_withholding_tax_type = fields.Selection(related="tax_id.l10n_ar_withholding_tax_type")
    ref = fields.Text(compute="_compute_amount", store=True, readonly=False)
    # The line keeps the payment currency, as the core builds the totals and the entry on it. The withholding is
    # computed, certified and informed in ARS, so those values are stored too and are the ones the entry books.
    l10n_ar_base_amount = fields.Monetary(
        string="Withholding base (ARS)",
        currency_field="comodel_company_currency_id",
        compute="_compute_base_amount",
        store=True,
        readonly=False,
    )
    l10n_ar_amount = fields.Monetary(
        string="Withholding amount (ARS)",
        currency_field="comodel_company_currency_id",
        compute="_compute_amount",
        store=True,
        readonly=False,
    )
    l10n_ar_computed_amount = fields.Monetary(
        string="Computed Amount",
        currency_field="comodel_currency_id",
        help="The last amount the computation left on the line. A different one is the amount the user typed, "
        "and the line keeps it. Same idea as technical_price_unit on a sale order line.",
    )

    @api.onchange("tax_id")
    def _onchange_l10n_ar_tax_id_recomputes_amount(self):
        """Choosing another tax asks for its own computation, so the amount of the previous one stops being the
        one the user typed. The computation already ran with the old reference, so it runs again with the new
        one."""
        self.l10n_ar_computed_amount = self.amount
        self._compute_amount()

    def _add_precomputed_values(self, vals_list):
        """A line created without an amount of its own is not one the user typed: the reference starts where the
        precomputation left the amount, so the computation still owns it. Same as a sale order line does with
        technical_price_unit."""
        super()._add_precomputed_values(vals_list)
        for vals in vals_list:
            if "amount" in vals and "l10n_ar_computed_amount" not in vals:
                vals["l10n_ar_computed_amount"] = vals["amount"]

    def _l10n_ar_get_computable_withholdings(self):
        """Lines whose base and amount we compute: supplier withholdings of a draft payment pro payment.

        The base comes from the current residual of the invoices, which keeps moving after posting, so a non draft
        payment keeps the stored values of its journal entry. ``payment_id.state`` is not in the depends on purpose:
        posting must not trigger a recompute. The rest of the lines keep the computation of Odoo.
        """
        return self.filtered(
            lambda x: x.payment_id.state == "draft"
            and x.payment_id.use_payment_pro
            and x.payment_id.partner_type == "supplier"
            and x.country_code == "AR"
            and x.tax_id.type_tax_use == "purchase"
        )

    def _l10n_ar_get_suffered(self):
        """Withholdings a customer made to us, on an AR payment pro receipt: the user types the amount of the
        certificate, as in 19. The base is optional and a typed amount is not computed from it."""
        return self.filtered(
            lambda x: x.payment_id.country_code == "AR"
            and x.payment_id.use_payment_pro
            and x.payment_id.partner_type == "customer"
            and x.tax_id.type_tax_use == "sale"
        )

    def _l10n_ar_get_company_to_line_rate(self):
        """Rate to go from the company currency (C, where the AR rules apply) to the payment currency (A, the one of
        the line): the rate of the payment, the same one that values its journal entry."""
        self.ensure_one()
        pay = self.payment_id
        if pay.currency_id == pay.company_currency_id:
            return 1.0
        return pay.accounting_rate or 1.0

    def _l10n_ar_to_company_currency(self, amount):
        """An amount of the line (payment currency) in company currency, at the rate it was valued with: the
        certificate and the receipt show the withholding in ARS."""
        self.ensure_one()
        return self.comodel_company_currency_id.round(amount / self._l10n_ar_get_company_to_line_rate())

    def _l10n_ar_get_typed_in_ars(self):
        """Lines of a draft AR payment pro payment in another currency that the user types in ARS, as the
        certificate says (the ones we do not compute): the payment currency values follow the ARS ones."""
        return self._l10n_ar_has_company_currency_amounts().filtered(
            lambda x: x.payment_id.state == "draft" and x.payment_id.currency_id != x.payment_id.company_currency_id
        )

    def _l10n_ar_get_reconvertible(self):
        """Lines whose ARS values follow the payment currency ones: all but the ones of a posted payment, which keep
        what their entry booked."""
        return self.filtered(lambda x: x.payment_id.state == "draft" or not x.payment_id.use_payment_pro)

    def _l10n_ar_has_company_currency_amounts(self):
        """Lines that store their ARS values: the ones of AR payment pro payments."""
        return self.filtered(lambda x: x.payment_id.country_code == "AR" and x.payment_id.use_payment_pro)

    def _get_company_currency_amounts(self):
        """Base and amount of the line in company currency, the ones its journal item gets.

        The stored ARS values, so the entry, the certificate and the receipt do not convert the line back. For a
        line that does not store them, the line converted at the rate of the payment.
        """
        self.ensure_one()
        if self._l10n_ar_has_company_currency_amounts():
            return {"base_amount": self.l10n_ar_base_amount, "amount": self.l10n_ar_amount}
        company_currency = self.company_id.currency_id
        rate = self.payment_id.accounting_rate
        if not rate:
            return {"base_amount": 0.0, "amount": 0.0}
        return {
            "base_amount": company_currency.round(self.base_amount / rate),
            "amount": company_currency.round(self.amount / rate),
        }

    @api.onchange("l10n_ar_base_amount", "tax_id")
    def _onchange_l10n_ar_base_amount(self):
        typed_in_ars = (
            self._l10n_ar_get_typed_in_ars()
            - self._l10n_ar_get_computable_withholdings()
            - self._l10n_ar_get_suffered()
        )
        for line in typed_in_ars.filtered("tax_id"):
            line.l10n_ar_amount = line._l10n_ar_apply_withholding_tax(
                custom_base_amount=line.l10n_ar_base_amount, currency=line.comodel_company_currency_id
            )
        for line in self._l10n_ar_has_company_currency_amounts():
            line.base_amount = line.comodel_currency_id.round(
                line.l10n_ar_base_amount * line._l10n_ar_get_company_to_line_rate()
            )

    @api.onchange("l10n_ar_amount")
    def _onchange_l10n_ar_amount(self):
        for line in self._l10n_ar_has_company_currency_amounts():
            line.amount = line.comodel_currency_id.round(line.l10n_ar_amount * line._l10n_ar_get_company_to_line_rate())

    @api.depends(
        "tax_id",
        "payment_id.selected_debt",
        "payment_id.selected_debt_untaxed",
        "payment_id.withholdable_advanced_amount",
        "payment_id.unreconciled_amount",
        "payment_id.counterpart_rate",
        "payment_id.accounting_rate",
    )
    def _compute_base_amount(self):
        computable = self._l10n_ar_get_computable_withholdings()
        typed_in_ars = self._l10n_ar_get_typed_in_ars() - computable
        others = self - computable - typed_in_ars
        super(AccountPaymentWithholdingLine, others)._compute_base_amount()
        for line in others._l10n_ar_get_reconvertible():
            line.l10n_ar_base_amount = line._l10n_ar_to_company_currency(line.base_amount)
        for line in typed_in_ars:
            # a line created in the payment currency (by code or an import) gets its ARS from it
            if not line.l10n_ar_base_amount and line.base_amount:
                line.l10n_ar_base_amount = line._l10n_ar_to_company_currency(line.base_amount)
                continue
            line.base_amount = line.comodel_currency_id.round(
                line.l10n_ar_base_amount * line._l10n_ar_get_company_to_line_rate()
            )
        computable.payment_id._compute_to_pay_amount()
        for wth in computable:
            wth.l10n_ar_base_amount = wth._l10n_ar_get_base_company_currency()
            wth.base_amount = wth.comodel_currency_id.round(
                wth.l10n_ar_base_amount * wth._l10n_ar_get_company_to_line_rate()
            )

    def _l10n_ar_get_base_company_currency(self):
        """Base over the selected debt (untaxed, or with taxes for 'iibb_total') plus the advance, in company
        currency, with the ratio of the tax applied."""
        self.ensure_one()
        pay = self.payment_id
        tax = self.tax_id
        # si el adelanto es negativo estamos pagando parcialmente una factura y
        # _get_withholdable_advanced_amount nos devuelve el proporcional descontando el iva de lo que se paga
        advance_amount = pay.withholdable_advanced_amount
        if advance_amount < 0.0 and pay.to_pay_move_line_ids:
            sorted_to_pay_lines = sorted(pay.to_pay_move_line_ids, key=lambda a: a.date_maturity or a.date)
            # last line to be reconciled
            partial_line = sorted_to_pay_lines[-1]
            # Comparar en moneda B (ambos lados)
            if pay.destination_currency_id and pay.destination_currency_id != pay.company_currency_id:
                line_residual = abs(partial_line.amount_residual_currency)
            else:
                line_residual = abs(partial_line.amount_residual)
            if line_residual < abs(pay.withholdable_advanced_amount):
                raise UserError(
                    _(
                        "You selected a debt of %s but apparently want to pay %s. The selected debt includes some documents that cannot be paid (%s). You must remove those documents from the selected debt to correctly calculate withholdings."
                    )
                    % (
                        pay.selected_debt,
                        pay.to_pay_amount,
                        partial_line.move_id.display_name,
                    )
                )
            advance_amount = pay.unreconciled_amount
            if tax.l10n_ar_withholding_tax_type != "iibb_total":
                advance_amount = advance_amount * (pay.selected_debt_untaxed / pay.selected_debt)

        if tax.l10n_ar_withholding_tax_type == "iibb_total":
            base_in_b = pay.selected_debt + advance_amount
        else:
            base_in_b = pay.selected_debt_untaxed + advance_amount
        base_in_c = pay.company_currency_id.round(base_in_b * pay._get_withholding_rate())
        if tax.amount_type == "percent" and tax.ratio != 100:
            base_in_c *= tax.ratio / 100
        return base_in_c

    @api.depends("base_amount", "l10n_ar_base_amount", "tax_id", "payment_id.partner_id")
    def _compute_amount(self):
        computable = self._l10n_ar_get_computable_withholdings()
        # an amount that no longer matches the one the computation left is the one the user typed: it is theirs
        manual = computable.filtered(
            lambda x: x.comodel_currency_id.compare_amounts(x.amount, x.l10n_ar_computed_amount)
        )
        computable -= manual
        # a manual line of a payment in another currency stays typed in ARS: there the ARS amount is the one
        # the certificate says, and the payment currency follows it
        typed_in_ars = self._l10n_ar_get_typed_in_ars() - computable
        others = self - computable - typed_in_ars
        # a suffered line keeps the typed amount; only a line created with a base and no amount gets it computed
        typed = manual | others._l10n_ar_get_suffered().filtered(lambda x: not x.comodel_currency_id.is_zero(x.amount))
        for line in typed:
            line.amount = line.amount
        # the formula of the computation no longer explains an amount the user typed
        manual.ref = False
        super(AccountPaymentWithholdingLine, others - typed)._compute_amount()
        for line in others._l10n_ar_get_reconvertible():
            line.l10n_ar_amount = line._l10n_ar_to_company_currency(line.amount)
        for line in typed_in_ars:
            if not line.l10n_ar_amount and line.amount:
                line.l10n_ar_amount = line._l10n_ar_to_company_currency(line.amount)
                continue
            line.amount = line.comodel_currency_id.round(line.l10n_ar_amount * line._l10n_ar_get_company_to_line_rate())
        for line in computable:
            if not line.tax_id:
                line.amount = line.l10n_ar_amount = line.l10n_ar_computed_amount = 0.0
                line.ref = False
                continue
            amount_in_c, ref = line._l10n_ar_compute_withholding()
            line.l10n_ar_amount = line.comodel_company_currency_id.round(amount_in_c)
            line.amount = line.comodel_currency_id.round(line.l10n_ar_amount * line._l10n_ar_get_company_to_line_rate())
            line.l10n_ar_computed_amount = line.amount
            line.ref = ref

    def _l10n_ar_compute_withholding(self):
        """Withholding amount in company currency and the formula shown to the user, over the base of the line.

        Earnings: base plus what was paid to the partner this month, minus the non taxable amount, by the scale or
        the rate, minus what was already withheld this month. Other regimes: the rate, unless the payment or the
        base do not reach their minimum. In both cases the amount is 0 below the minimum withholding.
        """
        self.ensure_one()
        tax = self.tax_id
        company_currency = self.comodel_company_currency_id
        base_amount = self.l10n_ar_base_amount
        f = company_currency.format
        ref = False

        if tax.l10n_ar_withholding_tax_type in EARNINGS_TAX_TYPES:
            # The payment dialog has no partner field: an unsaved payment takes it from the
            # default of the action that opened it, so read it there when the record does not
            # carry it yet, and keep the accumulation of the period the real one.
            partner = self.payment_id.partner_id or self.env["res.partner"].browse(
                self.env.context.get("default_partner_id")
            )
            # _l10n_ar_get_period_accumulation expects a single partner. With none at all there
            # is nobody to accumulate from, which is the only case where zero is the answer.
            accumulation = (
                partner._l10n_ar_get_period_accumulation(
                    tax=tax, date=self.comodel_date, exclude_payment=self.payment_id._origin
                )
                if partner
                else {"base": 0.0, "withheld": 0.0}
            )
            same_period_base, same_period_withheld = accumulation["base"], accumulation["withheld"]
            net_amount = max(0, base_amount + same_period_base - tax.l10n_ar_non_taxable_amount)
            if net_amount <= 0:
                ref = f"{f(base_amount)} + {f(same_period_base)} - {f(tax.l10n_ar_non_taxable_amount)} = {f(base_amount + same_period_base - tax.l10n_ar_non_taxable_amount)} (no corresponde aplicar)"
            if tax.l10n_ar_withholding_tax_type == "earnings_scale":
                if not tax.l10n_ar_scale_id:
                    raise RedirectWarning(
                        _(
                            "Withholding tax '%s' (id: %s) is of type earnings scale but has no scale defined (field l10n_ar_scale_id). Please define a scale in the tax configuration."
                        )
                        % (tax.name, tax.id),
                        {
                            "view_mode": "form",
                            "res_model": "account.tax",
                            "type": "ir.actions.act_window",
                            "res_id": tax.id,
                            "views": [[False, "form"]],
                        },
                        _("Configure tax"),
                    )
                tax_amount = tax.l10n_ar_scale_id._l10n_ar_get_tax_amount_from_bracket(net_amount)
                bracket = self._l10n_ar_get_scale_bracket(net_amount)
                ref = (
                    ref
                    or f"({f(base_amount)} + {f(same_period_base)} - {f(tax.l10n_ar_non_taxable_amount)} - {f(bracket.from_amount)}) * {bracket.percentage}% + {f(bracket.fixed_amount)} - {f(same_period_withheld)}"
                )
            else:
                tax_amount = self._l10n_ar_apply_withholding_tax(
                    custom_base_amount=net_amount, currency=company_currency
                )
                ref = f"({f(base_amount)} + {f(same_period_base)} - {f(tax.l10n_ar_non_taxable_amount)}) * {abs(tax.amount)}% - {f(same_period_withheld)}"
            tax_amount -= same_period_withheld
        else:
            # Gates por pago y por base, en el orden normativo definido en la spec.
            if (
                tax.l10n_ar_payment_minimum_threshold
                and self.payment_id.to_pay_amount <= tax.l10n_ar_payment_minimum_threshold
            ):
                return 0.0, False
            if tax.l10n_ar_base_minimum_threshold and base_amount <= tax.l10n_ar_base_minimum_threshold:
                return 0.0, False
            tax_amount = self._l10n_ar_apply_withholding_tax(custom_base_amount=base_amount, currency=company_currency)

        if tax.l10n_ar_minimum_threshold > tax_amount:
            tax_amount = 0.0
        return tax_amount, ref

    def _l10n_ar_get_scale_bracket(self, net_amount):
        """Bracket of the scale used for net_amount, the same one _l10n_ar_get_tax_amount_from_bracket picks."""
        lines = self.tax_id.l10n_ar_scale_id.line_ids
        bracket = lines.filtered(lambda line: line.from_amount <= net_amount < line.to_amount)[:1]
        if not bracket:
            highest_bracket = lines.sorted("to_amount")[-1:]
            if net_amount >= highest_bracket.to_amount:
                bracket = highest_bracket
        return bracket

    @api.constrains("base_amount")
    def _constrains_base_amount(self):
        # A draft payment pro payment proposes its lines before the debt is selected, so the base can still be 0:
        # lines without withholding are dropped when posting.
        # A suffered withholding has no base unless the user types it, as in 19.
        without_base = (self._l10n_ar_get_computable_withholdings() | self._l10n_ar_get_suffered()).filtered(
            lambda x: x.comodel_currency_id.is_zero(x.base_amount)
        )
        return super(AccountPaymentWithholdingLine, self - without_base)._constrains_base_amount()

    def _prepare_withholding_amls_create_values(self):
        res = super()._prepare_withholding_amls_create_values()
        if self and self.payment_id.use_payment_pro:
            res = self._l10n_ar_merge_base_amls(res)
        # suffered withholdings without base would book base lines in zero
        if self and self == self._l10n_ar_get_suffered():
            currency = self.payment_id.currency_id
            company_currency = self.payment_id.company_currency_id
            res = [
                vals
                for vals in res
                if not (
                    currency.is_zero(vals.get("amount_currency", 0.0))
                    and company_currency.is_zero(vals.get("balance", 0.0))
                )
            ]
        return res

    def _l10n_ar_merge_base_amls(self, values):
        """One pair of base journal items per base amount, as in 19.0.

        The core books a pair per withholding, so two withholdings over the same base leave four base items
        instead of two. A base item that books the same amount on the same account as an earlier one is
        dropped, and the one that stays carries the taxes and the tax tags of both: the amounts are not added
        up, since they are the same base counted twice.
        """
        kept_by_base = {}
        merged = []
        for vals in values:
            if vals.get("tax_repartition_line_id"):
                merged.append(vals)
                continue
            base = json.dumps(
                [
                    vals.get("account_id"),
                    vals.get("currency_id"),
                    vals.get("partner_id"),
                    vals.get("analytic_distribution"),
                    vals.get("amount_currency"),
                    vals.get("balance"),
                ],
                sort_keys=True,
                default=str,
            )
            kept = kept_by_base.get(base)
            if kept is None:
                kept_by_base[base] = vals
                merged.append(vals)
                continue
            for field in ("tax_ids", "tax_tag_ids"):
                ids = set(self._get_command_set_ids(kept.get(field))) | set(self._get_command_set_ids(vals.get(field)))
                if ids:
                    kept[field] = [Command.set(sorted(ids))]
        return merged

    @staticmethod
    def _get_command_set_ids(commands):
        """IDs of a ``[Command.set([...])]`` value, empty when there is none."""
        return next((command[2] for command in commands or [] if command[0] == Command.SET), [])

    def _prepare_base_line_for_taxes_computation(self):
        """Value the withholding at the rate of the payment, the one its liquidity line uses, not the one of the day."""
        base_line = super()._prepare_base_line_for_taxes_computation()
        payment = self.payment_id
        rate = payment.accounting_rate
        if not payment.use_payment_pro or not rate or payment.currency_id == self.company_id.currency_id:
            return base_line
        amounts = self._get_company_currency_amounts()
        base_line["rate"] = rate
        base_line["manual_total_excluded"] = amounts["base_amount"]
        for tax_amounts in (base_line.get("manual_tax_amounts") or {}).values():
            tax_amounts["base_amount"] = amounts["base_amount"]
            tax_amounts["tax_amount"] = -amounts["amount"]
        return base_line

    def _get_withholding_tax(self):
        """Return the applicable withheld tax (used by the AR exports)."""
        self.ensure_one()
        return self.tax_id

    ########################
    # EARNING COMPUTE HELPERS
    ########################

    def _get_same_period_withholdings_domain(self):
        """Posted earnings withholding lines of the same regime and commercial partner, from the first day of the
        month to the date of the payment."""
        self.ensure_one()
        to_date = self.payment_id.date or fields.Date.context_today(self)
        from_date = to_date + relativedelta(day=1)
        return [
            # same legal entity as the accumulation (account_ux), on company_id like any company domain
            *self.env["account.move.line"]._check_company_domain(self.tax_id.company_id),
            ("payment_id.state", "in", ["paid", "reconciled"]),
            ("tax_id.l10n_ar_code", "=", self.tax_id.l10n_ar_code),
            ("tax_id.l10n_ar_withholding_tax_type", "in", list(EARNINGS_TAX_TYPES)),
            ("payment_id.partner_id.commercial_partner_id", "=", self.payment_id.partner_id.commercial_partner_id.id),
            ("payment_id.date", "<=", to_date),
            ("payment_id.date", ">=", from_date),
        ]

    ##########
    # ACTIONS
    ##########

    def action_l10n_ar_payment_withholding_tree(self):
        """Open a list view showing previous withholdings."""
        return {
            "name": _("Previous Withholdings"),
            "type": "ir.actions.act_window",
            "res_model": "account.payment.withholding.line",
            "view_mode": "list",
            "view_id": self.env.ref("l10n_ar_tax.view_l10n_ar_payment_withholding_tree").id,
            "domain": self._get_same_period_withholdings_domain(),
        }
