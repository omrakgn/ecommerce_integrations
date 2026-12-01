"""Who paid a Shopify order. No site needed:

python -m unittest ecommerce_integrations.shopify.test_sale_payment
"""

import unittest
from unittest import mock

from ecommerce_integrations.shopify import sale_payment as sp

CARD = "shopify_payments"
KLARNA = "Klarna Payments for Enterprise"


def t(gateway, amount, kind="sale", status="success"):
	return {"gateway": gateway, "amount": str(amount), "kind": kind, "status": status}


class PaidByGateway(unittest.TestCase):
	def test_failed_attempt_is_not_a_payment(self):
		# Order #1477: the card was declined, Klarna paid.
		rows = [t(CARD, "839.30", status="failure"), t(KLARNA, "839.30")]
		self.assertEqual(sp.paid_by_gateway(rows), [(KLARNA, 839.30)])

	def test_authorization_and_refund_bring_no_money(self):
		rows = [
			t(CARD, "100.00", kind="authorization"),
			t(CARD, "100.00", kind="capture"),
			t(CARD, "20.00", kind="refund"),
			t(CARD, "5.00", kind="void"),
		]
		self.assertEqual(sp.paid_by_gateway(rows), [(CARD, 100.0)])

	def test_pending_and_error_do_not_count(self):
		rows = [t(CARD, "50", status="pending"), t(CARD, "50", status="error")]
		self.assertEqual(sp.paid_by_gateway(rows), [])

	def test_same_gateway_twice_adds_up_and_order_is_kept(self):
		rows = [t("gift_card", "25.00"), t(CARD, "40.00"), t("gift_card", "10.00")]
		self.assertEqual(sp.paid_by_gateway(rows), [("gift_card", 35.0), (CARD, 40.0)])

	def test_nothing(self):
		self.assertEqual(sp.paid_by_gateway(None), [])


class Plan(unittest.TestCase):
	def test_one_name_needs_no_transactions(self):
		self.assertEqual(sp.plan([KLARNA], None, 100), {"entries": [(KLARNA, None)], "note": None})
		self.assertEqual(sp.plan([], None, 100), {"entries": [("", None)], "note": None})

	def test_declined_card_then_klarna_goes_to_klarna_without_a_note(self):
		rows = [t(CARD, "839.30", status="failure"), t(KLARNA, "839.30")]
		self.assertEqual(sp.plan([CARD, KLARNA], rows, 839.30), {"entries": [(KLARNA, None)], "note": None})

	def test_real_split_gives_one_entry_each_and_the_last_takes_the_rest(self):
		rows = [t("gift_card", "50.00"), t(CARD, "789.30")]
		karar = sp.plan(["gift_card", CARD], rows, 839.30)
		self.assertEqual(karar["entries"], [("gift_card", 50.0), (CARD, None)])
		self.assertIsNone(karar["note"])
		self.assertEqual(karar["split"], [("gift_card", 50.0), (CARD, 789.30)])

	def test_split_that_does_not_add_up_stays_one_entry_on_the_largest(self):
		rows = [t("gift_card", "50.00"), t(CARD, "700.00")]
		karar = sp.plan(["gift_card", CARD], rows, 839.30)
		self.assertEqual(karar["entries"], [(CARD, None)])
		self.assertIn("750.00", karar["note"])
		self.assertIn("839.30", karar["note"])
		self.assertNotIn("split", karar)

	def test_unreadable_transactions_fall_back_to_the_first_name_and_say_so(self):
		karar = sp.plan([CARD, KLARNA], None, 839.30)
		self.assertEqual(karar["entries"], [(CARD, None)])
		self.assertIn("could not be read", karar["note"])

	def test_no_successful_payment_falls_back_and_says_so(self):
		karar = sp.plan([CARD, KLARNA], [t(CARD, "10", status="failure")], 10)
		self.assertEqual(karar["entries"], [(CARD, None)])
		self.assertIn("none of its transactions", karar["note"])

	def test_one_entry_names_the_largest_and_the_reason(self):
		karar = sp.one_entry([("gift_card", 50.0), (CARD, 789.3)], "'gift_card' has no account of its own.")
		self.assertEqual(karar["entries"], [(CARD, None)])
		self.assertIn("gift_card 50.00, shopify_payments 789.30", karar["note"])
		self.assertIn("no account of its own", karar["note"])


class AsListed(unittest.TestCase):
	def test_same_name_in_another_case(self):
		self.assertEqual(sp.as_listed("KLARNA", [CARD, "Klarna"]), "Klarna")

	def test_longer_or_shorter_form_of_a_listed_name(self):
		self.assertEqual(sp.as_listed(KLARNA, [CARD, "Klarna"]), "Klarna")
		self.assertEqual(sp.as_listed("Klarna", [CARD, KLARNA]), KLARNA)

	def test_unknown_or_ambiguous_stays(self):
		self.assertEqual(sp.as_listed("paypal", [CARD, "Klarna"]), "paypal")
		self.assertEqual(sp.as_listed("Klarna", ["Klarna Pay Later", "Klarna Pay Now"]), "Klarna")

	def test_plan_posts_to_the_listed_name(self):
		rows = [t(CARD, "839.30", status="failure"), t(KLARNA, "839.30")]
		self.assertEqual(sp.plan([CARD, "Klarna"], rows, 839.30)["entries"], [("Klarna", None)])


class Fetching(unittest.TestCase):
	def test_single_gateway_never_calls_shopify(self):
		with mock.patch.object(sp, "_fetch") as fetch:
			self.assertIsNone(sp.transactions_if_needed({"id": 1, "payment_gateway_names": [KLARNA]}))
		fetch.assert_not_called()

	def test_transactions_in_the_payload_are_used(self):
		rows = [t(KLARNA, "5")]
		order = {"id": 1, "payment_gateway_names": [CARD, KLARNA], "transactions": rows}
		with mock.patch.object(sp, "_fetch") as fetch:
			self.assertEqual(sp.transactions_if_needed(order), rows)
		fetch.assert_not_called()


if __name__ == "__main__":
	unittest.main()
