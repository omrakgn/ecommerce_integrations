"""Which gateway actually paid a Shopify order.

The order's `payment_gateway_names` lists every gateway the customer *tried*, in the
order tried, including the attempts that failed. Order #1477 (2026-12-01): a Visa
through Shop Pay was declined, the customer paid with Klarna, Shopify reported
["shopify_payments", "Klarna ..."] and the whole 839.30 was posted to the card
account. The entry carried a "split payment" note although nothing was split, and
the same mistake with a one-name list would have carried no note at all.

Who paid is in the order's transactions: the successful `sale` and `capture` rows.
They are not in the webhook payload, so they are read from Shopify, and only when
the name list has more than one entry: with a single name there is nothing to choose.

- one gateway took money: the whole invoice goes to its account, no note;
- several did and their amounts add up to the invoice: one Payment Entry each;
- anything else (transactions unreadable, none successful, amounts that do not add
  up, a gateway without an account of its own): one entry as before, with a note that
  says what is known, because a wrong split is worse than a visible open question.

No site needed for the tests: python -m unittest ecommerce_integrations.shopify.test_sale_payment
"""

import frappe
from frappe.utils import cstr, flt

# Transaction kinds that bring money in. An authorization only reserves it; a void
# or a refund is not a payment of the sale.
MONEY_IN = ("sale", "capture")
TOLERANCE = 0.01


def paid_by_gateway(transactions) -> list:
	"""[(gateway, amount)] of the successful payments, gateways in the order first seen."""
	toplam = {}
	for t in transactions or []:
		if t.get("kind") not in MONEY_IN or t.get("status") != "success":
			continue
		gateway = cstr(t.get("gateway"))
		if not gateway:
			continue
		toplam[gateway] = flt(toplam.get(gateway)) + flt(t.get("amount"))
	return [(g, flt(a, 2)) for g, a in toplam.items() if flt(a) > 0]


def as_listed(gateway, names) -> str:
	"""The gateway under the name the order lists it by.

	The Payment Gateway Mapping is keyed by the names in `payment_gateway_names`. A
	transaction usually carries the same name; where it carries a longer or shorter
	form of one ("Klarna" against "Klarna Payments for Enterprise"), the listed name
	is used so the mapping still finds it. No single listed name fits: left as it is.
	"""
	kucuk = gateway.lower()
	for n in names:
		if n.lower() == kucuk:
			return n
	benzer = [n for n in names if n.lower() in kucuk or kucuk in n.lower()]
	return benzer[0] if len(benzer) == 1 else gateway


def _amounts(paid) -> str:
	return ", ".join(f"{g} {a:.2f}" for g, a in paid)


def plan(names, transactions, total) -> dict:
	"""{"entries": [(gateway, amount or None)], "note": str or None}.

	`amount` None: whatever is still open on the invoice. `transactions` None: they
	were not read (one name only) or could not be read.
	"""
	names = [cstr(n) for n in (names or []) if n]
	ilk = names[0] if names else ""
	if len(names) <= 1:
		return {"entries": [(ilk, None)], "note": None}

	if transactions is None:
		return {
			"entries": [(ilk, None)],
			"note": (
				f"Shopify lists several payment methods for this order ({', '.join(names)}) and its "
				f"transactions could not be read. The full amount is posted to the account of '{ilk}'. "
				"Check in Shopify which one paid."
			),
		}

	paid = [(as_listed(g, names), a) for g, a in paid_by_gateway(transactions)]
	if not paid:
		return {
			"entries": [(ilk, None)],
			"note": (
				f"Shopify lists several payment methods for this order ({', '.join(names)}) and none of "
				f"its transactions is a successful payment. The full amount is posted to the account of "
				f"'{ilk}'. Check in Shopify which one paid."
			),
		}
	if len(paid) == 1:
		return {"entries": [(paid[0][0], None)], "note": None}

	odenen = sum(a for _g, a in paid)
	if abs(odenen - flt(total)) > TOLERANCE:
		buyuk = max(paid, key=lambda row: row[1])[0]
		return {
			"entries": [(buyuk, None)],
			"note": (
				f"Shopify split payment: {_amounts(paid)}. That is {odenen:.2f}, the invoice is "
				f"{flt(total):.2f}. The full amount is posted to the account of '{buyuk}'. "
				"Split it manually."
			),
		}
	# The last entry takes what is left, so a rounding cent never stays open.
	entries = [(g, a) for g, a in paid[:-1]] + [(paid[-1][0], None)]
	return {"entries": entries, "note": None, "split": paid}


def one_entry(paid, why) -> dict:
	"""A split that cannot be booked as one: everything on the largest part, and say so."""
	buyuk = max(paid, key=lambda row: row[1])[0]
	return {
		"entries": [(buyuk, None)],
		"note": (
			f"Shopify split payment: {_amounts(paid)}. {why} The full amount is posted to the "
			f"account of '{buyuk}'. Split it manually."
		),
	}


def _fetch(order_id) -> list:
	from shopify.resources import Transaction

	return [t.to_dict() for t in Transaction.find(order_id=order_id)]


def transactions_if_needed(shopify_order):
	"""The order's transactions when the gateway has to be chosen, else None.

	Never raises: an invoice must not fail because Shopify did not answer. Call it
	with no open database work that others wait on; it talks to Shopify.
	"""
	names = shopify_order.get("payment_gateway_names") or []
	if len(names) <= 1:
		return None
	# A payload that already carries them (old order sync, tests) needs no call.
	if shopify_order.get("transactions"):
		return shopify_order.get("transactions")
	try:
		from ecommerce_integrations.shopify.connection import temp_shopify_session

		return temp_shopify_session(_fetch)(shopify_order.get("id"))
	except Exception:
		frappe.log_error(
			title="Shopify: could not read the order's transactions",
			message=f"Order {shopify_order.get('name')} ({shopify_order.get('id')})\n{frappe.get_traceback()}",
		)
		return None


# ---------------------------------------------------------------------------
# Looking back
# ---------------------------------------------------------------------------


def audit(days=120, limit=200):
	"""Read only: Shopify invoices whose order listed several payment methods.

	For each, what Shopify says was paid by which gateway, and the account the
	payment was posted to. `ok` False: the money is on another account than the
	gateway that took it, or a real split sits on one account.

	bench --site <site> execute ecommerce_integrations.shopify.sale_payment.audit
	"""
	from frappe.utils import add_days, nowdate

	from ecommerce_integrations.shopify.connection import temp_shopify_session
	from ecommerce_integrations.shopify.constants import ORDER_ID_FIELD, PAYMENT_METHOD_FIELD, SETTING_DOCTYPE
	from ecommerce_integrations.shopify.invoice import get_mode_of_payment, get_mode_of_payment_account

	setting = frappe.get_doc(SETTING_DOCTYPE)
	rows = frappe.db.sql(
		f"""
		select distinct si.name, si.company, si.grand_total, si.posting_date,
			si.{ORDER_ID_FIELD} as order_id, so.{PAYMENT_METHOD_FIELD} as listed
		from `tabSales Invoice` si
		join `tabSales Invoice Item` sii on sii.parent = si.name
		join `tabSales Order` so on so.name = sii.sales_order
		where si.docstatus = 1 and si.is_return = 0
			and ifnull(si.{ORDER_ID_FIELD}, '') != ''
			and so.{PAYMENT_METHOD_FIELD} like %(several)s
			and si.posting_date >= %(cutoff)s
		order by si.posting_date
		limit %(limit)s
		""",
		{"several": "%,%", "cutoff": add_days(nowdate(), -int(days)), "limit": int(limit)},
		as_dict=True,
	)
	fetch = temp_shopify_session(_fetch)
	sonuc = []
	for row in rows:
		# Nothing was written; let go of the snapshot before talking to Shopify.
		frappe.db.rollback()
		posted = frappe.db.sql(
			"""
			select pe.name, pe.paid_to, pe.paid_amount
			from `tabPayment Entry Reference` per
			join `tabPayment Entry` pe on pe.name = per.parent
			where per.reference_doctype = 'Sales Invoice' and per.reference_name = %s
				and pe.docstatus = 1 and pe.payment_type = 'Receive'
			""",
			row.name,
			as_dict=True,
		)
		try:
			paid = paid_by_gateway(fetch(row.order_id))
		except Exception as e:
			sonuc.append({"invoice": row.name, "ok": None, "problem": f"Shopify: {e}"})
			continue
		beklenen = {}
		for gateway, amount in paid:
			hesap = get_mode_of_payment_account(get_mode_of_payment(gateway, setting), row.company)
			hesap = hesap or setting.cash_bank_account
			beklenen[hesap] = flt(beklenen.get(hesap)) + amount
		yazilan = {}
		for p in posted:
			yazilan[p.paid_to] = flt(yazilan.get(p.paid_to)) + flt(p.paid_amount)
		ok = bool(paid) and set(beklenen) == set(yazilan)
		if ok:
			for hesap, tutar in beklenen.items():
				if abs(tutar - yazilan[hesap]) > TOLERANCE:
					ok = False
		sonuc.append(
			{
				"invoice": row.name,
				"date": cstr(row.posting_date),
				"total": flt(row.grand_total),
				"listed": row.listed,
				"paid": _amounts(paid),
				"posted": ", ".join(f"{p.name} {p.paid_to} {flt(p.paid_amount):.2f}" for p in posted),
				"ok": ok,
			}
		)
	frappe.db.rollback()
	yanlis = [r for r in sonuc if r.get("ok") is False]
	print(f"{len(sonuc)} invoices with several listed payment methods, {len(yanlis)} to look at")
	for r in sonuc:
		if r.get("ok") is not True:
			print(r)
	return sonuc
