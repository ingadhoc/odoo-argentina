##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.sql import column_exists, create_column


class AccountPayment(models.Model):
    _inherit = "account.payment"

    l10n_ar_withholding_line_ids = fields.One2many(
        "l10n_ar.payment.withholding",
        "payment_id",
        string="Withholdings Lines",
        compute="_compute_l10n_ar_withholding_line_ids",
        readonly=False,
        store=True,
    )
    withholdings_amount = fields.Monetary(
        compute="_compute_withholdings_amount",
        currency_field="destination_currency_id",
    )
    l10n_ar_fiscal_position_id = fields.Many2one(
        "account.fiscal.position",
        string="Fiscal Position",
        check_company=True,
        compute="_compute_fiscal_position_id",
        store=True,
        readonly=False,
        domain="[('id', 'in', l10n_ar_allowed_fiscal_position_ids)]",
    )
    l10n_ar_allowed_fiscal_position_ids = fields.Many2many(
        "account.fiscal.position",
        string="Allowed Fiscal Positions",
        compute="_compute_l10n_ar_allowed_fiscal_position_ids",
    )

    def _auto_init(self):
        # create the columns by hand so that installing does not queue a recompute over the whole
        # payment history: on a big database that sweep goes over the worker time limit and the
        # install dies half way through
        if not column_exists(self.env.cr, "account_payment", "l10n_ar_fiscal_position_id"):
            # left empty on purpose: only draft supplier payments end up with one, and those are
            # computed from _l10n_ar_update_taxes
            create_column(self.env.cr, "account_payment", "l10n_ar_fiscal_position_id", "int4")
        if not column_exists(self.env.cr, "account_payment", "withholdable_advanced_amount"):
            # DEFAULT 0 fills the existing rows without rewriting the table (postgres keeps it as
            # metadata), so they hold the same 0.0 the compute would have stored. Leaving them NULL
            # reads as 0.0 too, but is not matched by a `= 0` domain. The default is dropped right
            # away so the column ends up exactly as the ORM would have created it
            self.env.cr.execute("ALTER TABLE account_payment ADD COLUMN withholdable_advanced_amount numeric DEFAULT 0")
            self.env.cr.execute("ALTER TABLE account_payment ALTER COLUMN withholdable_advanced_amount DROP DEFAULT")
            # only the payments carrying an advance need the backfill. It is not narrowed to the
            # draft ones: unreconciled_amount does not change when a payment is reset to draft, so
            # the compute would never fill them again
            self.env.cr.execute(
                "UPDATE account_payment SET withholdable_advanced_amount = unreconciled_amount"
                " WHERE unreconciled_amount <> 0"
            )
        return super()._auto_init()

    @api.depends("company_id")
    def _compute_l10n_ar_allowed_fiscal_position_ids(self):
        FiscalPosition = self.env["account.fiscal.position"]
        for rec in self:
            rec.l10n_ar_allowed_fiscal_position_ids = FiscalPosition._l10n_ar_withholding_positions_for(rec.company_id)

    @api.depends("to_pay_move_line_ids", "partner_id", "payment_method_line_id")
    def _compute_fiscal_position_id(self):
        for rec in self:
            # a non draft payment keeps its fiscal position: it is the one its withholdings were computed with
            if rec.state != "draft":
                continue
            if (
                rec.partner_type != "supplier"
                or rec.country_code != "AR"
                or not rec.use_payment_pro
                or self.env.context.get("create_and_new")
            ):
                rec.l10n_ar_fiscal_position_id = False
                continue
            # si estamos pagando todas las facturas de misma delivery address usamos este dato para computar la
            # fiscal position
            addresses = rec.to_pay_move_line_ids.mapped("move_id.partner_shipping_id")
            if len(addresses) == 1:
                address = addresses
            else:
                address = rec.partner_id
            rec.l10n_ar_fiscal_position_id = (
                self.env["account.fiscal.position"]
                .with_company(rec.company_id)
                .with_context(l10n_ar_withholding=True)
                ._get_fiscal_position(address)
            )

    @api.constrains("l10n_ar_withholding_line_ids", "partner_id")
    def _check_partner_for_withholdings(self):
        for rec in self:
            if rec.l10n_ar_withholding_line_ids and not rec.partner_id:
                raise ValidationError(_("Partner must be set on the payment to compute withholdings"))

    def _get_withholding_rate(self):
        """Tasa efectiva B->C para convertir base de retención a ARS.
        Devuelve multiplicador directo: base_in_B * rate = base_in_C.
        Ejemplo: B=USD, C=ARS, rate=1200 -> 100 USD * 1200 = 120.000 ARS.

        Usa las tasas configuradas en el pago (no la tasa spot) para respetar
        ediciones manuales del usuario. Fórmula: C/B = (C/A) * (A/B)
        = (1/accounting_rate) / counterpart_rate.
        """
        self.ensure_one()
        if not self.destination_currency_id or self.destination_currency_id == self.company_currency_id:
            return 1.0
        accounting = self.accounting_rate or 1.0  # A/C
        counterpart = self.counterpart_rate or 1.0  # B1/A (B1 ≈ B en casos típicos)
        # C/B = (C/A) * (A/B) = (1/accounting_rate) * (1/counterpart_rate)
        return (1.0 / accounting) / counterpart

    @api.depends(
        "l10n_ar_withholding_line_ids.amount",
        "accounting_rate",
        "counterpart_rate",
        "destination_currency_id",
        "company_currency_id",
    )
    def _compute_withholdings_amount(self):
        for rec in self:
            if rec.l10n_ar_withholding_line_ids and rec.destination_currency_id:
                total_ars = sum(rec.l10n_ar_withholding_line_ids.mapped("amount"))
                rate = rec._get_withholding_rate()
                rec.withholdings_amount = rec.destination_currency_id.round(total_ars / rate) if rate else 0.0
            else:
                rec.withholdings_amount = 0.0

    def _get_withholding_move_line_default_values(self):
        return {}

    @api.depends("withholdings_amount")
    def _compute_payment_total(self):
        super()._compute_payment_total()
        for rec in self:
            rec.payment_total += rec.withholdings_amount

    # por ahora no nos funciona computarlas, se duplica el importe. Igual conceptualemnte el onchange acá por ahí
    # está bien porque en realidad es una "sugerencia" actualizar el amount al usuario
    # @api.depends('withholdings_amount')
    # def _compute_amount(self):
    #     latam_checks = self.filtered(lambda x: x._is_latam_check_payment())
    #     super(AccountPayment, latam_checks)._compute_amount()
    #     for rec in (self - latam_checks):
    def _l10n_ar_destination_to_amount_currency(self, value):
        """Convert ``value`` from destination_currency_id (B2) to the journal currency (A) of ``amount``."""
        self.ensure_one()
        if self.counterpart_currency_id != self.destination_currency_id:
            # B1 ≠ B2 (reconcile cases 8, 10): B2=C siempre.
            # Convertir C→A: amount_A = amount_C * accounting_rate (= A/C).
            return value * (self.accounting_rate or 1.0)
        # B1 = B2 (caso normal): value en B1/B2, counterpart_rate = B1/A.
        counterpart = self.counterpart_rate
        return value / counterpart if counterpart else value

    @api.onchange("withholdings_amount")
    def _onchange_withholdings(self):
        # solo queremos re-computar en pagos de proveedor
        # with third party checks the amount is the sum of the selected checks, so it is only netted
        # while no check is selected yet (e.g. a payment opened from the bill with a checks journal),
        # otherwise the gross amount stays when the journal is changed afterwards
        for rec in self.filtered(
            lambda x: (
                x.partner_type == "supplier"
                and (
                    x.payment_method_code
                    not in [
                        "in_third_party_checks",
                        "out_third_party_checks",
                        "return_third_party_checks",
                        "new_third_party_checks",
                    ]
                    or not x._get_latam_checks()
                )
            )
        ):
            # payment_difference está en B2 (destination_currency_id).
            # Necesitamos convertirlo a A (moneda del journal) para ajustar rec.amount.
            amount = rec.amount + rec._l10n_ar_destination_to_amount_currency(rec.payment_difference)
            # no pasamos a importes negativos (por ej. si se ponen retenciones grandes) porque es molesto
            # empieza a salir un raise que no deja editar cosas
            rec.amount = amount if amount > 0 else 0
            # Sincronizar amount_exact con el nuevo amount para mantener consistencia
            if rec.currency_id and not rec.currency_id.is_zero(rec.amount - rec.amount_exact):
                rec.amount_exact = rec.amount
            # rec.unreconciled_amount = rec.to_pay_amount - rec.selected_debt

    @api.onchange("partner_id")
    def _onchange_partner_id(self):
        for rec in self:
            if rec.partner_id != rec._origin.partner_id:
                rec._onchange_withholdings()

    # # ver mensaje en commit
    # @api.onchange('to_pay_amount', 'withholdable_advanced_amount', 'partner_id')
    # def _onchange_to_pay_amount(self):
    #     # para muchas retenciones es necesario que el partner este seteado, solo calculamos si viene definido
    #     for rec in self.filtered('partner_id'):
    #         # el compute_withholdings o el _compute_withholdings?
    #         rec._compute_withholdings()
    #         # rec.force_amount_company_currency += rec.payment_difference
    #         # rec.unreconciled_amount = rec.to_pay_amount - rec.selected_debt

    def _l10n_ar_remove_zero_withholding_lines(self):
        """Elimina las líneas de retención que no arrojan retención (importe 0) al postear
        el pago, para que no queden en el pago ni ensucien la vista/reportes.
        Ganancias se conserva siempre: su base acumulada puede requerir el apunte contable
        aunque el importe sea 0. Usamos ``currency_id.is_zero`` (mismo criterio que
        account_tax_settlement al saltear líneas en cero) para contemplar el redondeo."""
        for rec in self:
            is_zero = rec.company_id.currency_id.is_zero
            zero_lines = rec.l10n_ar_withholding_line_ids.filtered(
                lambda line: line.tax_id.l10n_ar_tax_type not in ["earnings", "earnings_scale"] and is_zero(line.amount)
            )
            if zero_lines:
                rec.l10n_ar_withholding_line_ids = [Command.unlink(line.id) for line in zero_lines]

    def _prepare_move_withholding_lines(self, default_values):
        res = super()._prepare_move_withholding_lines(default_values)
        if self.is_internal_transfer:
            return res

        self.ensure_one()
        sign = 1
        if self.payment_type == "outbound":
            sign = -1

        conversion_rate = self.accounting_rate or 1.0
        # Cuando el pago es en moneda extranjera (A≠C), las retenciones se calculan en moneda de la compañía (ARS).
        # Usamos moneda de la compañía en las move lines de retención para evitar que _inverse_amount_currency
        # recalcule el balance a partir de un amount_currency redondeado en moneda extranjera, lo que produce
        # diferencias de redondeo (ej: 84,894.75 ARS -> 60 USD -> 84,900 ARS en el roundtrip).
        use_company_currency = self.currency_id != self.company_id.currency_id

        # Omitimos apuntes contables para líneas que no sean de ganancias y tengan importe cero;
        # el resto (ganancias, o no-ganancias con importe > 0) sí genera apunte.
        lines_with_accounting_entry = self.l10n_ar_withholding_line_ids.filtered(
            lambda l: l.tax_id.l10n_ar_tax_type in ["earnings", "earnings_scale"] or l.amount
        )

        # Caso A=C (ej: pago en ARS) pero B≠C (ej: deuda en USD).
        # Las withholding lines SIEMPRE van en ARS (currency_id=C) con balance y amount_currency en ARS.
        # Odoo base resta withholding_amount_currency de la liquidez; si la línea fuera en USD haría
        # -1.707.676 - (-25 USD) en ARS → desbalance. Al mantener currency_id=ARS el resta es en ARS:
        # -1.707.676 - (-50.000) = -1.657.676, que es correcto.
        # El ajuste en USD para la contrapartida (AP) se hace en _prepare_move_lines_per_type.

        for line in lines_with_accounting_entry:
            # nuestro approach esta quedando distinto al del wizard. En nuestras lineas tenemos los importes en moneda
            # de la cia, por lo cual el line.amount aca representa eso y tenemos que convertirlo para el amount_currency

            __, account_id, tax_repartition_line_id, __ = line._tax_compute_all_helper()
            balance = self.company_id.currency_id.round(sign * line.amount)
            if use_company_currency:
                # A≠C: usar ARS directo para evitar rounding en moneda extranjera
                amount_currency = balance
                currency_id = self.company_id.currency_id.id
            else:
                # A=C (ARS) o A=B=C: currency_id=ARS, amount_currency=balance
                # Multiplicar C→A: amount_A = amount_C * (A/C) = amount_C * accounting_rate
                amount_currency = self.currency_id.round(balance * conversion_rate)
                currency_id = self.currency_id.id
            res.append(
                {
                    **self._get_withholding_move_line_default_values(),
                    "name": line.name,
                    "account_id": account_id,
                    "balance": balance,
                    "amount_currency": amount_currency,
                    "currency_id": currency_id,
                    "tax_base_amount": sign * line.base_amount,
                    "tax_repartition_line_id": tax_repartition_line_id,
                }
            )

        for base_amount in list(set(lines_with_accounting_entry.mapped("base_amount"))):
            withholding_lines = lines_with_accounting_entry.filtered(lambda x: x.base_amount == base_amount)
            nice_base_label = ",".join(withholding_lines.filtered("name").mapped("name"))
            account_id = self.company_id.l10n_ar_tax_base_account_id.id
            balance = self.company_id.currency_id.round(sign * base_amount)
            if use_company_currency:
                amount_currency = balance
                currency_id = self.company_id.currency_id.id
            else:
                # informamos el amount_currency para que Odoo no resetee el balance a 0.0 por inconsistencia de moneda
                # Multiplicar C→A: amount_A = amount_C * (A/C) = amount_C * accounting_rate
                amount_currency = self.currency_id.round(balance * conversion_rate)
                currency_id = self.currency_id.id
            res.append(
                {
                    **self._get_withholding_move_line_default_values(),
                    "name": _("Withholding Base: ") + nice_base_label,
                    "tax_ids": [Command.set(withholding_lines.mapped("tax_id").ids)],
                    "account_id": account_id,
                    "balance": balance,
                    "amount_currency": amount_currency,
                    "currency_id": currency_id,
                }
            )
            res.append(
                {
                    **self._get_withholding_move_line_default_values(),  # Counterpart 0 operation
                    "name": _("Withholding Base Cont: ") + nice_base_label,
                    "account_id": account_id,
                    "balance": -balance,
                    "amount_currency": -amount_currency,
                    "currency_id": currency_id,
                }
            )

        return res

    def _prepare_move_lines_per_type(self, write_off_line_vals=None, force_balance=None):
        res = super()._prepare_move_lines_per_type(write_off_line_vals=write_off_line_vals, force_balance=force_balance)

        # we adjust liquidity and counterpart lines because in ARG payment amount is already net of withholdings
        # whereas odoo expects it to be gross and subtracts withholdings from it.
        wth_lines = res.get("withholding_lines", [])
        if wth_lines:
            wth_balance = sum(line["balance"] for line in wth_lines)
            # Suma directa de amount_currency de las líneas de retención.
            # Todas las withholding lines están en ARS (currency_id=C), así que este valor
            # está siempre en ARS independientemente del caso (A=C o A≠C).
            raw_wth_amount_currency = sum(line["amount_currency"] for line in wth_lines)

            # Caso A=C (ej: ARS) pero B≠C (ej: USD): las withholding lines están en ARS.
            # La contrapartida AP está en USD (payment_pro la puso en counterpart_currency_id).
            # Necesitamos restar el equivalente USD de las retenciones del amount_currency de la AP.
            counterpart_is_foreign = (
                self.currency_id == self.company_id.currency_id
                and self.counterpart_currency_id
                and self.counterpart_currency_id != self.company_currency_id
            )

            # Para ajustar la liquidez y la contrapartida necesitamos el equivalente en moneda del pago (A).
            # Cuando A≠C (journal en divisa, ej: USD), las wth lines están en ARS (C); convertir C→A
            # multiplicando por accounting_rate (= A/C): amount_A = amount_C * (A/C).
            # Cuando A=C (journal en ARS), raw_wth_amount_currency ya está en A → mismo valor.
            if self.currency_id != self.company_id.currency_id:
                conversion_rate = self.accounting_rate or 1.0
                wth_amount_currency_pay = self.currency_id.round(wth_balance * conversion_rate)
            else:
                wth_amount_currency_pay = raw_wth_amount_currency

            foreign_journal = self.currency_id != self.company_id.currency_id

            liquidity_lines = res.get("liquidity_lines", [])
            # ¿La liquidez ya viene dividida en una línea por cheque?  Con el PR odoo#248741
            # (`l10n_latam_check._prepare_move_liquidity_lines`) sí, y ahí `l10n_latam_check_ux` ya
            # dejó liquidez y contrapartida al bruto: los ajustes de abajo duplicarían la retención.
            # Sin ese PR la liquidez llega en UNA línea y neta —el core le resta las retenciones en
            # `account/models/account_payment.py`— y `l10n_latam_check_ux` se abstiene por falta de
            # líneas por cheque, así que los ajustes son imprescindibles: si no, el asiento del pago
            # cierra con liquidez y contrapartida netas y `_l10n_latam_check_split_move` revienta con
            # "El asiento no está balanceado" por el importe de la retención.  Preguntar por los
            # cheques del pago, en vez de por la forma de la liquidez, dejaba ese caso sin dueño.
            liquidity_split_by_check = bool(liquidity_lines and liquidity_lines[0].get("l10n_latam_check_ids"))
            if not liquidity_split_by_check and liquidity_lines:
                if foreign_journal:
                    # A≠C: base Odoo sumó withholding amount_currency (ARS) dentro de la
                    # liquidez en USD, mezclando monedas.  payment_pro luego recalculó el
                    # balance a partir del amount_currency corrupto, amplificando el error.
                    # Reconstruimos la liquidez desde self.amount (neto en moneda A).
                    sign = -1 if self.payment_type == "outbound" else 1
                    liquidity_lines[0]["amount_currency"] = sign * self.amount
                    liquidity_lines[0]["balance"] = liquidity_lines[0]["amount_currency"] / conversion_rate
                else:
                    liquidity_lines[0]["balance"] += wth_balance
                    # Revertimos el ajuste de amount_currency que hizo base Odoo.
                    # Usamos wth_amount_currency_pay (en moneda A) para que el ajuste sea en la
                    # moneda correcta del journal. Cuando A=C coincide con raw_wth_amount_currency.
                    liquidity_lines[0]["amount_currency"] += wth_amount_currency_pay
                # if after adjustment the liquidity line is 0, we remove it
                # esto podria ir a payment_pro y que cualquier liquidity line en zero no se cree (Es para caso de
                # puro write off y/o solo retenciones)
                if self.company_currency_id.is_zero(liquidity_lines[0]["balance"]):
                    res["liquidity_lines"] = []
            counterpart_lines = res.get("counterpart_lines", [])
            if counterpart_lines:
                if not liquidity_split_by_check:
                    # When liquidity_split_by_check, account_payment_pro already computed counterpart correctly
                    # using the sum of ALL liq lines (one per check) plus wth total. Touching it
                    # here would either double-count wth (non-foreign case) or overwrite the correct
                    # multi-check sum with a single-line value (foreign case). Both produce an
                    # "Automatic Balancing Line" equal to wth_balance or the missing checks' balance.
                    if foreign_journal:
                        # Recalcular balance de la contrapartida para cerrar el asiento:  el que
                        # vino de payment_pro se derivó del amount_currency corrupto de la liquidez.
                        wo_balance = sum(line["balance"] for line in res.get("write_off_lines", []))
                        liq_balance = sum(line["balance"] for line in liquidity_lines) if liquidity_lines else 0
                        counterpart_lines[0]["balance"] = -liq_balance - wo_balance - wth_balance
                    else:
                        # the counterpart line (debt) should be the gross amount (net + withholdings)
                        counterpart_lines[0]["balance"] -= wth_balance
                if counterpart_is_foreign:
                    # A=C=ARS, B1=USD: la AP está en USD. Restarle el equivalente B1 de las retenciones.
                    # Las withholding lines están en ARS (C=A aquí), así que convertimos C→B1
                    # multiplicando por counterpart_rate (= B1/A = B1/C).
                    # Nota: no usamos _get_withholding_rate() porque cuando B2=C devuelve 1.0 (caso 8),
                    # lo que produciría sumar ARS a un amount_currency en USD.
                    wth_amount_in_b = self.counterpart_currency_id.round(wth_balance * (self.counterpart_rate or 1.0))
                    counterpart_lines[0]["amount_currency"] -= wth_amount_in_b
                elif not liquidity_split_by_check and not (
                    self.counterpart_currency_id and self.counterpart_currency_id != self.currency_id
                ):
                    # Solo ajustamos amount_currency de la contrapartida si B1 == A (misma moneda).
                    # Cuando B1 != A (y no es el caso counterpart_is_foreign), el amount_currency ya
                    # refleja el total en B1 y no hay que restarle el equivalente en A de las retenciones.
                    # Usamos el equivalente en moneda del pago (no la suma raw) para que el
                    # amount_currency de la contrapartida quede correctamente en la moneda del pago.
                    # Mismo razonamiento que para balance: liquidity_split_by_check implica que account_payment_pro
                    # ya computó amount_currency correctamente.
                    counterpart_lines[0]["amount_currency"] -= wth_amount_currency_pay

                # Cuando cp.currency_id == company_currency_id (caso A=C=ARS), balance y
                # amount_currency deben ser idénticos. Si payment_pro corrigió el balance pero
                # amount_currency quedó en el valor corrupto de base Odoo (p.ej. 980 vs 1010),
                # Odoo puede usar amount_currency como autoridad y reescribir el balance, dejando
                # el asiento desbalanceado en la diferencia → "Automatic Balancing Line".
                # Esto ocurre con liquidity_split_by_check porque l10n_ar_tax no ajusta amount_currency en ese caso.
                if counterpart_lines[0].get("currency_id") == self.company_currency_id.id:
                    counterpart_lines[0]["amount_currency"] = counterpart_lines[0]["balance"]

        return res

    def action_post(self):
        self._l10n_ar_remove_zero_withholding_lines()
        for rec in self:
            commands = []
            for line in rec.l10n_ar_withholding_line_ids:
                if not line.name or line.name == "/":
                    if line.tax_id.l10n_ar_withholding_sequence_id:
                        commands.append(
                            Command.update(
                                line.id,
                                {
                                    "name": line.tax_id.l10n_ar_withholding_sequence_id.next_by_id()
                                    if line.amount
                                    else "/"
                                },
                            )
                        )
                    else:
                        raise UserError(
                            _("Please enter withholding number for tax %s or configure a sequence on that tax")
                            % line.tax_id.name
                        )
            if commands:
                rec.l10n_ar_withholding_line_ids = commands

        return super().action_post()

    def action_draft(self):
        # The supplier payment receipt PDF is cached (attachment_use on
        # account.report_payment_receipt). Resetting to draft means the payment
        # may be edited (amounts, withholdings, reconciliation) and reposted
        # under the same name, which would otherwise serve the stale cached PDF.
        # Drop the cached receipt so it is regenerated on the next render.
        self._unlink_cached_payment_receipt()
        self._unlink_cached_withholding_certificates()
        return super().action_draft()

    def _l10n_ar_withholding_certificates_filename(self):
        """Filename of the single PDF holding all the withholding certificates
        of this payment (one page per withholding). Shared by the preview and
        the sending path of mail.compose.message."""
        self.ensure_one()
        return "Certificados de Retención - %s.pdf" % (self.name or "").replace("/", "_")

    def _unlink_cached_withholding_certificates(self):
        # Same rationale as _unlink_cached_payment_receipt: the certificate of
        # each withholding line is cached (attachment_use on
        # l10n_ar_tax.action_report_withholding_certificate) and becomes stale
        # if the payment is edited and reposted under the same name.
        report = self.env.ref("l10n_ar_tax.action_report_withholding_certificate", raise_if_not_found=False)
        if not report:
            return
        for withholding in self.l10n_ar_withholding_line_ids:
            attachment = report.retrieve_attachment(withholding)
            if attachment:
                attachment.unlink()

    def _unlink_cached_payment_receipt(self):
        report = self.env.ref("account.action_report_payment_receipt", raise_if_not_found=False)
        if not report:
            return
        for payment in self:
            # retrieve_attachment evalúa la misma expresión `attachment` del
            # reporte (devuelve None si no corresponde cachear, p.ej. clientes).
            attachment = report.retrieve_attachment(payment)
            if attachment:
                attachment.unlink()

    @api.model
    def _get_trigger_fields_to_synchronize(self):
        res = super()._get_trigger_fields_to_synchronize()
        return res + ("l10n_ar_withholding_line_ids",)

    ###################################################
    # desde account_withholding_automatic payment.group
    ###################################################

    # withholdings_amount = fields.Monetary(
    #     compute='_compute_withholdings_amount'
    # )
    withholdable_advanced_amount = fields.Monetary(
        "Adjustment / Advance (untaxed)",
        help="Used for withholdings calculation",
        currency_field="destination_currency_id",
        compute="_compute_withholdable_advanced_amount",
        copy=False,
        store=True,
        readonly=False,
    )
    selected_debt_untaxed = fields.Monetary(
        # string='To Pay lines Amount',
        compute="_compute_selected_debt_untaxed",
        currency_field="destination_currency_id",
    )
    matched_amount_untaxed = fields.Monetary(
        compute="_compute_matched_amount_untaxed",
        currency_field="currency_id",
    )

    def _compute_matched_amount_untaxed(self):
        """Lo separamos en otro metodo ya que es un poco mas costoso y no se
        usa en conjunto con matched_amount
        """
        for rec in self:
            rec.matched_amount_untaxed = 0.0
            if rec.state != "posted":
                continue
            matched_amount_untaxed = 0.0
            sign = rec.payment_type == "outbound" and -1.0 or 1.0
            for line in rec.matched_move_line_ids.with_context(matched_payment_ids=rec.ids):
                invoice = line.move_id
                factor = invoice and invoice._get_tax_factor() or 1.0
                # TODO implementar
                matched_amount_untaxed += line.payment_matched_amount * factor
            rec.matched_amount_untaxed = sign * matched_amount_untaxed

    @api.depends("to_pay_move_line_ids", "destination_currency_id", "company_currency_id", "payment_type")
    def _compute_selected_debt_untaxed(self):
        for rec in self:
            selected_debt_untaxed = 0.0
            for line in rec.to_pay_move_line_ids._origin:
                factor = line.move_id._get_tax_factor() if line.move_id else 1.0
                if rec.destination_currency_id and rec.destination_currency_id != rec.company_currency_id:
                    selected_debt_untaxed += line.amount_residual_currency * factor
                else:
                    selected_debt_untaxed += line.amount_residual * factor
            rec.selected_debt_untaxed = selected_debt_untaxed * (-1.0 if rec.payment_type == "outbound" else 1.0)

    @api.depends("unreconciled_amount")
    def _compute_withholdable_advanced_amount(self):
        for rec in self:
            rec.withholdable_advanced_amount = rec.unreconciled_amount

    @api.depends("l10n_ar_fiscal_position_id", "partner_id", "company_id", "date")
    def _compute_l10n_ar_withholding_line_ids(self):
        # no entiendo porque pero acá viene un active_test=False que se termina propagando a computed fields que
        # también dependan de partner_id, por ahora forzamos active_test=True para que aguas arriba todo se compute bien
        # metodo completamente analogo a payment.register._compute_l10n_ar_withholding_ids
        # a non draft payment keeps its lines: rebuilding them drops the number, base and amount of its journal entry
        for rec in self.with_context(active_test=True).filtered(
            lambda x: x.partner_type == "supplier" and x.state == "draft"
        ):
            date = rec.date or fields.Date.context_today(rec)
            withholdings = [Command.clear()]
            if rec.l10n_ar_fiscal_position_id.l10n_ar_tax_ids:
                taxes = rec.l10n_ar_fiscal_position_id._l10n_ar_add_taxes(
                    rec.partner_id, rec.company_id, date, "withholding", rec
                )
                withholdings += [Command.create({"tax_id": x.id}) for x in taxes]
            rec.l10n_ar_withholding_line_ids = withholdings

    def compute_to_pay_amount_for_check(self):
        checks_payments = self.filtered(
            lambda x: x.payment_method_code in ["in_third_party_checks", "out_third_party_checks"]
        )
        for rec in checks_payments.with_context(skip_account_move_synchronization=True):
            # dejamos 230 porque el hecho de estar usando valor de "$2" abajo y subir de a un centavo hace podamos necesitar
            # 200 intento solo en esa seccion
            # deberiamos ver de ir aproximando de otra manera
            remining_attemps = 230
            while not rec.currency_id.is_zero(rec.payment_difference):
                if remining_attemps == 0:
                    raise UserError(
                        _(
                            'Maximum attempts reached. Could not compute the amount to pay. The last amount we reached was "%s"'
                        )
                        % rec.to_pay_amount
                    )
                remining_attemps -= 1
                # el payment difference es negativo, para entenderlo mejor lo pasamos a postivo
                # por ahora, arbitrariamente, si la diferencia es mayor a 2 vamos sumando la payment difference
                # para llegar mas rapido al numero
                # cuando ya estamos cerca del numero empezamos a sumar de a 1 centavo.
                # no lo hacemos siempre sumando el difference porque podria ser que por temas de redondeo o escalamiento
                # nos pasemos del otro lado
                # TODO ver si conviene mejor hacer una ponderacion porcentual
                if -rec.payment_difference > 2:
                    rec.to_pay_amount -= rec.payment_difference
                elif -rec.payment_difference > 0:
                    rec.to_pay_amount += 0.01
                elif rec.to_pay_amount > rec.amount:
                    # este caso es por ej. si el cliente ya habia pre-completado con un to_pay_amount mayor al amount
                    # del pago
                    rec.to_pay_amount = 0.0
                else:
                    raise UserError(
                        "Hubo un error al querer computar el importe a pagar. Llegamos a estos valores:\n"
                        "* to_pay_amount: %s\n"
                        "* payment_difference: %s\n"
                        "* amount: %s" % (rec.to_pay_amount, rec.payment_difference, rec.amount)
                    )
            rec.with_context(skip_account_move_synchronization=False)._synchronize_to_moves(
                {"l10n_ar_withholding_line_ids"}
            )

    def _get_bundle_payment_total(self, payment_bundle):
        """Total to display in the bundled receipt 'Total Paid' footer.
        Sums payment_total across all payments in the bundle.
        Override in modules where the first payment already aggregates the rest (e.g. l10n_ar_payment_bundle).
        """
        return sum(payment_bundle.mapped("payment_total"))

    def _get_bundle_imputed_total(self, payment_bundle):
        """Total to display in the bundled receipt 'Total Imputed' footer."""
        return sum(payment_bundle.mapped("matched_amount")) + sum(payment_bundle.mapped("unmatched_amount"))

    def _get_name_receipt_report(self, report_xml_id):
        """Method similar to the '_get_name_invoice_report' of l10n_latam_invoice_document
        Basically it allows different localizations to define it's own report
        This method should actually go in a sale_ux module that later can be extended by different localizations
        Another option would be to use report_substitute module and setup a subsitution with a domain
        """
        self.ensure_one()
        if self.company_id.country_id.code == "AR" and not self.is_internal_transfer:
            return "l10n_ar_tax.report_payment_receipt_document"
        return super()._get_name_receipt_report(report_xml_id)

    def _get_payment_bundle_key(self):
        if self.company_id.country_id.code == "AR" and self.env.context.get("print_in_bundles"):
            return f"{self.company_id.id}-{self.partner_id.id}-{self.payment_type}-{self.currency_id.id if self.currency_id != self.company_currency_id else self.counterpart_currency_id.id}"
        return super()._get_payment_bundle_key()

    def _compute_to_pay_move_lines(self):
        # When creating payments from the bulk payment wizard, we explicitly set
        # to_pay_move_line_ids to the selected lines only, so we skip auto-computation
        # to avoid _add_all() adding unrelated lines of different currencies.
        if self.env.context.get("skip_to_pay_compute"):
            return
        return super()._compute_to_pay_move_lines()
