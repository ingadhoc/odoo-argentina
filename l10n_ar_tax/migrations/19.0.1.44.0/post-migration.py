import logging

from odoo import SUPERUSER_ID, api
from odoo.tools import parse_version

_logger = logging.getLogger(__name__)

OLD_WTH_GROUP = "tax_group_retencion_iva"
WTH_GROUP = "tax_group_withholding_iva"
CLOSING_ACCOUNTS = ("ri_iva_saldo_libre_disponibilidad", "ri_saldo_2do_parrafo_iva")
ACCOUNT_FIELDS = ("tax_payable_account_id", "tax_receivable_account_id")


def _get_closing_account(chart, company):
    for xmlid in CLOSING_ACCOUNTS:
        if (account := chart.ref(xmlid, raise_if_not_found=False)) and account.active:
            return account
    xmlid = CLOSING_ACCOUNTS[0]
    if chart.ref(xmlid, raise_if_not_found=False):
        # An entry with an archived account can't be posted: leave it empty so the closing asks for one
        _logger.info("%s: VAT closing account not set, the default one is archived", company.name)
        return chart.env["account.account"]
    values = chart._get_chart_template_model_data("ar_ri", "account.account")[xmlid]
    # Reuse the account when it exists without its xmlid; the code alone may belong to another account
    names = {values["name"], values["name@es"]}
    for account in chart.env["account.account"].search(
        [("code", "=like", f"{values['code']}%"), ("company_ids", "in", company.ids)]
    ):
        if names & set(account._fields["name"]._get_stored_translations(account).values()):
            chart.env["ir.model.data"]._update_xmlids(
                [{"xml_id": chart.company_xmlid(xmlid), "record": account, "noupdate": True}]
            )
            return account
    values["code"] = chart.env["account.account"]._search_new_account_code(values["code"], cache=set())
    data = {"account.account": {xmlid: values}}
    chart._load_data(data)
    chart._load_translations(companies=company, template_data=data)
    _logger.info("%s: account %s created for the VAT closing entry", company.name, values["code"])
    return chart.ref(xmlid)


def migrate(cr, version):
    # Databases coming from a previous major version are fixed by the upgrade process
    if parse_version(version) < parse_version("19.0"):
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    companies = (
        env["res.company"]
        .with_context(active_test=False)
        .search([("chart_template", "in", ("ar_base", "ar_ri", "ar_ex")), ("parent_id", "=", False)])
    )
    for company in companies:
        chart = env["account.chart.template"].with_company(company)
        old_group = chart.ref(OLD_WTH_GROUP, raise_if_not_found=False)
        new_group = chart.ref(WTH_GROUP, raise_if_not_found=False) or env["account.tax.group"]
        if old_group:
            old_group.l10n_ar_tribute_afip_code = "06"
            for fname in ACCOUNT_FIELDS:
                if not old_group[fname] and new_group[fname].active:
                    old_group[fname] = new_group[fname]
            domain = [("tax_group_id", "in", new_group.ids)]
            if not (
                env["account.tax"].with_context(active_test=False).search_count(domain, limit=1)
                or env["account.move.line"].search_count(domain, limit=1)
            ):
                new_group.unlink()
                new_group = new_group.browse()
                env["ir.model.data"].search(
                    [("module", "=", "account"), ("name", "=", f"{company.id}_{OLD_WTH_GROUP}")]
                ).name = f"{company.id}_{WTH_GROUP}"
        if company.chart_template != "ar_ri":
            continue
        perception_group = chart.ref("tax_group_percepcion_iva", raise_if_not_found=False)
        for group in filter(None, (old_group, new_group, perception_group)):
            for fname in ACCOUNT_FIELDS:
                if not group[fname]:
                    group[fname] = _get_closing_account(chart, company)
