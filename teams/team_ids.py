"""Team IDs look like CCD27-7F3KQ: "C", the season code, 4 random characters, 1 check character.

The alphabet leaves out 0/O, 1/I/L so IDs survive being read aloud or typed
from a printout. The check character catches single typos and most adjacent
swaps, so an email subject with a mistyped ID doesn't match a different team.
"""

import re
import secrets

ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
BODY_LENGTH = 4
# Season codes are 2 to 6 letters or numbers (core.models.Season.has_valid_code).
PATTERN = re.compile(r"\bC([0-9A-Z]{2,6})-([" + ALPHABET + r"]{5})\b", re.IGNORECASE | re.ASCII)


def check_char(body):
    total = sum((i + 1) * ALPHABET.index(ch) for i, ch in enumerate(body))
    return ALPHABET[total % len(ALPHABET)]


def make_team_id(season_code):
    body = "".join(secrets.choice(ALPHABET) for _ in range(BODY_LENGTH))
    return f"C{season_code.upper()}-{body}{check_char(body)}"


def is_valid(team_id):
    match = PATTERN.fullmatch(team_id.strip().upper())
    if not match:
        return False
    chars = match.group(2)
    return check_char(chars[:-1]) == chars[-1]


def find_in_text(text):
    """All valid Team IDs mentioned in text, normalized to upper case."""
    found = []
    for match in PATTERN.finditer(text or ""):
        candidate = match.group(0).upper()
        if is_valid(candidate) and candidate not in found:
            found.append(candidate)
    return found
