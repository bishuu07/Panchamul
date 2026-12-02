from decimal import Decimal

from .models import DealerCustomerLedger


ZERO = Decimal("0")


def add_customer_ledger(
    customer,
    entry_type,
    debit=ZERO,
    credit=ZERO,
    bonus_quantity=ZERO,
    reference="",
):
    last_entry = (
        DealerCustomerLedger.objects
        .filter(customer=customer)
        .order_by("-id")
        .first()
    )

    previous_balance = (
        last_entry.balance
        if last_entry
        else ZERO
    )

    balance = (
        previous_balance
        + debit
        - credit
    )

    entry = DealerCustomerLedger.objects.create(
        customer=customer,
        entry_type=entry_type,
        debit=debit,
        credit=credit,
        bonus_quantity=bonus_quantity,
        balance=balance,
        reference=reference[:150],
    )

    return entry.balance


def record_trip_customer_ledger(trip, sales):
    """Write the customer ledger for a closed vehicle trip.

    ``sales`` is a list of dicts with customer, amount, bonus_quantity and
    payment_mode (CASH / FONEPAY / CREDIT). For each customer this adds:

      VEHICLE_SALE  debit  = all they bought on the trip (any mode)
      PAYMENT       credit = the cash part
      PAYMENT       credit = the Fonepay part

    so cash and Fonepay sales show in the ledger without changing what
    the customer owes, and only the credit part becomes debt.
    """

    label = f"Trip {trip.trip_no} ({trip.dispatch.dispatch_no})"

    per_customer = {}

    for sale in sales:

        customer = sale["customer"]

        data = per_customer.setdefault(customer.id, {
            "customer": customer,
            "total": ZERO,
            "bonus": ZERO,
            "CASH": ZERO,
            "FONEPAY": ZERO,
            "CREDIT": ZERO,
        })

        data["total"] += sale["amount"]
        data["bonus"] += sale["bonus_quantity"]
        data[sale["payment_mode"]] += sale["amount"]

    for data in per_customer.values():

        customer = data["customer"]

        if data["total"] <= 0 and data["bonus"] <= 0:
            continue

        modes = [
            f"{name} {data[mode]:.2f}"
            for mode, name in (
                ("CASH", "cash"),
                ("FONEPAY", "Fonepay"),
                ("CREDIT", "credit"),
            )
            if data[mode]
        ]

        add_customer_ledger(
            customer=customer,
            entry_type="VEHICLE_SALE",
            debit=data["total"],
            bonus_quantity=data["bonus"],
            reference=f"{label}" + (f": {', '.join(modes)}" if modes else ""),
        )

        if data["CASH"] > 0:
            add_customer_ledger(
                customer=customer,
                entry_type="PAYMENT",
                credit=data["CASH"],
                reference=f"Cash paid on {label}",
            )

        if data["FONEPAY"] > 0:
            add_customer_ledger(
                customer=customer,
                entry_type="PAYMENT",
                credit=data["FONEPAY"],
                reference=f"Fonepay paid on {label}",
            )
