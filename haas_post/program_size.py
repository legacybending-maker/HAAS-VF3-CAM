"""
program_size.py - measure a program, and squeeze out the spaces.

WHAT THIS FILE DOES
    Two small tools for the classic control's limited program memory:

      * size_report(text) counts what a program costs: characters
        (bytes) and lines, plus the bytes it takes over RS-232, where
        every line ends in two characters (carriage return + line feed).
      * compact_program(text) removes the spaces between words, outside
        comments: "G1 X1.5 Y2. F30." becomes "G1X1.5Y2.F30.". The control
        reads the letter as the start of each word, so the spaces are
        only there for people. On arc-heavy or modal programs they are
        about 5 to 10% of the file (one space in "X.1234 Y.5678").

    Decimal trimming (no trailing zeros, no leading zero, 4 decimals at
    most) is already done for every number by formatting.format_number,
    so it is not repeated here.

WHERE IT FITS
    Runs on finished program text, after writer.py's finish(). Nothing in
    the post calls it automatically: compact output is harder for people
    to read, so it is a choice for programs that would not fit otherwise.
    tests/test_program_size.py uses size_report() to prove arc fitting
    really shrinks programs.

READ BEFORE THIS
    formatting.py (how numbers are already trimmed), writer.py.

NEW CONCEPTS IN THIS FILE
    * Iterating over a string character by character, with a flag that
      remembers whether we are inside a comment (a tiny "state machine").
      https://docs.python.org/3/tutorial/introduction.html#text
    * str.encode(): turns text into bytes, which is what memory holds.
      https://docs.python.org/3/library/stdtypes.html#str.encode
"""


def compact_program(text):
    """
    Remove spaces between G-code words, keeping comments as written.

    WHY THIS IS SAFE, AND WHY IT IS OPTIONAL
        Haas (like Fanuc) reads a block as letter-number pairs; a space is
        ignored, so "G1X1.Y2." means the same as "G1 X1. Y2.". Every
        decimal point stays exactly where it was. But a block
        without spaces is harder for the operator to read on the screen,
        and we have not yet run one on our VF-3, so the post keeps spaces
        unless asked. William: please confirm a compact file runs.

    Inputs:
        text -- a whole program, lines separated by "\\n".
    Output:
        The same program with every space outside "( ... )" removed.

    Worked example:
        >>> compact_program("G0 G54 X1. Y2. (TOOL 1 IN)\\nG1 Z-.1 F30.\\n")
        'G0G54X1.Y2.(TOOL 1 IN)\\nG1Z-.1F30.\\n'
    """
    out = []
    in_comment = False
    for char in text:
        if char == "(":
            in_comment = True
        elif char == ")":
            in_comment = False
        elif char == "\n":
            in_comment = False  # a comment never runs past the end of its line
        if char == " " and not in_comment:
            continue
        out.append(char)
    return "".join(out)


def size_report(text):
    """
    How much memory and transfer a program takes.

    Inputs:
        text -- a whole program, lines separated by "\\n".
    Output:
        A dict:
            "lines"       -- number of lines (blocks, plus % and comments).
            "bytes"       -- characters stored, with one-byte line ends.
            "rs232_bytes" -- characters sent over RS-232, where each line
                             ends in CR LF (two bytes). Drip-feeding time
                             is roughly this divided by (baud rate / 10).

    Worked example:
        >>> size_report("%\\nO0001\\nM30\\n%\\n")
        {'lines': 4, 'bytes': 14, 'rs232_bytes': 18}
    """
    lines = text.splitlines()
    size = len(text.encode("ascii"))
    return {"lines": len(lines), "bytes": size, "rs232_bytes": size + len(lines)}
