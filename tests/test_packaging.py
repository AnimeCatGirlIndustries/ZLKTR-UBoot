"""Board tree import preserves every active definition."""
import unittest
from xzboot.tree import render, inventory


class BoardTree(unittest.TestCase):
    def test_all_definitions_survive_comment_removal(self):
        text = '''// old instructions
/dts-v1/;
&fec { /* note */ status = "okay"; };
&iomuxc { pinctrl_x: x { fsl,pins = <MX6QDL_PAD_GPIO_9__PWM1_OUT 0x38>; }; };
/ { purpose = "http://example.invalid/*literal*/"; partition@0 { reg = <0 0x300000>; }; };
'''
        result = render(text)
        self.assertEqual(inventory(text), inventory(result))
        self.assertIn('status = "okay"', result)
        self.assertNotIn("old instructions", result)
        self.assertIn('"http://example.invalid/*literal*/"', result)
