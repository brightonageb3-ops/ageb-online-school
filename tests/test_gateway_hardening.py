import unittest
from gateway import safe_checkout

class GatewayHardeningTest(unittest.TestCase):
    def test_only_approved_https_host_and_port(self):
        self.assertTrue(safe_checkout('https://pay.pesapal.com/checkout','live'))
        for url in ('http://pay.pesapal.com/checkout','https://pay.pesapal.com:8443/checkout','https://pay.pesapal.com.attacker.invalid/checkout','https://user:secret@pay.pesapal.com/checkout','https://cybqa.pesapal.com/checkout','https://pay.pesapal.com:bad/checkout'):
            self.assertFalse(safe_checkout(url,'live'))
        self.assertFalse(safe_checkout('https://pay.pesapal.com/checkout','unknown'))
