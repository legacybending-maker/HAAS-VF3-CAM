"""
test_formatting.py - checks the number and text rules in haas_post/formatting.py.

WHAT THIS FILE DOES
    Each test_ function feeds a known input to one formatting function and
    asserts the exact text that must come out. If someone "simplifies"
    format_number and drops the trailing decimal point, these fail at once.

WHERE IT FITS
    tests/ holds all automated checks. Run them from the top folder with:
        python -m pytest

READ BEFORE THIS
    haas_post/formatting.py.

NEW CONCEPTS IN THIS FILE
    * pytest: finds every function whose name starts with test_ and runs it.
      A plain `assert` that turns out False marks the test as failed.
      https://docs.pytest.org/en/stable/getting-started.html
    * @pytest.mark.parametrize: run one test with many inputs, listed as a
      table, instead of copying the test once per case.
      https://docs.pytest.org/en/stable/how-to/parametrize.html
    * pytest.raises: passes only if the code inside raises that error.
      https://docs.pytest.org/en/stable/how-to/assert.html#assertions-about-expected-exceptions
"""

import pytest

from haas_post.formatting import clean_comment, format_number, format_program_number


@pytest.mark.parametrize(
    "value, expected",
    [
        (1.5, "1.5"),  # trailing zeros dropped
        (2, "2."),  # whole numbers KEEP the decimal point (X2 would mean X.0002)
        (0, "0."),
        (0.25, ".25"),  # leading zero dropped to save memory
        (-0.25, "-.25"),
        (-0.00001, "0."),  # rounds to zero: no "-0."
        (12.34567, "12.3457"),  # rounded to the control's 0.0001 in
        (-40.0, "-40."),
    ],
)
def test_format_number(value, expected):
    assert format_number(value) == expected


def test_every_number_has_a_decimal_point():
    # The single most important rule: check it across a sweep of values.
    for tenths in range(-100, 101):
        assert "." in format_number(tenths / 10)


def test_program_number_is_four_digits():
    assert format_program_number(1001) == "O1001"
    assert format_program_number(7) == "O0007"


@pytest.mark.parametrize("bad", [0, 10000, -1, 1001.0, "1001"])
def test_program_number_out_of_range_is_refused(bad):
    with pytest.raises(ValueError):
        format_program_number(bad)


def test_comment_parentheses_cannot_end_the_comment_early():
    assert clean_comment("drill (spot) 90deg") == "DRILL [SPOT] 90DEG"
