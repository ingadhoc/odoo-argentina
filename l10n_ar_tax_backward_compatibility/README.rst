.. |company| replace:: ADHOC SA

.. |company_logo| image:: https://raw.githubusercontent.com/ingadhoc/maintainer-tools/master/resources/adhoc-logo.png
   :alt: ADHOC SA
   :target: https://www.adhoc.com.ar

.. |icon| image:: https://raw.githubusercontent.com/ingadhoc/maintainer-tools/master/resources/adhoc-icon.png

.. image:: https://img.shields.io/badge/license-AGPL--3-blue.png
   :target: https://www.gnu.org/licenses/agpl
   :alt: License: AGPL-3

===============================================
Argentinian Withholdings backward compatibility
===============================================
Technical module for installations that come from older versions. It does two things:

* **Tax totals of invoices with archived taxes.** When the taxes of several companies are unified, the tax lines of a posted invoice can stay on the archived tax while its invoice lines point to the active tax that replaced it. Odoo then shows tax totals that do not match the journal entry. For posted invoices, the amount of every tax group that has an archived tax is taken from all the tax lines of that group in the journal entry. Manual tax amounts (``tax_override_data``, from ``account_invoice_tax``) are kept.
* **Payments migrated from Odoo 16 or 17.** The ``is_backward_withholding_payment`` field of ``account.payment`` marks those payments. The CABA report of ``l10n_ar_account_reports`` uses it. The mark is removed when a new journal entry is generated for the payment; editing the lines of its current entry keeps it.

-------------------------------------

Módulo técnico para instalaciones que vienen de versiones anteriores. Hace dos cosas:

* **Total de impuestos de facturas con impuestos archivados.** Al unificar los impuestos de varias compañías, las líneas de impuesto de una factura publicada pueden quedar en el impuesto archivado mientras sus líneas de factura apuntan al impuesto vigente que lo reemplazó. Odoo muestra entonces un total de impuestos que no coincide con el asiento. En las facturas publicadas, el importe de cada grupo de impuestos que tiene un impuesto archivado se toma de todas las líneas de impuesto de ese grupo en el asiento. Se respetan los importes manuales (``tax_override_data``, de ``account_invoice_tax``).
* **Pagos migrados desde Odoo 16 o 17.** El campo ``is_backward_withholding_payment`` de ``account.payment`` marca esos pagos. Lo usa el reporte de CABA de ``l10n_ar_account_reports``. La marca se quita cuando se genera un asiento nuevo para el pago; si se editan las líneas del asiento que ya tiene, se mantiene.


.. image:: https://odoo-community.org/website/image/ir.attachment/5784_f2813bd/datas
   :alt: Try me on Runbot
   :target: http://runbot.adhoc.com.ar/

Bug Tracker
===========

Bugs are tracked on `GitHub Issues
<https://github.com/ingadhoc/odoo-argentina/issues>`_. In case of trouble, please
check there if your issue has already been reported. If you spotted it first,
help us smashing it by providing a detailed and welcomed feedback.

Credits
=======

Images
------

* |company| |icon|

Contributors
------------

Maintainer
----------

|company_logo|

This module is maintained by the |company|.

To contribute to this module, please visit https://www.adhoc.com.ar.
