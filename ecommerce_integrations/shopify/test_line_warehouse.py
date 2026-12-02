"""Which warehouse a Shopify order line is taken from. No site needed:

python -m unittest ecommerce_integrations.shopify.test_line_warehouse
"""

import unittest
from unittest import mock

from ecommerce_integrations.shopify import line_warehouse as lw

MAIN = "Main - C"
OPEN = "Open Box - C"
OTHER = "Somewhere Else - C"


class Setting:
	company = "C"
	warehouse = MAIN

	def __init__(self, mapped):
		self.mapped = mapped

	def get_erpnext_warehouses(self):
		return self.mapped


class Choose(unittest.TestCase):
	def test_default_in_a_mapped_warehouse_wins(self):
		self.assertEqual(lw.choose(OPEN, [MAIN, OPEN], MAIN), OPEN)

	def test_default_outside_the_mapped_warehouses_is_ignored(self):
		self.assertEqual(lw.choose(OTHER, [MAIN, OPEN], MAIN), MAIN)

	def test_no_default_stays_on_the_setting(self):
		self.assertEqual(lw.choose(None, [MAIN, OPEN], MAIN), MAIN)
		self.assertEqual(lw.choose("", [MAIN, OPEN], MAIN), MAIN)


class ForItem(unittest.TestCase):
	def test_one_mapped_warehouse_asks_nothing(self):
		with mock.patch.object(lw, "item_default_warehouse") as ask:
			self.assertEqual(lw.for_item("X", Setting([MAIN])), MAIN)
			self.assertEqual(lw.for_item("X", Setting([])), MAIN)
		ask.assert_not_called()

	def test_refurbished_item_goes_to_its_own_warehouse(self):
		with mock.patch.object(lw, "item_default_warehouse", return_value=OPEN):
			self.assertEqual(lw.for_item("X-R", Setting([MAIN, OPEN])), OPEN)

	def test_ordinary_item_stays(self):
		with mock.patch.object(lw, "item_default_warehouse", return_value=MAIN):
			self.assertEqual(lw.for_item("X", Setting([MAIN, OPEN])), MAIN)
		with mock.patch.object(lw, "item_default_warehouse", return_value=OTHER):
			self.assertEqual(lw.for_item("X", Setting([MAIN, OPEN])), MAIN)


class Header(unittest.TestCase):
	def test_all_lines_on_the_setting_keeps_the_header(self):
		rows = [{"warehouse": MAIN}, {"warehouse": MAIN}]
		self.assertEqual(lw.header_warehouse(rows, Setting([MAIN, OPEN])), MAIN)
		self.assertEqual(lw.header_warehouse([], Setting([MAIN, OPEN])), MAIN)

	def test_a_line_elsewhere_empties_the_header(self):
		rows = [{"warehouse": MAIN}, {"warehouse": OPEN}]
		self.assertIsNone(lw.header_warehouse(rows, Setting([MAIN, OPEN])))


if __name__ == "__main__":
	unittest.main()
