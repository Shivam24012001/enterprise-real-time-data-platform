"""Fake but format-valid Indian PII for the lending simulator.

Every value carries a marker that real IDs do not use, so no generated value
can belong to a real person:

    PAN      ZZZZ + letter + 4 digits + letter  (4th letter Z is not a PAN holder type)
    Aadhaar  0 + 11 digits                      (real Aadhaar numbers start with 2-9)
    Phone    5 + 9 digits                       (Indian mobile numbers start with 6-9)
"""

import random
import re
import string
from collections.abc import Callable

PAN_PATTERN = re.compile(r"[A-Z]{5}[0-9]{4}[A-Z]")
AADHAAR_PATTERN = re.compile(r"[0-9]{12}")
PHONE_PATTERN = re.compile(r"[0-9]{10}")

FAKE_PAN_PREFIX = "ZZZZ"
FAKE_AADHAAR_PREFIX = "0"
FAKE_PHONE_PREFIX = "5"


class FakePII:
    """Seeded generator of fake PAN, Aadhaar-style and phone values.

    The same seed always gives the same sequence. Values never repeat within
    one generator.
    """

    def __init__(self, seed: int) -> None:
        self._rng = random.Random(seed)
        self._seen: set[str] = set()

    def _unique(self, make: Callable[[], str]) -> str:
        """Call make() until it returns a value not seen before, then remember it."""
        value = make()
        while value in self._seen:
            value = make()
        self._seen.add(value)
        return value

    def pan(self) -> str:
        """Return a unique fake PAN like ZZZZE9326Z."""

        def make() -> str:
            letter = self._rng.choice(string.ascii_uppercase)
            number = self._rng.randint(1, 9999)
            last_letter = self._rng.choice(string.ascii_uppercase)

            return FAKE_PAN_PREFIX + letter + f"{number:04d}" + last_letter

        return self._unique(make)

    def aadhaar(self) -> str:
        """Return a unique fake 12-digit Aadhaar-style number starting with 0."""

        def make() -> str:
            number = self._rng.randint(1, 99999999999)
            return FAKE_AADHAAR_PREFIX + f"{number:011d}"

        return self._unique(make)

    def phone(self) -> str:
        """Return a unique fake 10-digit phone number starting with 5."""

        def make() -> str:
            number = self._rng.randint(1, 999999999)
            return FAKE_PHONE_PREFIX + f"{number:09d}"

        return self._unique(make)
