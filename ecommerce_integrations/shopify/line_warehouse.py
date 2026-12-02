"""Which warehouse a Shopify order line is taken from.

Every line used to get the one warehouse in Shopify Setting. That is wrong for an
item that is only ever kept somewhere else (a refurbished item in the open-box
warehouse): the order asks the main warehouse for stock it never holds and the
delivery note stops on it.

Rule: the item's own default warehouse (Item > Item Defaults, for the setting's
company) wins, but only when that warehouse is one of those mapped to a Shopify
location. Anything else, and every item without a default, stays on the setting's
warehouse as before, so an item whose default points at an unrelated warehouse
does not move.

Shopify's own assignment of the line to a location is deliberately not read: it
is not in the order payload, and Shopify can change it after the order is in.

No site needed for the tests: python -m unittest ecommerce_integrations.shopify.test_line_warehouse
"""

import frappe


def choose(default_warehouse, mapped, fallback):
	"""The line's warehouse, from the item's default and the mapped warehouses."""
	if default_warehouse and default_warehouse in (mapped or []):
		return default_warehouse
	return fallback


def item_default_warehouse(item_code, company):
	if not item_code or not company:
		return None
	return frappe.db.get_value(
		"Item Default", {"parent": item_code, "parenttype": "Item", "company": company}, "default_warehouse"
	)


def for_item(item_code, setting):
	mapped = setting.get_erpnext_warehouses()
	# One mapped warehouse: nothing to choose, and no query per line.
	if len(set(mapped)) <= 1:
		return setting.warehouse
	return choose(item_default_warehouse(item_code, setting.company), mapped, setting.warehouse)


def header_warehouse(items, setting):
	"""The order's "Set Warehouse": the setting's, unless the lines differ.

	With lines in different warehouses the header is left empty, so nothing that
	copies the header onto the rows can put them back on one warehouse.
	"""
	for item in items or []:
		if item.get("warehouse") and item.get("warehouse") != setting.warehouse:
			return None
	return setting.warehouse
