"""Run the board's real Ethernet/LAN-hub code with an MDIO page double.

This checks the stock rtl8309n transaction order, preserved register bits,
readback, bounded waits and failure handling. It does not model the RTL8309M,
its ports, RMII timing or the physical network.
"""
import unittest

from test_display import ROOT, run_c


class Ethernet(unittest.TestCase):
    def test_lanhub_sequence_and_failures(self):
        self.assertIn("3 failure paths", run_c("ethernet-policy-test", ROOT / "tests/ethernet_host.c"))


if __name__ == "__main__":
    unittest.main()
