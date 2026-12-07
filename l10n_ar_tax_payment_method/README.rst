.. |company| replace:: ADHOC SA

.. |company_logo| image:: https://raw.githubusercontent.com/ingadhoc/maintainer-tools/master/resources/adhoc-logo.png
   :alt: ADHOC SA
   :target: https://www.adhoc.com.ar

.. |icon| image:: https://raw.githubusercontent.com/ingadhoc/maintainer-tools/master/resources/adhoc-icon.png

.. image:: https://img.shields.io/badge/license-AGPL--3-blue.png
   :target: https://www.gnu.org/licenses/agpl
   :alt: License: AGPL-3

==============================
Withholdings by Payment Method
==============================

This module allows disabling the automatic withholdings computation of supplier payments at the outbound
payment method level (e.g. credit card or petty cash payments):

* Adds the **Apply Withholdings** field to the outbound payment methods of the journals. It is enabled by
  default, and the install enables it on every existing outbound payment method.

* When it is disabled, the withholding fiscal position of the draft payments that use that payment method is
  forced to empty, so no withholdings are computed. The same applies to the Register Payment wizard, also in
  manual fiscal position mode, and to the payments it creates.

* A fiscal position set by hand, on create or write, cannot skip the restriction of the payment method.

* Posted payments keep the fiscal position their withholdings were computed with.

Installation
============

To install this module, you need to:

#. Only need to install the module

Configuration
=============

To configure this module, you need to:

#. Go to the journal, *Outgoing Payments* tab.
#. Show the optional column **Apply Withholdings** and disable it on the payment methods that must not
   compute withholdings.

Usage
=====

.. image:: https://odoo-community.org/website/image/ir.attachment/5784_f2813bd/datas
   :alt: Try me on Runbot
   :target: http://runbot.adhoc.com.ar/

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
