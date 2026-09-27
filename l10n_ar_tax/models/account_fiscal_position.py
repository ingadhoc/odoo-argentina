from odoo import _, api, fields, models
from odoo.exceptions import RedirectWarning, ValidationError


class AccountFiscalPosition(models.Model):
    _inherit = "account.fiscal.position"

    l10n_ar_tax_ids = fields.One2many("account.fiscal.position.l10n_ar_tax", "fiscal_position_id")

    def _l10n_ar_add_taxes(self, partner, company, date, tax_type, payment=None, exclude_jurisdictions=()):
        """'exclude_jurisdictions': códigos de jurisdicción (ej. '901') de los impuestos que no se buscan."""
        # TODO deberiamos unificar mucho de este codigo con _get_tax_domain, _compute_withholdings y _check_tax_group_overlap
        self.ensure_one()
        taxes = self.env["account.tax"]
        # garantizamos de siempre evaluar segun commercial partner que es donde se guardan y ven los impuestos
        partner = partner.commercial_partner_id
        for fp_tax in self.l10n_ar_tax_ids.filtered(lambda x: x.tax_type == tax_type):
            if fp_tax.default_tax_id.l10n_ar_state_id.jurisdiction_code in exclude_jurisdictions:
                continue
            taxes |= self._l10n_ar_get_fp_tax_taxes(fp_tax, partner, company, date, tax_type, payment=payment)
        return taxes

    def _l10n_ar_check_perceptions(self, partner, date):
        """Hook para revisar las percepciones de un documento de venta (factura, pedido) antes de validarlo. La
        dirección de entrega viene en el contexto (``l10n_ar_delivery_partner_id``).

        Para frenar, levantar una excepción. Para pedir confirmación, devolver los mensajes: al validar desde el botón
        se muestra el asistente "Confirmar igual". No hace nada acá: lo extienden otros módulos (ej. l10n_ar_sircip).

        :return: lista de mensajes a confirmar
        """
        return []

    def _l10n_ar_perception_tax_groups(self, exclude_jurisdictions=()):
        """Grupos de impuestos de percepción que se recalculan al cambiar fecha, partner o entrega. Por defecto los de
        las líneas de percepción, menos los de las jurisdicciones excluidas; otros módulos agregan los que calculan
        por su cuenta (ej. l10n_ar_sircip)."""
        return self.l10n_ar_tax_ids.filtered(
            lambda x: x.tax_type == "perception"
            and x.default_tax_id.l10n_ar_state_id.jurisdiction_code not in exclude_jurisdictions
        ).mapped("default_tax_id.tax_group_id")

    def _l10n_ar_get_fp_tax_taxes(self, fp_tax, partner, company, date, tax_type, payment=None):
        """Impuestos que aporta una línea de percepción/retención de la posición fiscal para el partner y la fecha.
        Método aparte para que otros módulos (ej. l10n_ar_sircip) puedan calcular una línea a su manera."""
        domain = self.env["l10n_ar.partner.tax"]._check_company_domain(company)
        domain += [("tax_id.tax_group_id", "=", fp_tax.default_tax_id.tax_group_id.id)]
        if tax_type == "withholding":
            # TODO esto lo deberiamos borrar al ir a odoo 19 y solo usar los tax groups
            # por ahora, para no renegar con scripts de migra que requieran crear tax groups para cada jurisdiccion y
            # ademas luego tener que ajustar a lo que hagamos en 19, usamos la jursdiccion como elemento de agrupacion
            # solo para retenciones
            domain += [("tax_id.l10n_ar_state_id", "=", fp_tax.default_tax_id.l10n_ar_state_id.id)]
        domain += [
            "|",
            ("from_date", "<=", date),
            ("from_date", "=", False),
            "|",
            ("to_date", ">=", date),
            ("to_date", "=", False),
        ]
        if tax_type == "perception":
            partner_tax = partner.l10n_ar_partner_perception_ids.filtered_domain(domain).mapped("tax_id")
        elif tax_type == "withholding":
            partner_tax = partner.l10n_ar_partner_tax_ids.filtered_domain(domain).mapped("tax_id")
        # agregamos taxes para grupos de impuestos que no estaban seteados en el partner
        if not partner_tax:
            partner_tax = fp_tax._get_missing_taxes(partner, date, payment)
        if len(partner_tax) > 1:
            raise RedirectWarning(
                message=_(
                    "El contacto '%(name)s' (id: %(id)s) tiene múltiples impuestos vigentes para el grupo "
                    "de impuestos '%(tax_group)s' en la fecha '%(date)s' y compañía '%(company)s'. Ver "
                    "solapa 'Contabilidad' de la vista formulario del contacto.",
                    name=partner.name,
                    id=partner.id,
                    tax_group=fp_tax.default_tax_id.tax_group_id.name,
                    date=date,
                    company=company.name,
                ),
                action=partner.get_formview_action(),
                button_text=_("Editar contacto"),
            )
        if partner_tax and partner_tax.l10n_ar_tax_type != "earnings_scale" and partner_tax.amount == 0:
            # se eliminan todos los impuestos cuyo monto sea 0, excepto los de tipo "earnings_scale"
            return self.env["account.tax"]
        return partner_tax

    @api.constrains("l10n_ar_tax_ids")
    def _check_tax_type(self):
        """Aquellas retenciones/percepciones en la posición fiscal que tengan un impuesto por defecto de retención
        entonces deberán tener tipo 'retención' y si son de percepción entonces deberán tener tipo 'percepcion'."""
        if wrong_tax_type_records := self.l10n_ar_tax_ids.filtered(
            lambda x: x.tax_type == "withholding"
            and x.default_tax_id.type_tax_use != "none"
            or x.tax_type == "perception"
            and x.default_tax_id.type_tax_use == "none"
        ):
            raise ValidationError(
                self.env._(
                    "Perceptions/Withholdings with wrong document type %s."
                    % ", ".join(wrong_tax_type_records.default_tax_id.mapped("name"))
                )
            )

    def _get_fpos_ranking_functions(self, partner):
        """
        Overrides the `_get_fpos_ranking_functions` method to include a custom ranking
        function for fiscal positions based on Argentine withholding taxes.
        If the context does not include 'l10n_ar_withholding' or the company's country
        is not Argentina (country code "AR"), the method falls back to the parent class
        implementation.
        When the context includes 'l10n_ar_withholding' and the company's country is
        Argentina, the method adds a ranking function that prioritizes fiscal positions
        containing taxes of type 'withholding' (`l10n_ar_tax_ids`).
        For normal fiscal positions in Argentina (not in withholding context), it excludes
        fiscal positions that are only for withholdings (no tax_ids, no account_ids, have
        withholding taxes but no perception taxes).
        Args:
            partner (res.partner): The partner for whom the fiscal position ranking
                functions are being determined.
        """
        if self._context.get("l10n_ar_withholding") and self.env.company.country_id.code == "AR":
            return [
                ("l10n_ar_tax_ids", lambda fpos: (any(tax.tax_type == "withholding" for tax in fpos.l10n_ar_tax_ids)))
            ] + super()._get_fpos_ranking_functions(partner)
        elif not self._context.get("l10n_ar_withholding") and self.env.company.country_id.code == "AR":

            def exclude_withholding_only_fpos(fpos):
                has_withholding = any(tax.tax_type == "withholding" for tax in fpos.l10n_ar_tax_ids)
                has_perception = any(tax.tax_type == "perception" for tax in fpos.l10n_ar_tax_ids)
                is_only_withholding = (
                    not fpos.tax_ids and not fpos.account_ids and has_withholding and not has_perception
                )
                return 0 if is_only_withholding else 1

            return [("exclude_withholding_only", exclude_withholding_only_fpos)] + super()._get_fpos_ranking_functions(
                partner
            )
        else:
            return super()._get_fpos_ranking_functions(partner)
