# eip3860-initcode-sim

A tiny, dependency-free Python simulator of **EIP-3860** (Shanghai): the
initcode size limit and word-metering rules for contract creation.

## What EIP-3860 does

Before Shanghai, initcode size was effectively unbounded, which made
contract creation hard to meter and left a denial-of-service surface
(clients had to hash/copy arbitrarily large initcode for a fixed price).
EIP-3860 adds two rules, applying to both creation transactions and the
`CREATE` / `CREATE2` opcodes:

1. **Size cap** — initcode longer than **49,152 bytes** (twice the EIP-170
   deployed-code limit of 24,576 bytes) is rejected.
2. **Word charge** — creation pays **2 gas per 32-byte word** of initcode,
   rounded up, on top of the usual intrinsic/opcode costs.

## What's in here

`eip3860.py` models the rules and the surrounding intrinsic-gas math:

- `words_for(size)` / `initcode_gas(size)` — word count and the 2-gas/word charge
- `is_valid_initcode_size(size)` / `check_initcode(bytes)` — cap validation
  (`check_initcode` raises `InitcodeTooLarge`)
- `headroom_bytes(size)` / `overshoot_bytes(size)` — distance to the cap
- `calldata_gas(data)` — EIP-2028 pricing (4/16 gas per zero/non-zero byte);
  for a creation tx the initcode *is* the calldata
- `creation_tx_intrinsic_gas(initcode)` — 21,000 base + 32,000 creation
  surcharge + calldata + word charge
- `create_opcode_gas(size, create2=...)` — CREATE/CREATE2 base cost plus the
  word charge (CREATE2 also pays 6 gas/word for the keccak256 hash)
- `max_initcode_for_gas(budget)` — largest initcode a word-charge budget buys,
  capped at 49,152 bytes
- `quote_creation_tx(initcode)` — itemised `CreationQuote` breakdown

## Run it

```bash
python3 eip3860.py            # runs the doctests, then a small demo
python3 -m doctest eip3860.py # doctests only
```

Example output:

```
EIP-3860 initcode metering
  max initcode size : 49,152 bytes (2 x EIP-170 limit 24,576)
  word charge       : 2 gas / 32 bytes
  initcode      0 B -> word gas     0, calldata       0, intrinsic total  53,000 (word charge 0.00% of intrinsic)
  initcode 49,152 B -> word gas 3,072, calldata 786,432, intrinsic total 842,504 (word charge 0.36% of intrinsic)
  oversized initcode rejected: initcode is 49153 bytes, limit is 49152
```

The word charge is deliberately small — the point of EIP-3860 is the cap
(bounding worst-case work), with the per-word fee keeping metering honest.

Pure standard library; no dependencies.
