"""EIP-3860 initcode metering simulator (pure Python, no dependencies).

Shanghai introduced EIP-3860 to bound contract-creation initcode:

* initcode longer than ``MAX_INITCODE_SIZE`` (49,152 bytes, i.e. twice the
  EIP-170 deployed-code limit of 24,576 bytes) is rejected, for both
  creation transactions and the CREATE / CREATE2 opcodes;
* creation pays ``INITCODE_WORD_COST`` (2 gas) per 32-byte word of
  initcode, rounded up, on top of the usual intrinsic / opcode costs.

This module models those rules plus the surrounding intrinsic-gas math so
the effect of the cap and the word charge can be explored numerically.

Run the doctests with::

    python3 -m doctest eip3860.py -v

or just ``python3 eip3860.py`` for a small demo (doctests run first).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

__all__ = [
    "MAX_INITCODE_SIZE",
    "MAX_CODE_SIZE",
    "INITCODE_WORD_COST",
    "WORD_SIZE",
    "TX_BASE_GAS",
    "TX_CREATE_GAS",
    "CREATE_OPCODE_GAS",
    "CALLDATA_ZERO_GAS",
    "CALLDATA_NONZERO_GAS",
    "InitcodeTooLarge",
    "words_for",
    "initcode_gas",
    "is_valid_initcode_size",
    "check_initcode",
    "calldata_gas",
    "creation_tx_intrinsic_gas",
    "create_opcode_gas",
    "max_initcode_for_gas",
    "headroom_bytes",
    "overshoot_bytes",
    "CreationQuote",
    "quote_creation_tx",
]

# --- EIP-3860 / surrounding constants -------------------------------------

MAX_CODE_SIZE = 24_576            # EIP-170 deployed bytecode limit
MAX_INITCODE_SIZE = 2 * MAX_CODE_SIZE   # 49_152, EIP-3860
INITCODE_WORD_COST = 2            # gas per 32-byte word of initcode
WORD_SIZE = 32

TX_BASE_GAS = 21_000              # intrinsic gas of every transaction
TX_CREATE_GAS = 32_000            # extra intrinsic gas, creation txs
CREATE_OPCODE_GAS = 32_000        # CREATE / CREATE2 base cost
CALLDATA_ZERO_GAS = 4             # per zero byte (EIP-2028)
CALLDATA_NONZERO_GAS = 16         # per non-zero byte (EIP-2028)


class InitcodeTooLarge(ValueError):
    """Raised when initcode exceeds the EIP-3860 size limit."""


def _check_size(size: int) -> int:
    if not isinstance(size, int) or isinstance(size, bool):
        raise TypeError("size must be an int")
    if size < 0:
        raise ValueError("size must be non-negative")
    return size


# --- Core EIP-3860 rules ----------------------------------------------------

def words_for(size: int) -> int:
    """Number of 32-byte words needed to hold ``size`` bytes (rounded up).

    >>> words_for(0)
    0
    >>> words_for(1)
    1
    >>> words_for(32)
    1
    >>> words_for(33)
    2
    >>> words_for(MAX_INITCODE_SIZE)
    1536
    """
    _check_size(size)
    return (size + WORD_SIZE - 1) // WORD_SIZE


def initcode_gas(size: int) -> int:
    """EIP-3860 word charge for ``size`` bytes of initcode: 2 gas/word.

    >>> initcode_gas(0)
    0
    >>> initcode_gas(1)
    2
    >>> initcode_gas(32)
    2
    >>> initcode_gas(33)
    4
    >>> initcode_gas(MAX_INITCODE_SIZE)
    3072
    """
    return INITCODE_WORD_COST * words_for(size)


def is_valid_initcode_size(size: int) -> bool:
    """True when ``size`` is within the EIP-3860 limit (inclusive).

    >>> is_valid_initcode_size(0)
    True
    >>> is_valid_initcode_size(MAX_INITCODE_SIZE)
    True
    >>> is_valid_initcode_size(MAX_INITCODE_SIZE + 1)
    False
    """
    _check_size(size)
    return size <= MAX_INITCODE_SIZE


def check_initcode(initcode: bytes) -> int:
    """Validate raw initcode and return its EIP-3860 gas charge.

    >>> check_initcode(b"\\x60\\x00")
    2
    >>> check_initcode(bytes(MAX_INITCODE_SIZE))
    3072
    >>> check_initcode(bytes(MAX_INITCODE_SIZE + 1))
    Traceback (most recent call last):
    ...
    InitcodeTooLarge: initcode is 49153 bytes, limit is 49152
    """
    size = len(initcode)
    if size > MAX_INITCODE_SIZE:
        raise InitcodeTooLarge(
            f"initcode is {size} bytes, limit is {MAX_INITCODE_SIZE}"
        )
    return initcode_gas(size)


def headroom_bytes(size: int) -> int:
    """Bytes of initcode room left before the cap (0 when at/over it).

    >>> headroom_bytes(0)
    49152
    >>> headroom_bytes(MAX_INITCODE_SIZE)
    0
    >>> headroom_bytes(MAX_INITCODE_SIZE + 100)
    0
    """
    _check_size(size)
    return max(0, MAX_INITCODE_SIZE - size)


def overshoot_bytes(size: int) -> int:
    """Bytes by which ``size`` exceeds the cap (0 when within it).

    >>> overshoot_bytes(MAX_INITCODE_SIZE)
    0
    >>> overshoot_bytes(MAX_INITCODE_SIZE + 1)
    1
    """
    _check_size(size)
    return max(0, size - MAX_INITCODE_SIZE)


# --- Intrinsic-gas context --------------------------------------------------

def calldata_gas(data: bytes) -> int:
    """EIP-2028 calldata cost: 4 gas per zero byte, 16 per non-zero byte.

    For a creation transaction the initcode *is* the calldata, so this is
    charged in addition to the EIP-3860 word charge.

    >>> calldata_gas(b"")
    0
    >>> calldata_gas(b"\\x00\\x00")
    8
    >>> calldata_gas(b"\\x60\\x00\\x60")
    36
    """
    return sum(
        CALLDATA_ZERO_GAS if byte == 0 else CALLDATA_NONZERO_GAS
        for byte in data
    )


def creation_tx_intrinsic_gas(initcode: bytes) -> int:
    """Intrinsic gas of a contract-creation transaction.

    21,000 base + 32,000 creation surcharge + calldata cost of the
    initcode + the EIP-3860 word charge.  Oversized initcode is rejected
    before any gas accounting, exactly as clients do.

    >>> creation_tx_intrinsic_gas(b"")
    53000
    >>> creation_tx_intrinsic_gas(b"\\x60\\x00")
    53022
    >>> creation_tx_intrinsic_gas(bytes(MAX_INITCODE_SIZE + 1))
    Traceback (most recent call last):
    ...
    InitcodeTooLarge: initcode is 49153 bytes, limit is 49152
    """
    word_charge = check_initcode(initcode)
    return TX_BASE_GAS + TX_CREATE_GAS + calldata_gas(initcode) + word_charge


def create_opcode_gas(initcode_size: int, *, create2: bool = False) -> int:
    """Base gas of CREATE / CREATE2 including the EIP-3860 word charge.

    CREATE2 additionally hashes the initcode: 6 gas per word (keccak256).
    Memory expansion is not included.  Oversized initcode makes the
    opcode fail, modelled here by raising.

    >>> create_opcode_gas(0)
    32000
    >>> create_opcode_gas(32)
    32002
    >>> create_opcode_gas(32, create2=True)
    32008
    >>> create_opcode_gas(MAX_INITCODE_SIZE + 1)
    Traceback (most recent call last):
    ...
    InitcodeTooLarge: initcode is 49153 bytes, limit is 49152
    """
    _check_size(initcode_size)
    if initcode_size > MAX_INITCODE_SIZE:
        raise InitcodeTooLarge(
            f"initcode is {initcode_size} bytes, limit is {MAX_INITCODE_SIZE}"
        )
    gas = CREATE_OPCODE_GAS + initcode_gas(initcode_size)
    if create2:
        gas += 6 * words_for(initcode_size)
    return gas


def max_initcode_for_gas(gas_budget: int) -> int:
    """Largest initcode (bytes) whose word charge fits ``gas_budget``.

    Capped at the EIP-3860 limit no matter how large the budget is.

    >>> max_initcode_for_gas(0)
    0
    >>> max_initcode_for_gas(1)
    0
    >>> max_initcode_for_gas(2)
    32
    >>> max_initcode_for_gas(3072)
    49152
    >>> max_initcode_for_gas(10**9)
    49152
    """
    if gas_budget < 0:
        raise ValueError("gas_budget must be non-negative")
    affordable_words = gas_budget // INITCODE_WORD_COST
    return min(MAX_INITCODE_SIZE, affordable_words * WORD_SIZE)


# --- A small quote object ---------------------------------------------------

@dataclass(frozen=True)
class CreationQuote:
    """Breakdown of a creation transaction's intrinsic gas."""

    initcode_size: int
    base_gas: int
    create_surcharge: int
    calldata_gas: int
    initcode_word_gas: int

    @property
    def total(self) -> int:
        return (
            self.base_gas
            + self.create_surcharge
            + self.calldata_gas
            + self.initcode_word_gas
        )

    @property
    def word_charge_share(self) -> float:
        """Fraction of intrinsic gas due to the EIP-3860 word charge."""
        return self.initcode_word_gas / self.total if self.total else 0.0


def quote_creation_tx(initcode: bytes) -> CreationQuote:
    """Itemised intrinsic-gas quote for deploying ``initcode``.

    >>> q = quote_creation_tx(b"\\x60\\x00" * 16)  # 32 bytes
    >>> q.initcode_size, q.calldata_gas, q.initcode_word_gas
    (32, 320, 2)
    >>> q.total
    53322
    >>> q.total == creation_tx_intrinsic_gas(b"\\x60\\x00" * 16)
    True
    """
    word_charge = check_initcode(initcode)
    return CreationQuote(
        initcode_size=len(initcode),
        base_gas=TX_BASE_GAS,
        create_surcharge=TX_CREATE_GAS,
        calldata_gas=calldata_gas(initcode),
        initcode_word_gas=word_charge,
    )


def _demo() -> None:
    print("EIP-3860 initcode metering")
    print(f"  max initcode size : {MAX_INITCODE_SIZE:,} bytes "
          f"(2 x EIP-170 limit {MAX_CODE_SIZE:,})")
    print(f"  word charge       : {INITCODE_WORD_COST} gas / {WORD_SIZE} bytes")
    for size in (0, 100, 1_000, 10_000, MAX_CODE_SIZE, MAX_INITCODE_SIZE):
        # Assume mostly non-zero bytes, like real compiler output.
        fake = bytes([0x60]) * size
        q = quote_creation_tx(fake)
        print(
            f"  initcode {size:>6,} B -> word gas {q.initcode_word_gas:>5,}, "
            f"calldata {q.calldata_gas:>7,}, intrinsic total {q.total:>7,} "
            f"(word charge {q.word_charge_share:.2%} of intrinsic)"
        )
    try:
        check_initcode(bytes(MAX_INITCODE_SIZE + 1))
    except InitcodeTooLarge as exc:
        print(f"  oversized initcode rejected: {exc}")
    # Sanity: the cap is exactly two deployed-code limits.
    assert MAX_INITCODE_SIZE == 2 * MAX_CODE_SIZE
    assert math.ceil(MAX_INITCODE_SIZE / WORD_SIZE) == 1536


if __name__ == "__main__":
    import doctest

    results = doctest.testmod()
    print(f"doctests: {results.attempted - results.failed}/{results.attempted} passed")
    if results.failed:
        raise SystemExit(1)
    _demo()
