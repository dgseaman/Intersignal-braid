"""Give frozen OpenSSL a portable CA bundle, preserving operator overrides."""
import os
from pathlib import Path
import sys

if getattr(sys, 'frozen', False) and 'SSL_CERT_FILE' not in os.environ:
    certificate = Path(sys._MEIPASS) / 'certifi' / 'cacert.pem'
    if not certificate.is_file():
        raise RuntimeError('The bundled TLS certificate store is missing. Re-extract the complete app.')
    os.environ['SSL_CERT_FILE'] = str(certificate)
