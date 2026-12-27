"""O chat precisa conectar mesmo quando o Python não encontra os certificados do sistema (macOS)."""
import os
import ssl
import sys
import unittest
from unittest import mock

from liveview.util import tls_context


class TlsTests(unittest.TestCase):
    def setUp(self):
        tls_context.cache_clear()
        self.addCleanup(tls_context.cache_clear)

    def test_sem_certificados_do_sistema_usa_os_do_app(self):
        with mock.patch.dict(os.environ, {"SSL_CERT_FILE": "/nao/existe", "SSL_CERT_DIR": "/nao/existe"}):
            if sys.platform != "win32":          # o Windows sempre entrega os certificados do sistema
                self.assertEqual(len(ssl.create_default_context().get_ca_certs()), 0)
            ctx = tls_context()
        self.assertGreater(len(ctx.get_ca_certs()), 50)
        self.assertTrue(ctx.check_hostname)
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)

    def test_kick_e_twitch_usam_esses_certificados(self):
        import inspect
        from liveview import realtime
        from liveview.platforms import twitch
        self.assertIn("ssl=tls_context()", inspect.getsource(realtime.ChatRealtime._run_session))
        self.assertIn("ssl=tls_context()", inspect.getsource(twitch))
