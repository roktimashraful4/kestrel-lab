"""Short codes for Kestrel's links (Chapter 13).

Strategy: a counter in the database, reserved in blocks of 1,000 per server, scrambled so that
consecutive numbers give unrelated-looking codes, then written in base62 with 7 characters.
"""
import threading

ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
LENGTH = 7
SPACE = 62 ** LENGTH                 # about 3.5 trillion codes
MULT = 2_176_477_521_739             # secret multiplier; shares no factor with 62**7 (odd, not a multiple of 31)
MULT_INV = pow(MULT, -1, SPACE)      # lets us turn a code back into its number
BLOCK = 1000


def encode(n: int) -> str:
    """Write n in base62, padded to 7 characters."""
    if not 0 <= n < SPACE:
        raise ValueError("number out of range")
    chars = []
    for _ in range(LENGTH):
        n, r = divmod(n, 62)
        chars.append(ALPHABET[r])
    return "".join(reversed(chars))


def decode(code: str) -> int:
    n = 0
    for ch in code:
        n = n * 62 + ALPHABET.index(ch)
    return n


def scramble(n: int) -> int:
    return (n * MULT) % SPACE


def unscramble(m: int) -> int:
    return (m * MULT_INV) % SPACE


class Allocator:
    """Hands out numbers from a block reserved in the database; reserves the next block at 80%."""

    def __init__(self, reserve_block):
        self._reserve = reserve_block   # function returning the first number of a new block
        self._lock = threading.Lock()
        self._next = self._end = 0
        self._spare = None

    def next_code(self) -> str:
        with self._lock:
            if self._next >= self._end:
                start = self._spare if self._spare is not None else self._reserve()
                self._spare = None
                self._next, self._end = start, start + BLOCK
            n = self._next
            self._next += 1
            if self._spare is None and self._end - self._next < BLOCK // 5:
                try:
                    self._spare = self._reserve()   # reserve early, so a short database outage is covered
                except Exception:
                    pass
        return encode(scramble(n))


if __name__ == "__main__":
    assert encode(125) == "0000021"
    assert decode("100") == 3844
    for i in range(1000, 1005):
        c = encode(scramble(i))
        assert unscramble(decode(c)) == i
        print(i, c)
