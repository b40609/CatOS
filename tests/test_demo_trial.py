"""Offline proof for the combined beta."""
from decimal import Decimal as D
import unittest

from catos.demo_trial import lots, difference


class NetTests(unittest.TestCase):
    def test_offset_and_round_once(self):
        self.assertEqual(lots(["3", "-3"], ["1", "1", "1"]), (0, 0))
        self.assertEqual(lots(["-.06", "-.06"], [".1", "1", "1"]), (D("-1.2"), -1))

    def test_reversal_and_soft_lock(self):
        self.assertEqual(difference(-3, 2, 1), -2)
        self.assertEqual(difference(-3, 0, 1, True), 0)
        self.assertEqual(difference(0, -1, 2, True), 1)
