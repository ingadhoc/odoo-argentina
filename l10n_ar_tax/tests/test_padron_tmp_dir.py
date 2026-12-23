import base64
import io
import os
import shutil
import tempfile
import zipfile
from unittest.mock import patch

from dateutil.relativedelta import relativedelta
from odoo.addons.l10n_ar_tax.models import res_company_jurisdiction_padron as padron_module
from odoo.exceptions import UserError
from odoo.tests import common


class TestPadronTmpDir(common.TransactionCase):
    """Padron ARBA extraido a un dir por periodo, no a /tmp compartido."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.padron_model = cls.env["res.company.jurisdiction.padron"]
        cls.state_arba = cls.env.ref("base.state_ar_b")
        cls.state_santa_fe = cls.env.ref("base.state_ar_s")
        cls.country_ar = cls.env.ref("base.ar")
        cls.today = cls.env["res.partner"].create({"name": "dummy"}).create_date.date()

    def _create_partner(self, vat):
        return self.env["res.partner"].create(
            {"name": "partner_%s" % vat, "country_id": self.country_ar.id, "vat": vat}
        )

    def _line(self, nro, cuit, aliq):
        return "f0;f1;f2;%s;%s;f5;f6;f7;%s" % (nro, cuit, aliq)

    def _parp_line(self, cuit, per, ret, contributor_type="D"):
        return "d0;d1;d2;%s;%s;d5;d6;%s;%s" % (cuit, contributor_type, per, ret)

    def _create_arba_padron(self, per_lines, ret_lines, from_date, to_date):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
            zip_file.writestr("Per.TXT", "\n".join(per_lines) + "\n")
            zip_file.writestr("Ret.TXT", "\n".join(ret_lines) + "\n")
        padron = self.padron_model.create(
            {
                "state_id": self.state_arba.id,
                "file_padron": base64.b64encode(buffer.getvalue()).decode(),
                "filename": "padron_arba.zip",
                "l10n_ar_padron_from_date": from_date,
                "l10n_ar_padron_to_date": to_date,
            }
        )
        self.addCleanup(shutil.rmtree, padron._get_padron_tmp_dir(), ignore_errors=True)
        return padron

    def _create_santa_fe_padron(self, lines):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
            zip_file.writestr("PARP.TXT", "\n".join(lines) + "\n")
        padron = self.padron_model.create(
            {
                "state_id": self.state_santa_fe.id,
                "file_padron": base64.b64encode(buffer.getvalue()).decode(),
                "filename": "padron_santafe.zip",
                "l10n_ar_padron_from_date": self.today,
                "l10n_ar_padron_to_date": self.today + relativedelta(days=30),
            }
        )
        self.addCleanup(shutil.rmtree, padron._get_padron_tmp_dir(), ignore_errors=True)
        return padron

    def test_arba_different_months_do_not_share_extracted_files(self):
        """Dos padrones de distinto mes no deben devolver la alícuota del otro."""
        cuit = "30112223351"
        padron_1 = self._create_arba_padron(
            [self._line("NRO-1", cuit, "11,00")],
            [self._line("NRO-1", cuit, "1,00")],
            self.today,
            self.today + relativedelta(months=1, days=-1),
        )
        padron_2 = self._create_arba_padron(
            [self._line("NRO-2", cuit, "22,00")],
            [self._line("NRO-2", cuit, "2,00")],
            self.today + relativedelta(months=1),
            self.today + relativedelta(months=1, days=30),
        )
        partner = self._create_partner(cuit)

        # el padrón de ARBA no informa tipo de contribuyente, por eso el 4to elemento es False
        self.assertEqual(padron_1._get_aliquot(partner), ("NRO-1", "1.00", "11.00", False))
        self.assertEqual(padron_2._get_aliquot(partner), ("NRO-2", "2.00", "22.00", False))

    def test_replaced_file_is_read_again(self):
        """Al reemplazar el archivo de un padrón ya leído se usa el nuevo, no el que quedó extraído."""
        cuit = "30112223351"
        partner = self._create_partner(cuit)
        new_arba = self._create_arba_padron(
            [self._line("NRO-2", cuit, "22,00")],
            [self._line("NRO-2", cuit, "2,00")],
            self.today + relativedelta(months=2),
            self.today + relativedelta(months=2, days=1),
        )
        arba = self._create_arba_padron(
            [self._line("NRO-1", cuit, "11,00")], [self._line("NRO-1", cuit, "1,00")], self.today, self.today
        )
        self.assertEqual(arba._get_aliquot(partner), ("NRO-1", "1.00", "11.00", False))
        old_dir = arba._get_padron_tmp_dir()
        arba.file_padron = new_arba.file_padron
        self.addCleanup(shutil.rmtree, arba._get_padron_tmp_dir(), ignore_errors=True)
        self.assertEqual(arba._get_aliquot(partner), ("NRO-2", "2.00", "22.00", False))
        self.assertFalse(os.path.isdir(old_dir))

    def test_santa_fe_does_not_redecode_binary_on_second_cuit(self):
        """El binario se extrae una sola vez, no por cada CUIT consultado."""
        cuit_a, cuit_b = "20222333440", "20222333459"
        padron = self._create_santa_fe_padron(
            [self._parp_line(cuit_a, "5,00", "3,00"), self._parp_line(cuit_b, "7,50", "4,25")]
        )
        partner_a = self._create_partner(cuit_a)
        partner_b = self._create_partner(cuit_b)

        calls = []
        original = type(padron)._descompress_file

        def counting(self, *args):
            calls.append(1)
            return original(self, *args)

        with patch.object(type(padron), "_descompress_file", counting):
            result_a = padron._get_aliquot(partner_a)
            result_b = padron._get_aliquot(partner_b)

        self.assertEqual(len(calls), 1, "no debe re-decodificar/re-unzipear en la 2da consulta")
        self.assertEqual(result_a, (True, 3.0, 5.0, "D"))
        self.assertEqual(result_b, (True, 4.25, 7.5, "D"))

    def test_find_aliquot_ignores_substring_match(self):
        """El CUIT aparece embebido en otro campo en la 1ra linea; debe matchear la exacta."""
        cuit = "30112223335"
        path = self._write_padron_file(
            [self._line("DECOY", "RAZON%sSA" % cuit, "99,99"), self._line("NRO789", cuit, "7,00")]
        )
        nro, aliq = self.padron_model._find_aliquot(path, cuit)

        self.assertEqual((nro, aliq), ("NRO789", "7,00"))

    def test_extraction_does_not_leave_zip_copy_in_tmp(self):
        """Descomprimir no deja en /tmp la copia temporal del zip."""
        cuit = "30112223351"
        padron = self._create_arba_padron(
            [self._line("NRO-1", cuit, "11,00")],
            [self._line("NRO-1", cuit, "1,00")],
            self.today,
            self.today + relativedelta(days=30),
        )
        partner = self._create_partner(cuit)
        # Own temp dir: other processes may write to the shared /tmp while the test runs.
        tmp_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp_root, ignore_errors=True)

        with patch.object(tempfile, "tempdir", tmp_root):
            padron._get_aliquot(partner)

        self.assertFalse(os.listdir(tmp_root))

    def test_extraction_reads_zip_from_filestore(self):
        """Con el padrón en el filestore, se extrae desde ahí sin leer el contenido del campo."""
        cuit = "30112223351"
        padron = self._create_arba_padron(
            [self._line("NRO-1", cuit, "11,00")],
            [self._line("NRO-1", cuit, "1,00")],
            self.today,
            self.today + relativedelta(days=30),
        )
        partner = self._create_partner(cuit)
        self.assertTrue(padron._get_padron_store_path())

        def no_content(value):
            raise AssertionError("the field should not be read")

        with patch.object(type(padron.file_padron), "content", property(no_content)):
            self.assertEqual(padron._get_aliquot(partner), ("NRO-1", "1.00", "11.00", False))

    def test_extraction_without_filestore_path_decodes_the_field(self):
        """Si el padrón no está guardado como archivo, se extrae leyendo el campo como antes."""
        cuit = "30112223351"
        padron = self._create_arba_padron(
            [self._line("NRO-1", cuit, "11,00")],
            [self._line("NRO-1", cuit, "1,00")],
            self.today,
            self.today + relativedelta(days=30),
        )
        partner = self._create_partner(cuit)

        with patch.object(type(padron), "_get_padron_store_path", return_value=False):
            self.assertEqual(padron._get_aliquot(partner), ("NRO-1", "1.00", "11.00", False))

    def _fixed_line(self, kind, cuit, aliq):
        # Same layout as the real ARBA files: every line has the same length and CUITs are sorted.
        return "%s;29102026;01112026;30112026;%s;D;N;N;%s;01;" % (kind, cuit, aliq)

    def _padron_test_dir(self):
        path = os.path.join(padron_module.PADRON_TMP_ROOT, self.env.cr.dbname, "test_files")
        os.makedirs(path, exist_ok=True)
        self.addCleanup(shutil.rmtree, path, ignore_errors=True)
        return path

    def _write_padron_file(self, lines):
        fp = tempfile.NamedTemporaryFile("w", suffix=".TXT", delete=False, dir=self._padron_test_dir())
        with fp:
            fp.write("\n".join(lines) + "\n")
        return fp.name

    def test_sorted_fixed_width_padron_is_bisected(self):
        """Un padrón ordenado y de ancho fijo se busca por bisección, sin grep."""
        cuits = ["20000033481", "20111222333", "27222333444", "30112223351", "33999888775"]
        path = self._write_padron_file([self._fixed_line("R", c, "%d,50" % i) for i, c in enumerate(cuits)])

        with patch("subprocess.run", side_effect=AssertionError("grep should not run")):
            for i, cuit in enumerate(cuits):
                self.assertEqual(self.padron_model._find_aliquot(path, cuit), ("30112026", "%d,50" % i))
            self.assertEqual(self.padron_model._find_aliquot(path, "30112223352"), (False, False))
            self.assertEqual(self.padron_model._find_aliquot(path, "2000003348"), (False, False))

    def test_unsorted_padron_falls_back_to_grep(self):
        """Si el padrón no viene ordenado por CUIT, la consulta usa grep y encuentra igual."""
        cuits = ["30112223351", "20000033481", "27222333444"]
        path = self._write_padron_file([self._fixed_line("R", c, "1,00") for c in cuits])

        self.assertFalse(self.padron_model._get_padron_layout(path))
        for cuit in cuits:
            self.assertEqual(self.padron_model._find_aliquot(path, cuit), ("30112026", "1,00"))

    def test_variable_width_padron_falls_back_to_grep(self):
        """Si las líneas no miden todas lo mismo, la consulta usa grep y encuentra igual."""
        path = self._write_padron_file(
            [self._fixed_line("R", "20000033481", "1,00"), self._fixed_line("R", "30112223351", "10,00")]
        )

        self.assertFalse(self.padron_model._get_padron_layout(path))
        self.assertEqual(self.padron_model._find_aliquot(path, "30112223351"), ("30112026", "10,00"))

    def test_find_aliquot_raises_when_padron_cannot_be_read(self):
        """Si grep no puede leer el archivo, da error en vez de devolver que el CUIT no figura."""
        with self.assertLogs(padron_module._logger.name, level="WARNING"), self.assertRaises(UserError):
            self.padron_model._find_aliquot(os.path.join(self._padron_test_dir(), "missing.txt"), "30112223351")

    def test_paths_outside_padron_folder_are_rejected(self):
        """Solo se leen archivos de la carpeta de padrones de la base."""
        path = self._write_padron_file([self._fixed_line("R", "20000033481", "1,00")])
        outside = os.path.join(self._padron_test_dir(), "..", "..", "..", os.path.basename(path))
        for call in (
            lambda: self.padron_model._find_aliquot("/etc/hostname", "20000033481"),
            lambda: self.padron_model._find_aliquot(outside, "20000033481"),
            lambda: self.padron_model._get_padron_layout("/etc/hostname"),
            lambda: self.padron_model._find_file("/etc", "Ret"),
            lambda: self.padron_model._find_padron_file("/etc"),
        ):
            with self.assertRaises(UserError):
                call()

    def test_extraction_skips_other_files(self):
        """Del zip se extraen solo los .txt y .csv."""
        cuit = "30112223351"
        padron = self._create_arba_padron(
            [self._line("NRO-1", cuit, "11,00")],
            [self._line("NRO-1", cuit, "1,00")],
            self.today,
            self.today + relativedelta(days=30),
        )
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as zip_file:
            zip_file.writestr("Per.TXT", self._line("NRO-1", cuit, "11,00") + "\n")
            zip_file.writestr("notes.py", "print('x')\n")
        padron.file_padron = base64.b64encode(buffer.getvalue()).decode()

        padron._descompress_file()

        self.assertEqual(sorted(os.listdir(padron._get_padron_tmp_dir())), ["Per.TXT"])

    def test_extraction_rejects_too_large_padron(self):
        """Si el contenido del zip supera el tope, no se extrae."""
        cuit = "30112223351"
        padron = self._create_arba_padron(
            [self._line("NRO-1", cuit, "11,00")],
            [self._line("NRO-1", cuit, "1,00")],
            self.today,
            self.today + relativedelta(days=30),
        )
        with patch.object(padron_module, "PADRON_MAX_EXTRACTED_SIZE", 10), self.assertRaises(UserError):
            padron._descompress_file()
        self.assertFalse(os.path.isdir(padron._get_padron_tmp_dir()))
