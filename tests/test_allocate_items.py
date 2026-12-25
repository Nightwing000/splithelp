from decimal import Decimal

import pytest

from splitting import LineItem, allocate_items

# The Kried bill: 1 Ishan, 2 Arnav, 3 Abhi, 4 Priya, 5 Ameya (vegetarian).
EVERYONE = [1, 2, 3, 4, 5]
KRIED_ITEMS = [
    LineItem(Decimal("210.00"), [1]),  # Nice Guy
    LineItem(Decimal("230.00"), [2]),  # Player
    LineItem(Decimal("230.00"), [3]),  # Player
    LineItem(Decimal("260.00"), [4]),  # Hot Gochujang
    LineItem(Decimal("250.00"), [5]),  # Guntur Kaaram
    LineItem(Decimal("200.00"), [1, 2, 3, 4]),  # Player strips, not Ameya
    LineItem(Decimal("120.00"), EVERYONE),  # Classic salted fries
    LineItem(Decimal("130.00"), EVERYONE),  # Player fries
    LineItem(Decimal("60.00"), EVERYONE),  # 2 comeback dips
]


def test_kried_bill_without_tax():
    assert allocate_items(KRIED_ITEMS, Decimal("1690.00")) == {
        1: Decimal("322.00"),
        2: Decimal("342.00"),
        3: Decimal("342.00"),
        4: Decimal("372.00"),
        5: Decimal("312.00"),
    }


def test_kried_bill_with_5_percent_gst_scales_every_share():
    assert allocate_items(KRIED_ITEMS, Decimal("1774.50")) == {
        1: Decimal("338.10"),
        2: Decimal("359.10"),
        3: Decimal("359.10"),
        4: Decimal("390.60"),
        5: Decimal("327.60"),
    }


def test_item_leftover_cent_follows_allocate_equal():
    items = [LineItem(Decimal("100.00"), [1, 2, 3])]

    assert allocate_items(items, Decimal("100.00")) == {
        1: Decimal("33.34"),
        2: Decimal("33.33"),
        3: Decimal("33.33"),
    }


def test_scaling_leftover_cent_goes_to_largest_remainder():
    # Exact shares are 10.333... and 20.666...; flooring gives 30.99, and
    # the missing cent goes to user 2, whose dropped fraction is larger.
    items = [LineItem(Decimal("10.00"), [1]), LineItem(Decimal("20.00"), [2])]

    assert allocate_items(items, Decimal("31.00")) == {
        1: Decimal("10.33"),
        2: Decimal("20.67"),
    }


def test_equal_remainders_give_the_cent_to_lowest_user_id():
    items = [LineItem(Decimal("10.00"), [2]), LineItem(Decimal("10.00"), [1])]

    assert allocate_items(items, Decimal("20.01")) == {
        1: Decimal("10.01"),
        2: Decimal("10.00"),
    }


def test_discount_shrinks_shares_proportionally():
    # 10% off a 40.00 bill.
    items = [LineItem(Decimal("10.00"), [1]), LineItem(Decimal("30.00"), [2])]

    assert allocate_items(items, Decimal("36.00")) == {
        1: Decimal("9.00"),
        2: Decimal("27.00"),
    }


def test_item_order_does_not_change_shares():
    assert allocate_items(list(reversed(KRIED_ITEMS)), Decimal("1774.50")) == (
        allocate_items(KRIED_ITEMS, Decimal("1774.50"))
    )


def test_shares_always_have_two_decimal_places():
    shares = allocate_items([LineItem(Decimal("99"), [1, 2, 3])], Decimal("99"))

    assert all(str(share) == "33.00" for share in shares.values())


@pytest.mark.parametrize(
    "total", ["0.01", "1.00", "1689.99", "1690.00", "1774.50", "1859.00", "2000.03"]
)
def test_shares_always_sum_to_total(total):
    # The database trigger rejects any expense where this does not hold.
    total = Decimal(total)

    assert sum(allocate_items(KRIED_ITEMS, total).values()) == total


def test_rejects_float_total():
    with pytest.raises(TypeError, match="Decimal"):
        allocate_items(KRIED_ITEMS, 1690.0)


def test_rejects_float_price():
    with pytest.raises(TypeError, match="Decimal"):
        allocate_items([LineItem(210.0, [1])], Decimal("210.00"))


@pytest.mark.parametrize(
    ("items", "total", "message"),
    [
        ([], Decimal("10.00"), "at least one item"),
        ([LineItem(Decimal("10.00"), [])], Decimal("10.00"), "empty"),
        ([LineItem(Decimal("10.00"), [1, 1])], Decimal("10.00"), "duplicates"),
        ([LineItem(Decimal("0.00"), [1])], Decimal("10.00"), "greater than zero"),
        ([LineItem(Decimal("10.00"), [1])], Decimal("0.00"), "greater than zero"),
        ([LineItem(Decimal("10.00"), [1])], Decimal("-1.00"), "greater than zero"),
        ([LineItem(Decimal("10.00"), [1])], Decimal("10.005"), "two decimal places"),
        ([LineItem(Decimal("10.005"), [1])], Decimal("10.00"), "two decimal places"),
    ],
)
def test_rejects_invalid_input(items, total, message):
    with pytest.raises(ValueError, match=message):
        allocate_items(items, total)
