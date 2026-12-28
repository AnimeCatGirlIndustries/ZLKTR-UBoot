"""What the rollout case takes its start for."""
import unittest
from types import SimpleNamespace

from xzboot.rollout import starts_laid_out


class Start(unittest.TestCase):
    def test_the_built_chip_is_laid_out_and_a_snapshot_as_its_run_file_says(self):
        self.assertTrue(starts_laid_out(SimpleNamespace(captures={}, laid_out=False)))
        self.assertTrue(starts_laid_out(SimpleNamespace(captures={"unit_chip": "chip"}, laid_out=True)))
        self.assertFalse(starts_laid_out(SimpleNamespace(captures={"unit_chip": "chip"}, laid_out=False)))


if __name__ == "__main__":
    unittest.main()
