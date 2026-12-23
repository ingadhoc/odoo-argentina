import json
import logging
import re

import requests
from dateutil.relativedelta import relativedelta
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .res_company_jurisdiction_padron import PARP_CONTRIBUTOR_MULTILATERAL

_logger = logging.getLogger(__name__)

# Sufijo para distinguir en la UI el impuesto que retiene sobre el total (Convenio
# Multilateral) del que retiene sobre la base neta, cuando ambos comparten alícuota.
IIBB_TOTAL_TAX_NAME_SUFFIX = "CM"

# Jurisdicciones cuyo padrón informa el régimen del contribuyente y por lo tanto la base de
# la retención: hoy sólo Santa Fe (PARP, ver _get_parp_tax_type). Vive acá y no en
# _get_padron_configs porque es un dato estático: preguntarlo no tiene por qué armar el
# dict de configs con sus llamadas a _() para después descartarlas.
BASE_DEFINING_JURISDICTION_CODES = ("921",)

# Parte de la base sobre la que se percibe a un contribuyente de Convenio Multilateral en
# Santa Fe (art. 387, RG 36/2026). Se guarda en el ratio del impuesto.
PARP_MULTILATERAL_PERCEPTION_RATIO = 50.0


class AccountFiscalPositionL10nArTax(models.Model):
    _name = "account.fiscal.position.l10n_ar_tax"
    _description = "account.fiscal.position.l10n_ar_tax"

    fiscal_position_id = fields.Many2one("account.fiscal.position", required=True, ondelete="cascade")
    company_id = fields.Many2one("res.company", related="fiscal_position_id.company_id", store=True)
    # ponemos default a los selection porque al ser requeridos si no se comporta raro y parece que elige uno por defecto
    # pero que no esta seleccionado
    webservice = fields.Selection(
        [
            ("agip", "AGIP (Regimen General)"),
            ("arba", "ARBA"),
            ("rentas_cordoba", "Rentas Cordoba"),
            ("padron", "Archivo de padrón"),
        ],
    )
    tax_template_domain = fields.Char(compute="_compute_tax_template_domain")
    default_tax_id = fields.Many2one("account.tax", required=True)
    tax_type = fields.Selection(
        [("withholding", "Withholding"), ("perception", "Perception")],
        required=True,
        default=lambda self: self.env.context.get("default_tax_type", "withholding"),
    )
    tax_group_id = fields.Many2one(
        "account.tax.group",
        string="Tax Group",
        compute="_compute_tax_group_id",
        inverse="_inverse_tax_group_aliquot",
        check_company=True,
    )
    aliquot = fields.Float(
        string="Aliquot (%)",
        digits=(5, 2),
        compute="_compute_aliquot",
        inverse="_inverse_tax_group_aliquot",
    )
    tax_group_id_domain = fields.Char(compute="_compute_tax_group_id_domain")
    l10n_ar_is_iibb = fields.Boolean(compute="_compute_l10n_ar_is_iibb")

    @api.depends("tax_group_id")
    def _compute_l10n_ar_is_iibb(self):
        for rec in self:
            rec.l10n_ar_is_iibb = bool(rec.tax_group_id.tax_ids.filtered(lambda t: t.l10n_ar_state_id))

    @api.constrains("fiscal_position_id", "default_tax_id")
    def _check_tax_group_overlap(self):
        for record in self:
            domain = [
                ("id", "!=", record.id),
                ("fiscal_position_id", "=", record.fiscal_position_id.id),
                ("default_tax_id.tax_group_id", "=", record.default_tax_id.tax_group_id.id),
            ]
            if record.tax_type == "withholding":
                # TODO esto lo deberiamos borrar al ir a odoo 19 y solo usar los tax groups
                # por ahora, para no renegar con scripts de migra que requieran crear tax groups para cada jurisdiccion y
                # ademas luego tener que ajustar a lo que hagamos en 19, usamos la jursdiccion como elemento de agrupacion
                # solo para retenciones
                domain += [("default_tax_id.l10n_ar_state_id", "=", record.default_tax_id.l10n_ar_state_id.id)]
            conflicting_records = self.search(domain)
            if conflicting_records:
                raise ValidationError("No puede haber dos impuestos del mismo grupo para la misma posicion fiscal.")

    @api.constrains("webservice", "default_tax_id")
    def _check_webservice_available(self):
        for record in self:
            if record.webservice == "padron":
                if not record.default_tax_id.l10n_ar_state_id:
                    raise ValidationError(
                        "Impuesto %s sin provincia establecida, no puede consultar padrón" % record.default_tax_id.name
                    )
                if not record._get_padron_config(record.default_tax_id.l10n_ar_state_id):
                    raise ValidationError(
                        "Padrón no implementado para la provincia de %s." % record.default_tax_id.l10n_ar_state_id.name
                    )

    def _get_missing_taxes(self, partner, date, payment=None):
        taxes = self.env["account.tax"]
        for rec in self:
            if rec.webservice:
                taxes += rec.sudo()._get_tax_from_ws(partner, date)
            else:
                taxes += rec.default_tax_id
        return taxes

    @api.depends("fiscal_position_id", "tax_type", "l10n_ar_is_iibb")
    def _compute_tax_template_domain(self):
        for rec in self:
            domain = rec._get_tax_domain(filter_tax_group=False)
            if rec.l10n_ar_is_iibb:
                # La variante de Convenio Multilateral la crea el padrón (ver _ensure_tax):
                # elegirla a mano como impuesto por defecto haría que el flujo del padrón
                # heredara esa base para cualquier contribuyente, incluido el local. La
                # reconocemos por el sufijo que le pone _ensure_tax sobre una base total, y
                # no por (jurisdicción, base): un impuesto sobre el total configurado a
                # propósito (IVA no discriminado) es legítimo en cualquier jurisdicción y se
                # sigue pudiendo elegir.
                domain += [
                    "!",
                    "&",
                    ("l10n_ar_withholding_tax_type", "=", "iibb_total"),
                    ("name", "=like", f"% {IIBB_TOTAL_TAX_NAME_SUFFIX}"),
                ]
            else:
                domain += [("l10n_ar_withholding_tax_type", "not in", ["iibb_untaxed", "iibb_total"])]
            rec.tax_template_domain = domain

    @api.model_create_multi
    def create(self, vals_list):
        """Try to resolve default_tax_id from tax_group_id + aliquot before INSERT
        (aliquot defaults to 0, i.e. the group's zero-aliquot tax) and derive webservice
        from it. If no matching tax can be resolved, default_tax_id stays unset and the
        required=True constraint raises as usual."""
        for vals in vals_list:
            if not vals.get("default_tax_id") and vals.get("tax_group_id"):
                stub = self.new(vals)
                stub._sync_default_tax_from_ux_fields()
                if stub.default_tax_id:
                    vals["default_tax_id"] = stub.default_tax_id.id
                    if stub.webservice and "webservice" not in vals:
                        vals["webservice"] = stub.webservice
            if vals.get("default_tax_id") and "webservice" not in vals:
                stub = self.new(vals)
                vals["webservice"] = stub._get_webservice_for_state(stub.default_tax_id.l10n_ar_state_id)
        return super().create(vals_list)

    @api.depends("default_tax_id")
    def _compute_tax_group_id(self):
        for rec in self:
            rec.tax_group_id = rec.default_tax_id.tax_group_id

    @api.depends("default_tax_id")
    def _compute_aliquot(self):
        for rec in self:
            # withholding taxes store a negative rate, the aliquot is shown as published
            rec.aliquot = abs(rec.default_tax_id.amount)

    def _inverse_tax_group_aliquot(self):
        self._sync_default_tax_from_ux_fields()

    @api.onchange("tax_group_id")
    def _onchange_tax_group_id(self):
        """Resolve default_tax_id from the group (and aliquot); selecting the group alone
        defaults to its zero-aliquot tax, so the line can be saved with just the group."""
        if self.tax_group_id:
            self._sync_default_tax_from_ux_fields()

    @api.onchange("aliquot")
    def _onchange_aliquot(self):
        """When aliquot changes (including to 0), sync if group is set."""
        if self.tax_group_id:
            self._sync_default_tax_from_ux_fields()

    def _get_webservice_for_state(self, state):
        """Returns the webservice selection value for a given state (res.country.state).
        Override in downstream modules to add support for additional jurisdictions."""
        mapping = {
            "901": "agip",  # CABA
            "902": "arba",  # Buenos Aires provincia
            "904": "rentas_cordoba",  # Córdoba
            "921": "padron",  # Santa Fe
        }
        return mapping.get(state.jurisdiction_code if state else "", False)

    def _sync_default_tax_from_ux_fields(self):
        """Derives default_tax_id (and webservice) from tax_group_id + aliquot.
        Only runs for IIBB groups; non-IIBB taxes (Ganancias, IVA, etc.) are
        selected directly by the user via default_tax_id."""
        for rec in self:
            if not rec.tax_group_id:
                continue
            if not rec.tax_group_id.tax_ids.filtered(lambda t: t.l10n_ar_state_id):
                continue
            new_tax = rec._ensure_tax(rec.aliquot)
            if new_tax and new_tax != rec.default_tax_id:
                rec.default_tax_id = new_tax
            if new_tax:
                rec.webservice = rec._get_webservice_for_state(new_tax.l10n_ar_state_id)

    @api.depends("fiscal_position_id.company_id", "tax_type")
    def _compute_tax_group_id_domain(self):
        for rec in self:
            company = rec.fiscal_position_id.company_id or rec.env.company
            # con _check_company_domain (parent_of) una sucursal puede elegir los grupos de impuestos
            # de la compañía padre, igual que el dominio de default_tax_id (_get_tax_domain)
            domain = self.env["account.tax.group"]._check_company_domain(company)
            domain += [("l10n_ar_vat_afip_code", "=", False)]
            if rec.tax_type == "perception":
                domain += [("tax_ids", "any", [("type_tax_use", "=", "sale"), ("is_withholding_tax", "=", False)])]
            elif rec.tax_type == "withholding":
                domain += [("tax_ids", "any", [("type_tax_use", "=", "purchase"), ("is_withholding_tax", "=", True)])]
            rec.tax_group_id_domain = json.dumps(domain)

    def _get_jurisdiction_state(self):
        """Jurisdicción sobre la que opera la línea.

        El grupo manda sobre default_tax_id: cuando el usuario cambia el grupo desde la UX
        (_onchange_tax_group_id) default_tax_id es todavía el del grupo anterior, y derivar
        de él resolvería la jurisdicción vieja.
        """
        self.ensure_one()
        if self.tax_group_id:
            domain = [("tax_group_id", "=", self.tax_group_id.id), ("l10n_ar_state_id", "!=", False)]
            if self.tax_type == "withholding":
                domain += [("type_tax_use", "=", "purchase"), ("is_withholding_tax", "=", True)]
            ref_tax = self.env["account.tax"].with_context(active_test=False).search(domain, limit=1)
            if ref_tax:
                return ref_tax.l10n_ar_state_id
        return self.default_tax_id.l10n_ar_state_id

    def _get_tax_domain(self, filter_tax_group=True, tax_type_domain=None, ratio=None):
        self.ensure_one()
        domain = self.env["account.tax"]._check_company_domain(self.fiscal_position_id.company_id)
        domain += [("amount_type", "=", "percent")]
        if filter_tax_group:
            tax_group = self.tax_group_id or self.default_tax_id.tax_group_id
            if tax_group:
                domain += [("tax_group_id", "=", tax_group.id)]
            if self.tax_type == "withholding":
                # TODO esto lo deberiamos borrar al ir a odoo 19 y solo usar los tax groups
                # por ahora, para no renegar con scripts de migra que requieran crear tax groups para cada jurisdiccion y
                # ademas luego tener que ajustar a lo que hagamos en 19, usamos la jursdiccion como elemento de agrupacion
                # solo para retenciones.
                state = self._get_jurisdiction_state()
                if state:
                    domain += [("l10n_ar_state_id", "=", state.id)]
        if self.tax_type == "perception":
            # En Santa Fe, sin ratio pedido por el padrón se busca el 100%, y así queda afuera
            # la variante CM. En el resto de las jurisdicciones el ratio no se mira.
            domain += [
                ("type_tax_use", "=", "sale"),
                ("is_withholding_tax", "=", False),
                "|",
                ("l10n_ar_state_id", "!=", self.env.ref("base.state_ar_s").id),
                ("ratio", "=", ratio or 100.0),
            ]
        elif self.tax_type == "withholding":
            domain += [("type_tax_use", "=", "purchase"), ("is_withholding_tax", "=", True)]
        if tax_type_domain:
            # La base es una dimensión más de búsqueda: un 0,6% iibb_untaxed y un 0,6%
            # iibb_total son impuestos distintos y sin esto caen sobre el mismo account.tax.
            # Recibe un dominio ya armado y no un valor porque no siempre se busca por
            # igualdad: ver _get_tax_type_lookup.
            domain += tax_type_domain
        return domain

    def _get_tax_type_lookup(self, l10n_ar_tax_type=None, padron_defines_base=None):
        """Resuelve la base del impuesto para un lookup de _ensure_tax.

        Separa dos cosas que no son la misma: con qué se *busca* (un dominio, porque no
        siempre se busca por igualdad) y qué base se *escribe* en el impuesto que se crea
        cuando no existe. Si el impuesto creado no matcheara la búsqueda que lo creó, cada
        llamada crearía uno nuevo.

        La base vacía cuenta como base neta: el campo no es required ni tiene default, en
        las bases instaladas suele estar vacío, y así lo resuelve el cálculo de la retención
        (sólo 'iibb_total' retiene sobre el total, ver account.payment.withholding.line).

        :param l10n_ar_tax_type: base pedida por el padrón ('iibb_total' es la única que
            hoy se pide, ver _get_parp_tax_type). Sin pedido vale la del impuesto
            configurado en la línea.
        :param padron_defines_base: resultado de _padron_defines_base, para que _ensure_tax
            lo calcule una sola vez. Sin él se resuelve acá.
        :return: (domain de la base, base a escribir en el impuesto nuevo)
        """
        self.ensure_one()
        if padron_defines_base is None:
            padron_defines_base = self._padron_defines_base()
        base = l10n_ar_tax_type
        if not base:
            if not padron_defines_base:
                # Donde el padrón no define la base, filtrar por ella deja de encontrar los
                # impuestos de base vacía que hoy se reusan y crea un duplicado.
                return None, False
            # No heredamos si el usuario acaba de cambiar el grupo desde la UX
            # (default_tax_id es todavía el del grupo anterior).
            inherited = (
                self.default_tax_id.l10n_ar_withholding_tax_type
                if self.tax_group_id == self.default_tax_id.tax_group_id
                else False
            )
            if inherited in ("iibb_untaxed", "iibb_total"):
                base = inherited
            else:
                # Pedir la base neta es lo que deja afuera a la variante CM.
                base = "iibb_untaxed"
        if base == "iibb_untaxed":
            # Los impuestos con la base vacía son de base neta: dejarlos afuera haría que se
            # cree un duplicado con el mismo nombre en vez de reusarlos.
            return [("l10n_ar_withholding_tax_type", "in", ["iibb_untaxed", False])], "iibb_untaxed"
        return [("l10n_ar_withholding_tax_type", "=", base)], base

    def _ensure_tax(self, rate, l10n_ar_tax_type=None, ratio=None):
        """Devuelve (creando si no existe) el impuesto para la alícuota dada.

        :param l10n_ar_tax_type: base del impuesto ('iibb_untaxed' / 'iibb_total'), porque
            la misma alícuota puede aplicarse sobre base neta o sobre el total. Si no
            viene, la resuelve _get_tax_type_lookup.
        :param ratio: en percepciones, parte de la base a percibir pedida por el padrón.
        """
        self.ensure_one()
        padron_defines_base = self._padron_defines_base()
        tax_type_domain, tax_type_to_set = self._get_tax_type_lookup(
            l10n_ar_tax_type, padron_defines_base=padron_defines_base
        )
        domain = self._get_tax_domain(tax_type_domain=tax_type_domain, ratio=ratio)
        tax_amount = -abs(rate) if self.tax_type == "withholding" else rate
        tax = (
            self.env["account.tax"]
            .with_context(active_test=False)
            .search(domain + [("amount", "=", tax_amount)], limit=1)
        )
        if tax and not tax.active:
            tax.active = True
        if not tax:
            # Buscar template desde el tax_group actual (puede ser un grupo nuevo/diferente).
            # Esto garantiza que el impuesto copiado tenga el estado/jurisdicción correcta.
            # Si nos piden un iibb_total y sólo existe el iibb_untaxed, ese es el que queremos
            # copiar cambiándole la base, así que no filtramos. Al revés no: la variante CM no
            # puede ser template de un impuesto que retiene sobre la base neta, saldría con la
            # base equivocada y con el sufijo CM en el nombre.
            excludes_cm = tax_type_to_set != "iibb_total" and padron_defines_base
            template_domain = self._get_tax_domain(
                filter_tax_group=True,
                tax_type_domain=[("l10n_ar_withholding_tax_type", "!=", "iibb_total")] if excludes_cm else None,
            )
            template_tax = self.env["account.tax"].with_context(active_test=False).search(template_domain, limit=1)
            if not template_tax:
                template_tax = self.default_tax_id
            if not template_tax:
                return self.env["account.tax"]
            # La base la manda el lookup, no el template: el template puede ser el
            # default_tax_id de fallback, que no pasó por el dominio y puede ser la variante
            # CM. Sólo se hereda la del template donde el lookup no resolvió ninguna, que es
            # donde una base total es una decisión del usuario y no del régimen.
            new_tax_type = tax_type_to_set or template_tax.l10n_ar_withholding_tax_type
            if "%" not in template_tax.name:
                name = f"{template_tax.name} {rate}%"
            else:
                name = re.sub(r"\b\d+(\.\d+)?\s*%", f"{rate}%", template_tax.name)

            # La variante que el padrón crea para el Convenio Multilateral: una base total
            # que sale de un impuesto de base neta. Cuelga de la base que se escribe y no de
            # la pedida, porque heredada o pedida el impuesto es el mismo. El sufijo no es
            # sólo cosmético: sin él quedaría con el mismo nombre que la de base neta (y
            # _constrains_name lo rechaza, las retenciones son de compra), y es lo que la
            # distingue de una base total configurada a propósito en el picker (ver
            # _compute_tax_template_domain).
            if (new_tax_type == "iibb_total" and template_tax.l10n_ar_withholding_tax_type != "iibb_total") or ratio:
                name = f"{name} {IIBB_TOTAL_TAX_NAME_SUFFIX}"
            tax = template_tax.copy(
                default={
                    # dejamos sequencia mas baja para que siempre el que se duplica sea el que esta arriba
                    "sequence": 10,
                    "amount": tax_amount,
                    "active": True,
                    "l10n_ar_withholding_tax_type": new_tax_type,
                    "name": name,
                    "ratio": ratio or template_tax.ratio,
                }
            )
        return tax

    def _get_tax_from_ws(self, partner, date):
        self.ensure_one()
        from_date = date + relativedelta(day=1)
        to_date = from_date + relativedelta(days=-1, months=+1)
        aliquot, ref, base = self._get_aliquot(partner, from_date, to_date)
        # devolvemos None si es no inscripto
        if aliquot is None:
            tax = self.default_tax_id
        elif self.tax_type == "perception":
            tax = self._ensure_tax(aliquot, ratio=base)
        else:
            tax = self._ensure_tax(aliquot, l10n_ar_tax_type=base)
        # por mas que sea no inscripto creamos partner aliquot porque si no en cada
        # nueva linea o cambio se conecta a ws
        # TODO revisar porque necesitamos esto
        if self.env.ref("base.user_demo", raise_if_not_found=False):
            # Fix para que al cargar data demo al instalar demo_base_minimal no se termine creando 2 veces
            # los mismos registros de 'l10n_ar.partner.tax'
            if self.env["l10n_ar.partner.tax"].search(
                [
                    ("partner_id", "=", partner.id),
                    ("tax_id", "=", tax.id),
                    ("from_date", "=", from_date),
                    ("to_date", "=", to_date),
                    ("ref", "=", ref),
                ]
            ):
                return self.env["account.tax"]
            # Fix para que el impuesto de demo 'P. IIBB CABA 3.0%' tenga jurisdicción: la toma de su grupo
            if (
                tax.tax_group_id
                == self.env.ref("account.%s_ri_tax_percepcion_iibb_caba_aplicada" % tax.company_id.id).tax_group_id
                and not tax.tax_group_id.l10n_ar_state_id
            ):
                tax.tax_group_id.l10n_ar_state_id = self.env.ref("base.state_ar_c")
        self.env["l10n_ar.partner.tax"].create(
            {
                "partner_id": partner.id,
                "tax_id": tax.id,
                "from_date": from_date,
                "to_date": to_date,
                "ref": ref,
            }
        )
        return tax

    def _search_padron_file(self, state_id, date):
        """Busca un archivo de padrón para una jurisdicción y fecha dadas
        :param state_id: ID del estado/jurisdicción
        :param date: Fecha para validar vigencia del padrón
        :return: Registro de res.company.jurisdiction.padron o recordset vacío

        El padrón es el mismo para todos los contribuyentes: se carga una sola vez por
        jurisdicción y período y lo usan todas las compañías, sea cual sea su CUIT.
        """
        self.ensure_one()
        return self.env["res.company.jurisdiction.padron"].search(
            [
                ("state_id", "in", state_id.ids),
                "|",
                ("l10n_ar_padron_from_date", "=", False),
                ("l10n_ar_padron_from_date", "<=", date),
                "|",
                ("l10n_ar_padron_to_date", "=", False),
                ("l10n_ar_padron_to_date", ">=", date),
            ],
            order="l10n_ar_padron_from_date desc, id desc",
            limit=1,
        )

    def _get_padron_configs(self):
        """Jurisdicciones que publican padrón de alícuotas en archivo, y cómo se lee ese
        archivo: con qué referencia se registra la alícuota encontrada, con cuál la del
        contribuyente ausente, y cómo se parsea el valor cuando no viene como float.

        Sumar una jurisdicción es sumar una entrada acá, no un if en la lógica de
        resolución. Indexado por jurisdiction_code.
        """
        return {
            "901": {  # CABA (AGIP, Regímenes Generales)
                "found_ref": _("AGIP padron aliquot (imported file)"),
                "missing_ref": _("Default aliquot. Not found in AGIP padron"),
            },
            "902": {  # Buenos Aires (ARBA)
                "found_ref": _("ARBA padron aliquot (imported file)"),
                "missing_ref": _("ARBA unregistered aliquot (imported file)"),
                # ARBA publica las alícuotas como texto con coma decimal
                "parse": lambda value: float(value.replace(",", ".")),
            },
            "921": {  # Santa Fe (PARP)
                "found_ref": _("Santa Fe padron aliquot"),
                "missing_ref": _("Penalty aliquot. Not found in Santa Fe padron"),
            },
        }

    def _get_padron_config(self, state):
        """Config del padrón de una jurisdicción. False si no tiene padrón implementado."""
        return self._get_padron_configs().get(state.jurisdiction_code if state else "", False)

    def _padron_defines_base(self):
        """True si la línea opera sobre una jurisdicción cuyo padrón define la base.

        Sólo en retenciones, igual que _get_parp_tax_type: en percepciones la base no la
        define el régimen de convenio, y escribirla dejaría la base de una retención en un
        impuesto de venta.
        """
        self.ensure_one()
        if self.tax_type != "withholding":
            return False
        state = self._get_jurisdiction_state()
        return bool(state) and state.jurisdiction_code in BASE_DEFINING_JURISDICTION_CODES

    def _get_aliquot(self, partner, date, to_date):
        """Orden de resolución de la alícuota, único para todas las jurisdicciones:

        1) Padrón cargado en esta base y vigente para el período: manda siempre. Es la
           contingencia para cuando el web service de la jurisdicción falla, así que gana
           incluso si la línea está configurada para consultar web service.
        2) Sin padrón cargado: se consulta el web service de la jurisdicción, salvo que la
           línea esté configurada como "Archivo de padrón", que es la forma de decir "esta
           jurisdicción no consulta web service nunca" y entonces pedimos que lo carguen.

        La alícuota cargada en el contacto (l10n_ar.partner.tax) tiene prioridad sobre todo
        esto y se resuelve antes, en account.fiscal.position._get_taxes, sin llegar acá.

        :return: (float|None, string, string|float|False) alícuota, referencia y base a
            aplicar (en percepciones, el ratio).
            La base sólo la informa el padrón que trae el régimen del contribuyente (hoy
            sólo Santa Fe, ver _get_aliquot_from_padron); en el resto viene False y se usa
            la del impuesto configurado. None en la alícuota = no inscripto, se usa el
            impuesto por defecto de la línea.
        """
        self.ensure_one()
        padron_file = self._search_padron_file(self.default_tax_id.l10n_ar_state_id, date)
        if padron_file:
            return self._get_aliquot_from_padron(padron_file, partner)
        if self.webservice == "padron":
            # Mientras se carga data demo no hay archivo de padrón que subir: la demo de
            # l10n_ar_account_reports crea líneas de Santa Fe, que se derivan a "padron".
            if self.env.ref("base.user_demo", raise_if_not_found=False):
                return (2.5 if self.tax_type == "withholding" else 3.0, "VALOR DUMMY | dummy", False)
            raise self._no_padron_uploaded_error(date, to_date)
        # Los web services (y los overrides de otros módulos) devuelven (aliquot, ref): la
        # base la informa sólo el padrón. Se normaliza acá, en el único punto de dispatch,
        # para que el contrato de _get_aliquot sea siempre de tres elementos.
        aliquot, ref = getattr(self, "_get_%s_data" % self.webservice)(partner, date, to_date)[:2]
        return aliquot, ref, False

    def _get_aliquot_from_padron(self, padron_file, partner):
        """Lee la alícuota del archivo de padrón cargado en la base. Mismo tratamiento para
        todas las jurisdicciones: lo único propio de cada una está en _get_padron_config.

        :return: (float|None, string, string|float|False) alícuota, referencia y base a
            aplicar (en percepciones, el ratio).
            La base sólo la informa el padrón que trae el régimen del contribuyente (Santa
            Fe); en el resto viene False y se usa la del impuesto configurado.
        """
        self.ensure_one()
        # Sin CUIT no hay nada que buscar en el archivo: un vat vacío matchearía la línea de
        # cualquier otro contribuyente. Va acá y no en _get_aliquot para no cambiarles el
        # comportamiento a los web services, que resuelven el partner sin CUIT cada uno a su
        # manera (rentas_cordoba lo trata como no inscripto y aplica el impuesto por defecto).
        partner.ensure_vat()
        # sin dummy de demo: si el padrón está cargado se lee, también en bases demo (el dummy
        # de demo está donde no hay de dónde leer: el web service y el padrón sin archivo).
        state = self.default_tax_id.l10n_ar_state_id
        config = self._get_padron_config(state)
        is_in_padron, aliquot_ret, aliquot_per, contributor_type = padron_file._get_aliquot(partner)
        if not is_in_padron:
            # No figura en padrón: no sabemos su régimen, así que la alícuota de castigo (o
            # la por defecto) se aplica con la base del impuesto configurado.
            return None, config["missing_ref"], False
        aliquot = aliquot_ret if self.tax_type == "withholding" else aliquot_per
        if config.get("parse"):
            aliquot = config["parse"](aliquot)
        base = False
        if state.jurisdiction_code in BASE_DEFINING_JURISDICTION_CODES:
            if self.tax_type == "perception":
                # En percepciones el padrón no define la base sino el ratio (art. 387).
                if contributor_type == PARP_CONTRIBUTOR_MULTILATERAL:
                    base = PARP_MULTILATERAL_PERCEPTION_RATIO
            else:
                base = self._get_parp_tax_type(contributor_type)
        return aliquot, config["found_ref"], base

    def _get_agip_data(self, partner, date, to_date):
        """Metodo que obtiene la alicuota de AGIP (CABA) del padron que Adhoc baja y procesa
        en su propia base

        :return: (float, string) alícuota y referencia

        Se llama solo cuando el cliente no cargó el padron de AGIP en su base (ver
        _get_aliquot). En las bases SaaS de Adhoc, saas_client_l10n_ar extiende este método
        para consultar ese padron; sin esa integración no tenemos de dónde sacar la alícuota
        y pedimos que carguen el padron.
        """
        self.ensure_one()

        # si es base en data demo devolvemos una alicuota demo para que no falle la demo data
        if self.env.ref("base.user_demo", raise_if_not_found=False):
            return (2.5 if self.tax_type == "withholding" else 3.0, "VALOR DUMMY | dummy")

        raise self._no_padron_uploaded_error(date, to_date)

    def _no_padron_uploaded_error(self, date, to_date):
        return UserError(
            _(
                "No padron uploaded for the indicated date %s to %s. You must upload it in 'Accounting / Configuration / AFIP / Tax Rate Padron' or manually enter the tax rate on the contact for the current period."
            )
            % (date, to_date)
        )

    def _get_arba_data(self, partner, date, to_date):
        """Metodo que obtiene la alicuota de ARBA de un partner y fecha dado

        :return: (float, string) alícuota y referencia

        donde:
            float valor alicuota (retencion o percepcion depende del caso)
            string "numero comprobante codigohast GrupoRetencion/Percepcion"

        Solo consulta el webservice: si hay padrón cargado en la base no se llega hasta acá
        (ver _get_aliquot).
        """
        self.ensure_one()

        # si es una base demo devolvemos una alicuota dummy para que no falle la demo data
        if self.env.ref("base.user_demo", raise_if_not_found=False):
            return (2.5 if self.tax_type == "withholding" else 3.0, "VALOR DUMMY | dummy")

        cuit = partner.ensure_vat()
        _logger.info("Getting ARBA data for cuit %s from date %s to date %s" % (date, to_date, cuit))

        arba_cit = self.fiscal_position_id.company_id.arba_consultar_contribuyente(cuit, date, to_date)
        if arba_cit.get("NumeroComprobante"):
            tax_data = "%s | %s | %s" % (
                arba_cit.get("NumeroComprobante"),
                arba_cit.get("CodigoHash"),
                arba_cit.get("GrupoRetencion") if self.tax_type == "withholding" else arba_cit.get("GrupoPercepcion"),
            )
            if self.tax_type == "withholding":
                return (
                    float(arba_cit.get("AlicuotaRetencion").replace(",", "."))
                    if arba_cit.get("AlicuotaRetencion")
                    else None,
                    tax_data,
                )
            else:
                return (
                    float(arba_cit.get("AlicuotaPercepcion").replace(",", "."))
                    if arba_cit.get("AlicuotaPercepcion")
                    else None,
                    tax_data,
                )
        else:
            ref = (
                self.env._("%s | CUIT %s not present on padron ARBA") % (arba_cit.get("CodigoHash"), cuit)
                if arba_cit.get("CodigoError") == "11"
                else arba_cit.get("CodigoHash")
            )
            return None, ref

    def _get_rentas_cordoba_data(self, partner, date, to_date):
        """Obtener alícuotas desde app.rentascordoba.gob.ar
        :param partner: El partner sobre el cual trabajamos
        :param date: La fecha del comprobante
        :param from_date: Fecha de inicio de validez de alícuota por defecto
        :param to_date: Fecha de fin de validez de alícuota por defecto
        Devuelve diccionario de datos
        """
        # Datos de prueba para instancias demo
        if self.env.ref("base.user_demo", raise_if_not_found=False):
            return (2.5 if self.tax_type == "withholding" else 3.0, "VALOR DUMMY | dummy")

        _logger.info("Getting withholding data from rentascordoba.gob.ar")

        # Establecer parámetros de solicitud
        url = "https://app.rentascordoba.gob.ar/rentas/rest/svcGetAlicuotas"
        payload = {"body": partner.vat}
        headers = {"content-type": "application/json"}

        error_msg = _(
            "Could not get the tax rate from the rentascordoba webservice.\n\n"
            "To assign the Córdoba tax rate to a contact, follow these steps:\n"
            "1) Check the contact's tax rate at: https://www.rentascordoba.gob.ar/gestiones/consulta-alicuota\n"
            "2) Manually create the tax rate in the Contact form view (tab 'Accounting').\n\n"
            "If you have questions or the problem persists, please contact our Support team.\n"
            "Error detail:\n"
        )

        # Realizar solicitud
        try:
            r = requests.post(url, data=json.dumps(payload), headers=headers, timeout=10)
        except requests.exceptions.Timeout as e:
            _logger.warning("%s" % str(e))
            raise UserError(error_msg + self.env._("Timeout error when getting data.")) from e
        except requests.exceptions.RequestException as e:
            _logger.warning("%s" % str(e))
            raise UserError(error_msg) from e
        if not r.ok:
            _logger.warning("rentascordoba answered HTTP %s: %s", r.status_code, r.text[:500])
            raise UserError(error_msg + self.env._("HTTP %s error.") % r.status_code)
        # el webservice contesta HTML (pagina de error, mantenimiento) o un body vacio cuando esta
        # caido, y con un status que no siempre es de error: sin esta guarda el JSONDecodeError sale
        # crudo al usuario en vez del instructivo de arriba (tickets 108553, 122532, 126698)
        try:
            json_body = r.json()
        except requests.exceptions.JSONDecodeError as e:
            _logger.warning("rentascordoba answered a non-JSON body: %s", r.text[:500])
            raise UserError(error_msg + self.env._("The webservice answered a non-JSON response.")) from e
        code = json_body.get("errorCod")
        ref = json_body.get("message")

        # Capturar Códigos de Error.
        # 3 => No Inscripto, 2 => No pasible, 1 => CUIT incorrecta, 0 => OK
        # casos como adhoc devuelven 1, no encuentra el cuit.
        # lo consideramos igual que no inscripto (no queremos que de raise)
        # estamos guardando igual en el partner info del mensaje (ref)
        if code in [3, 1]:
            aliquot = None
        elif code == 2:
            aliquot = 0.0
        else:
            dict_alic = json_body.get("sdtConsultaAlicuotas")
            aliquot = (
                float(dict_alic.get("CRD_ALICUOTA_RET"))
                if self.tax_type == "withholding"
                else float(dict_alic.get("CRD_ALICUOTA_PER"))
            )
            # Verificamos si el par_cod no es para los recien inscriptos, que vienen con fecha "0000-00-00"
            if dict_alic.get("CRD_PAR_CODIGO") != "NUE_INS":
                # Verificar que el comprobante tenga fecha dentro de la vigencia
                from_date_date = fields.Date.from_string(dict_alic.get("CRD_FECHA_INICIO"))
                to_date_date = fields.Date.from_string(dict_alic.get("CRD_FECHA_FIN"))
                if not (from_date_date <= date <= to_date_date):
                    raise UserError(
                        _("Cannot automatically get the tax rate for date %s. Please enter it manually on the contact.")
                        % date
                    )

        return aliquot, ref

    def _get_padron_data(self, partner, date, to_date):
        """Alícuota de una línea configurada como "Archivo de padrón" (nunca consulta web
        service). Es el método que despacha `webservice = padron`; la resolución en sí es la
        misma para todas las jurisdicciones y vive en _get_aliquot.
        """
        return self._get_aliquot(partner, date, to_date)

    def _get_parp_tax_type(self, contributor_type):
        """Traduce el tipo de contribuyente del PARP de Santa Fe ('C'/'D') al
        l10n_ar_tax_type que define la base de la retención.

        Sólo aplica a retenciones: en percepciones la base no cambia por el régimen de
        convenio (lo que define si se detrae el IVA es la condición del adquirente
        frente al IVA, art. 385 inc. j) pto. 2), y el 50% del art. 387 se resuelve con el
        ratio del impuesto (ver _get_aliquot_from_padron).

        Sólo el Convenio Multilateral desvía la base. Al local le corresponde la base neta,
        pero no la pedimos: esa es ya la base de las retenciones de Santa Fe, y forzarla
        pisaría una base total configurada a propósito, que es una decisión sobre los
        comprobantes del proveedor (IVA no discriminado) y no sobre el régimen. Sin base
        pedida se resuelve la del impuesto configurado, y la variante CM queda excluida
        igual (ver _get_tax_type_lookup).
        """
        self.ensure_one()
        if self.tax_type != "withholding":
            return False
        return "iibb_total" if contributor_type == PARP_CONTRIBUTOR_MULTILATERAL else False
