"""Makes text from outside safe to draw: from the model, from a tool, or pasted."""

import re

# Everything that Python counts as the end of a line. Markdown does not know all of them,
# and Textual repeats some of the text when the two do not agree.
LINE_ENDS = re.compile(r"\r\n?|[\v\f\x1c-\x1e\x85\u2028\u2029]")

# What a terminal carries out instead of drawing it. A code that is not complete counts too,
# because the rest of it may still arrive.
CODES = re.compile(
    # ESC [ 31 m: colors, moving the cursor, clearing the screen
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]?"
    # ESC ] text BEL: window titles, links, the clipboard
    r"|(?:\x1b[\]PX^_]|[\x90\x98\x9d-\x9f])[^\n\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)?"
    # ESC and one character
    r"|\x1b[ -/]*[0-~]?"
    # All other control characters but \t and \n, and half an emoji
    r"|[\x00-\x08\x0e-\x1f\x7f-\x9f\ud800-\udfff]"
)


def clean_text(text: str) -> str:
    """Remove escape codes, and end every line with \\n.

    When a text grows, what is already clean stays as it is.
    """
    return CODES.sub("", LINE_ENDS.sub("\n", text))


def clean_line(text: str) -> str:
    """Do what clean_text does, and put everything on one line."""
    return " ".join(clean_text(text).split())
