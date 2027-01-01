# Pairshift · Pandas CSV join key diagnostics

[العربية](README_AR.md) · [Try the two example CSVs](#try-it) · [Preserve IDs in Python](#keep-id-columns-literal)

[**Try the browser example ↗**](https://abdallah-mosulhy.github.io/kitfold-html/examples.html#pairshift) · [Downloads](https://github.com/abdallah-mosulhy/pairshift/releases/latest) · No sign-in

[![0012 and 12 → Infer both as numbers → New join match](walkthrough.gif)](https://abdallah-mosulhy.github.io/kitfold-html/examples.html#pairshift)

**Which rows would pandas join only because it converted your IDs?** Pairshift compares two ways of reading the same CSV files. It counts changed record pairs and points you to examples, without generating the joined table.

In the example, one order has an exact customer match. Pandas finds **five**. The first two orders and first two customers become indistinguishable on both key columns.

| Orders · id, region | Customers · id, region | Equal as text? | Equal after inference? |
| --- | --- | --- | --- |
| `007`, `NA` | `7`, `NA` | No | Yes |
| `007`, `NA` | `007`, empty field | No | Yes |
| `7`, `NULL` | `7`, `NA` | No | Yes |
| `7`, `NULL` | `007`, empty field | No | Yes |
| `008`, `EU` | `008`, `EU` | Yes | Yes |

The [pandas CSV reader](https://pandas.pydata.org/docs/reference/api/pandas.read_csv.html) can interpret several strings as missing values. A [pandas merge](https://pandas.pydata.org/docs/reference/api/pandas.merge.html) matches missing keys on both sides. Whether a change is appropriate depends on what your IDs mean.

## Try it

Python 3.10+ with pandas 2.2–3.x. Use a virtual environment. If you already have pandas, you can run the script directly in the checkout.

```sh
git clone https://github.com/abdallah-mosulhy/pairshift.git
cd pairshift
python -m pip install .
pairshift orders.csv customers.csv --on id --on region --show-keys
```

```text
Pairshift  |  pandas 3.1.2  |  4 x 4 records
Key types   int64, str  /  int64, str
Literal pairs     1
Inferred pairs    5
Shared 1    Added 4    Lost 0
  added group of 4  |  left #1 x right #1
    left  ["007", "NA"] -> [7, null]
    right ["7", "NA"] -> [7, null]
If keys are literal IDs, use pairshift.read_with_literal_keys on both inputs.
```

Reports omit key values by default. Use `--show-keys` only where the values may be displayed. Record numbers start at 1 after the header. A quoted multiline field belongs to one record. Each example is one changed pair from a group, with the number of changed pairs in that group. Use `--limit 0` for counts only.

### Use in a pipeline

```sh
pairshift orders.csv customers.csv --on id --on region --check --json
pairshift sales.csv stores.csv --on location_id --right-on store_id --delimiter ";"
```

Repeat `--on` for composite keys. When names differ, repeat `--right-on` in corresponding order. Exit codes are 0 for a completed audit, 1 for changed pairs with `--check`, and 2 for a rejected input or usage error. No network access, uploads or modifications to your CSVs.

## Keep ID columns literal

If the literal match is correct for your data, keep the exact field contents in the key columns while leaving pandas to infer amounts, dates stored as numbers and other ordinary fields as usual.

```python
from pairshift import audit, read_with_literal_keys

keys = ["id", "region"]
report = audit("orders.csv", "customers.csv", keys=keys)
print(report["added_pairs"])  # 4

orders = read_with_literal_keys("orders.csv", keys=keys)
customers = read_with_literal_keys("customers.csv", keys=keys)
joined = orders.merge(customers, on=keys, validate="many_to_one")
print(joined["customer"].tolist())  # ['Sam']
```

The helper returns a new DataFrame. Empty fields remain empty strings, so two empty fields still match. Filter missing identifiers first if that would be incorrect. If every column should be text, pandas also offers `pd.read_csv(path, dtype=str, keep_default_na=False)`.

## How it counts

Pairshift reads a local snapshot with Python's CSV parser for exact fields and the installed pandas C engine for inferred keys (`low_memory=False`, `skip_blank_lines=False`). It models inner equality joins, counting each pair of input record numbers once.

1. For each literal key, multiply its left and right frequencies and sum. Repeat for inferred keys, treating missing values at the same position as equal.
2. Repeat with the combined literal and inferred key. That counts the pairs shared by both joins.
3. Subtract the shared count from each total to find lost and added pairs. Show examples from the largest changed groups first.

Inputs and key groups must fit in memory. A group with 20,000 left rows and 30,000 right rows contributes 600 million pairs using one multiplication. The audit does not allocate those rows.

### Boundaries

- Use rectangular UTF-8 CSVs with a unique, nonempty header, standard double quoting and one ASCII delimiter. A UTF-8 BOM is accepted. Blank records, NULs, missing columns, and fields above Python's CSV field limit are rejected.
- Matching inferred dtypes are supported, plus ordinary integer/float mixes with integers within ±2⁵³. Other mixed dtypes are rejected for review. Empty inputs with headers give zero matches.
- This models key equality under the stated import settings. Custom converters, chunked inference, other parser engines, SQL null behavior and engine-specific merge bugs are outside scope. A zero difference does not establish uniqueness or enforce a business relationship. Use pandas `validate=` as a separate check.

## Development

Run `python -m unittest`. Tests compare record identities against real pandas merges on 70 seeded pairs of small tables. They also exercise the 600-million-pair case, redaction, alternate key names, quoted newlines and literal-key loading.

[MIT license](LICENSE)

## Related tools

- [CSV Witness](https://github.com/abdallah-mosulhy/duckdb-csv-witness) — See which records DuckDB skipped and which values changed.
- [Parquet Heads](https://github.com/abdallah-mosulhy/parquet-heads) — See which columns disappear when the first input file changes.
