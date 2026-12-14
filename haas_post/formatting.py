"""
formatting.py - turn Python numbers and text into classic-Haas G-code words.

WHAT THIS FILE DOES
    Small, pure functions that format the pieces of a G-code line:
    coordinates ("X1.25"), program numbers ("O1001") and comments
    ("(FACE TOP)"). Nothing here knows about toolpaths or machines.

WHERE IT FITS
    haas_post/
        formatting.py   <- you are here (lowest level, no dependencies)
        machine.py      the VF-3's travel limits
        writer.py       builds a whole program using these functions

READ BEFORE THIS
    Nothing. This is the first file in LEARNING.md's reading order.

NEW CONCEPTS IN THIS FILE
    * Module docstring: the triple-quoted text you are reading now. Python
      keeps it at runtime as haas_post.formatting.__doc__.
      https://docs.python.org/3/tutorial/controlflow.html#documentation-strings
    * f-strings: f"{value:.4f}" formats a number to 4 decimal places.
      https://docs.python.org/3/tutorial/inputoutput.html#formatted-string-literals
    * Raising exceptions: `raise ValueError(...)` stops the program with a
      clear message instead of quietly writing bad G-code.
      https://docs.python.org/3/tutorial/errors.html#raising-exceptions
"""

# Inch mode on a Haas resolves to 0.0001 in, so 4 decimal places is the
# finest position the control can actually use. More digits would only cost
# program memory, which is scarce on the classic control.
INCH_DECIMALS = 4


def format_number(value, decimals=INCH_DECIMALS):
    """
    Format a number the way a classic Haas control wants to read it.

    Rules, and why each one exists:
      1. Always keep the decimal point. On Fanuc-style controls, Haas
         included, a value with NO decimal point is read in the smallest
         unit (0.0001 in). "X1" means X0.0001, not X1.0. A missing decimal
         point is a classic way to crash a machine, so we never omit it.
      2. Drop trailing zeros ("1.5000" -> "1.5") and the leading zero
         ("0.25" -> ".25"). The control reads them the same, and every
         character saved is program memory we get back.
      3. Never print "-0." When a tiny negative number rounds to zero we
         print "0." so the output is identical run to run.

    Inputs:
        value    -- the number, in program units (inches for this post).
        decimals -- how many decimal places to round to (default 4).
    Output:
        A string such as "1.25", "2.", "-.5" or "0.".

    Worked example:
        >>> format_number(1.5)
        '1.5'
        >>> format_number(2)
        '2.'
        >>> format_number(-0.25)
        '-.25'
        >>> format_number(0.00001)
        '0.'
        >>> format_number(12.34567)
        '12.3457'
    """
    text = f"{value:.{decimals}f}"  # e.g. 1.5 -> "1.5000"
    text = text.rstrip("0")  # "1.5000" -> "1.5", "2.0000" -> "2."

    # Rounding can leave "-0." for values like -0.00001. Zero has no sign.
    if text in ("-0.", "0."):
        return "0."

    # Drop the leading zero: "0.25" -> ".25", "-0.25" -> "-.25".
    if text.startswith("0."):
        text = text[1:]
    elif text.startswith("-0."):
        text = "-" + text[2:]
    return text


def format_program_number(number):
    """
    Format the program number line, e.g. "O1001".

    The classic Haas control names programs with the letter O and up to
    four digits (O0001 to O9999). We always print four digits so programs
    sort neatly in the control's list and match William's existing files.

    Inputs:
        number -- an integer from 1 to 9999.
    Output:
        A string such as "O1001" or "O0042".

    Worked example:
        >>> format_program_number(1001)
        'O1001'
        >>> format_program_number(42)
        'O0042'
    """
    # isinstance() checks the type. A float like 1001.0 is rejected on
    # purpose: a program number is a label, not a measurement.
    if not isinstance(number, int) or not 1 <= number <= 9999:
        raise ValueError(
            f"Program number must be a whole number from 1 to 9999, got {number!r}"
        )
    return f"O{number:04d}"  # :04d means "integer, padded to 4 digits with zeros"


def clean_comment(text):
    """
    Make text safe to put inside a G-code comment "( ... )".

    A Haas comment ends at the first ")", so a stray parenthesis inside the
    text would end the comment early and the rest would be read as code.
    We swap parentheses for square brackets and upper-case everything
    (the classic control displays comments in upper case anyway).

    Inputs:
        text -- any string, e.g. a tool description.
    Output:
        The same text, upper case, with ( and ) replaced by [ and ].

    Worked example:
        >>> clean_comment("1/2 flat endmill (3 flute)")
        '1/2 FLAT ENDMILL [3 FLUTE]'
    """
    return text.replace("(", "[").replace(")", "]").upper().strip()
