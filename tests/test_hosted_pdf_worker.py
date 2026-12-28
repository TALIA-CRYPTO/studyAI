"""A PDF worker must locate deployed packages without inheriting secrets."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv

import pypdf

ROOT = Path(__file__).resolve().parents[1]


def fixture_pdf():
    stream = b"BT /F1 12 Tf 72 720 Td (Synthetic PDF test evidence.) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 6\n0000000000 65535 f \n"
    for offset in offsets:
        pdf += f"{offset:010d} 00000 n \n".encode()
    pdf += f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(pdf)


class HostedPDFWorkerTests(unittest.TestCase):
    def test_target_installed_pypdf_is_available_to_isolated_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            venv.EnvBuilder(with_pip=False).create(root / "venv")
            executable = root / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            target = root / "target"
            shutil.copytree(Path(pypdf.__file__).resolve().parent, target / "pypdf")
            env = {k: v for k, v in os.environ.items()
                   if k in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL")}
            env["PYTHONPATH"] = str(target)
            env["STUDYAI_SYNTHETIC_SECRET"] = "never-inherit"
            code = (
                "import sys; from app.services.safe_pdf import parse_pdf; "
                "pages = parse_pdf(sys.stdin.buffer.read()); "
                "assert pages == [{'page_number': 1, 'text': 'Synthetic PDF test evidence.'}]"
            )
            result = subprocess.run([str(executable), "-c", code], cwd=ROOT,
                                    env=env, input=fixture_pdf(), capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
