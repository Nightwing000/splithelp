from dataclasses import dataclass
from decimal import Decimal

CENTS = Decimal("0.01")


@dataclass(frozen=True)
class LineItem:
    price: Decimal
    user_ids: list[int]


def allocate_equal(total: Decimal, user_ids: list[int]) -> dict[int, Decimal]:
    """Split ``total`` equally, giving leftover cents to the lowest user ids.

    Shares always sum exactly to ``total``, so the expense passes the
    database balance trigger. 100.00 / 3 gives 33.34, 33.33, 33.33.
    """
    # A float would fail later with a confusing AttributeError, and
    # int(0.29 * 100) == 28 silently loses a cent.
    if not isinstance(total, Decimal):
        raise TypeError("total must be a Decimal")
    if not user_ids:
        raise ValueError("user_ids must not be empty")
    if len(user_ids) != len(set(user_ids)):
        raise ValueError("user_ids must not contain duplicates")
    if total <= 0:
        raise ValueError("total must be greater than zero")
    if total != total.quantize(CENTS):
        raise ValueError("total must have at most two decimal places")

    # Whole cents make the leftover an exact integer, not a rounding guess.
    cents = int(total * 100)
    base, leftover = divmod(cents, len(user_ids))

    # Sorted so the same expense always stores the same shares,
    # whatever order the ids arrive in.
    return {
        user_id: (Decimal(base + (index < leftover)) / 100).quantize(CENTS)
        for index, user_id in enumerate(sorted(user_ids))
    }


def allocate_items(items: list[LineItem], total: Decimal) -> dict[int, Decimal]:
    """Split each item among its sharers, then scale subtotals to ``total``.

    ``total`` is what was actually paid, so tax, tips and discounts are
    spread in proportion. Leftover cents go to the largest remainders, ties
    to the lowest user id, so shares always sum exactly to ``total``.
    """
    # 1. Validate input
    if not items:
        raise ValueError("items must contain at least one item")

    if not isinstance(total, Decimal):
        raise TypeError("total must be a Decimal")

    if total <= 0:
        raise ValueError("total must be greater than zero")

    if total != total.quantize(CENTS):
        raise ValueError("total must have at most two decimal places")

    # 2. Calculate each person's subtotal
    subtotals: dict[int, Decimal] = {}

    for item in items:
        shares = allocate_equal(item.price, item.user_ids)

        for user_id, share in shares.items():
            subtotals[user_id] = (
                subtotals.get(user_id, Decimal("0")) + share
            )

    # 3. Convert everything into integer cents
    subtotal_cents = {
        user_id: int(subtotal * 100)
        for user_id, subtotal in subtotals.items()
    }

    total_cents = int(total * 100)
    combined_subtotal_cents = sum(subtotal_cents.values())

    # 4. Proportionally scale each person's share
    allocations = {}
    remainders = {}

    for user_id, person_cents in subtotal_cents.items():
        whole_cents, remainder = divmod(
            person_cents * total_cents,
            combined_subtotal_cents
        )

        allocations[user_id] = whole_cents
        remainders[user_id] = remainder

    # 5. Distribute leftover cents
    leftover = total_cents - sum(allocations.values())

    ranked_users = sorted(
        remainders,
        key=lambda user_id: (-remainders[user_id], user_id)
    )

    for user_id in ranked_users[:leftover]:
        allocations[user_id] += 1

    # 6. Convert back to Decimal
    return {
        user_id: (Decimal(cents) / 100).quantize(CENTS)
        for user_id, cents in allocations.items()
    }
