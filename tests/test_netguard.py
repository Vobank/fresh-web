import ipaddress
import unittest

from fresh_web.netguard import BlockedAddressError, NetGuard, check_hostname, embedded_ipv4, is_public_ip


def ip(s):
    return ipaddress.ip_address(s)


class PublicIpTests(unittest.TestCase):
    def test_blocks_private_and_special_ranges(self):
        for addr in [
            "127.0.0.1", "127.255.255.254", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254",
            "100.64.0.1", "0.0.0.0", "0.1.2.3", "224.0.0.1", "255.255.255.255", "198.18.0.1", "192.0.0.170",
            "::1", "::", "fe80::1", "fc00::1", "fd12:3456::1", "ff02::1",
            "::ffff:127.0.0.1", "::ffff:169.254.169.254", "64:ff9b::a9fe:a9fe", "2002:7f00:1::1", "::127.0.0.1",
        ]:
            with self.subTest(addr=addr):
                self.assertFalse(is_public_ip(ip(addr)))

    def test_allows_public(self):
        for addr in ["8.8.8.8", "1.1.1.1", "93.184.216.34", "2606:4700:4700::1111", "::ffff:8.8.8.8"]:
            with self.subTest(addr=addr):
                self.assertTrue(is_public_ip(ip(addr)))

    def test_embedded_ipv4(self):
        self.assertEqual(str(embedded_ipv4(ip("::ffff:10.0.0.1"))), "10.0.0.1")
        self.assertEqual(str(embedded_ipv4(ip("64:ff9b::7f00:1"))), "127.0.0.1")
        self.assertIsNone(embedded_ipv4(ip("8.8.8.8")))


class HostnameTests(unittest.TestCase):
    def test_local_names(self):
        for host in ["localhost", "LOCALHOST.", "foo.localhost", "printer.local", "metadata.google.internal", "nas.home.arpa"]:
            with self.subTest(host=host):
                with self.assertRaises(BlockedAddressError):
                    check_hostname(host)

    def test_normal_names_pass(self):
        check_hostname("example.com")
        check_hostname("localhost.example.com")


class ResolveTests(unittest.TestCase):
    def test_literal_private_addresses_are_blocked(self):
        guard = NetGuard(allow_private=False)
        for host in ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1"]:
            with self.subTest(host=host):
                with self.assertRaises(BlockedAddressError):
                    guard.resolve(host, 80)

    def test_numeric_obfuscations_are_resolved_then_blocked(self):
        guard = NetGuard(allow_private=False)
        for host in ["2130706433", "0x7f000001", "127.1"]:
            with self.subTest(host=host):
                try:
                    guard.resolve(host, 80)
                except BlockedAddressError:
                    continue
                except OSError:
                    continue  # platform resolver refuses the form entirely: also safe
                self.fail(f"{host} was not blocked")

    def test_allow_private_switch(self):
        guard = NetGuard(allow_private=True)
        addrs = guard.resolve("127.0.0.1", 80)
        self.assertTrue(addrs)


if __name__ == "__main__":
    unittest.main()
