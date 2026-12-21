"""Run device lifecycle checks without external services."""
import secrets
import unittest

from gateway.auth import Auth


class DeviceTests(unittest.TestCase):
    def test_pair_once_and_revoke(self):
        auth = Auth(":memory:", secrets.token_bytes(32))
        self.addCleanup(auth.c.close)
        code = auth.new_pairing_code()
        device, tokens = auth.pair(code, "sample")
        self.assertEqual(auth.verify(tokens["access"]), device)
        with self.assertRaises(PermissionError):
            auth.pair(code, "other")
        auth.revoke(device)
        with self.assertRaises(PermissionError):
            auth.verify(tokens["access"])


if __name__ == "__main__":
    unittest.main()
