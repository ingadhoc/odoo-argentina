.. |company| replace:: ADHOC SA

.. |company_logo| image:: https://raw.githubusercontent.com/ingadhoc/maintainer-tools/master/resources/adhoc-logo.png
   :alt: ADHOC SA
   :target: https://www.adhoc.com.ar

.. |icon| image:: https://raw.githubusercontent.com/ingadhoc/maintainer-tools/master/resources/adhoc-icon.png

.. image:: https://img.shields.io/badge/license-AGPL--3-blue.png
   :target: https://www.gnu.org/licenses/agpl
   :alt: License: AGPL-3

===========================
Withholdings Python Formula
===========================

Allow to use Python Formula in Argentinian Fiscal Positions

Adds the "Python Formula" option to the web service of a withholding line in a
fiscal position. The formula picks the aliquot of the withholding for each
partner (for example, SUSS: 1% for an employer and 6% for a cleaning employer).

Configuration
=============

#. Go to the fiscal position, "Perceptions and Withholdings" section, and add
   a withholding line with web service "Python Formula".
#. Use the button on the line to edit the formula.
#. The formula can use ``partner`` (the commercial partner), ``payment``,
   ``from_date``, ``to_date`` (the month of the date) and ``default_tax``, and
   must set ``aliquot`` (``0.01`` means 1%). If it does not set it, or sets
   it to 0, the partner is not withheld.

A formula can only be used on withholding lines, not on perceptions.

Usage
=====

When a payment computes its withholdings, the formula runs for the partner and
the withholding tax with that aliquot is used (and created if it does not
exist). If the partner already has a withholding of that tax group loaded for
the date, that one is used and the formula does not run.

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
