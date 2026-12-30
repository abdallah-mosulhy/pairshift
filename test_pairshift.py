import contextlib
import io
import json
import random
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from pairshift import _counts, _index, audit, main, read_with_literal_keys, summary

HERE = Path(__file__).parent


class PairTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(self.work.cleanup)
        self.a, self.b = [Path(self.work.name) / f"{x}.csv" for x in "ab"]

    def files(self, a, b):
        self.a.write_bytes(a.encode())
        self.b.write_bytes(b.encode())
        return self.a, self.b

    def test_example(self):
        r = audit(
            HERE / "orders.csv",
            HERE / "customers.csv",
            keys=["id", "region"],
            show_keys=True,
        )
        self.assertEqual(
            (r["literal_pairs"], r["inferred_pairs"], r["shared_pairs"]), (1, 5, 1)
        )
        self.assertEqual(r["added_examples"][0]["group_difference"], 4)
        self.assertEqual(r["added_examples"][0]["left_literal"], ("007", "NA"))
        self.assertEqual(r["added_examples"][0]["right_inferred"], [7, None])

    def test_missing_overlaps_identical_and_distinct_tokens(self):
        r = audit(*self.files("k,v\nNA,x\nNULL,y\n,z\n", "k,v\nNA,x\n,n\n"), keys="k")
        self.assertEqual((r["added_pairs"], r["shared_pairs"]), (4, 2))
        self.assertEqual(r["added_examples"][0]["left_record"], 2)

    def test_multiple_right_variants(self):
        r = audit(*self.files("k\n9\n", "k\n9\n09\n"), keys="k")
        self.assertEqual(r["added_examples"][0]["right_record"], 2)

    def test_redaction(self):
        r = audit(*self.files("id\n+12345678\n", "id\n12345678\n"), keys="id")
        self.assertNotIn("12345678", json.dumps(r) + summary(r))
        self.assertEqual(r["added_pairs"], 1)

    def test_literal_repair_matches_baseline(self):
        keys = ["id", "region"]
        a, b = [
            read_with_literal_keys(HERE / name, keys=keys)
            for name in ("orders.csv", "customers.csv")
        ]
        self.assertEqual(a.merge(b, on=keys).customer.tolist(), ["Sam"])
        self.assertEqual(b.region.tolist(), ["NA", "", "EU", "US"])

    def test_literal_repair_keeps_default_payload_handling(self):
        self.files("k,v,c\n007,NA,3\nNA,ok,7\n", "k\n")
        f = read_with_literal_keys(self.a, keys="k")
        self.assertEqual(f.k.tolist(), ["007", "NA"])
        self.assertEqual(f.c.sum(), 10)
        self.assertTrue(pd.isna(f.v[0]))
        self.assertTrue(read_with_literal_keys(self.b, keys="k").empty)

    def test_multiline_and_bom(self):
        r = audit(
            *self.files('\ufeffa;b\n"p;\nq";01\nxx;02\n', 'z;x\n"p;\nq";01\nxx;2\n'),
            keys=["b", "a"],
            right_keys=["x", "z"],
            delimiter=";",
        )
        self.assertEqual(
            (r["shared_pairs"], r["added_examples"][0]["left_record"]), (1, 2)
        )

    def test_header_only(self):
        r = audit(*self.files("k\n", "k\n123\n"), keys="k")
        self.assertEqual(r["inferred_pairs"], 0)

    def test_mixed_numeric_allow_integral(self):
        r = audit(*self.files("k\n01\n2\n", "k\n1.0\n2.0\n"), keys="k")
        self.assertEqual(r["added_pairs"], 2)

    def test_reject_incompatible_or_unsafe_numeric(self):
        for key in ["abc", "9007199254740993"]:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "dtypes"):
                audit(*self.files("k\n" + key + "\n", "k\n1.0\n"), keys="k")

    def test_identical_text_with_duplicates(self):
        r = audit(*self.files("k\nج\nج\n", "k\nج\nج\nج\n"), keys="k")
        self.assertEqual(r["inferred_pairs"], 6)
        self.assertEqual(r["added_pairs"] + r["lost_pairs"], 0)

    def test_metadata_errors(self):
        for args in [
            {"keys": []},
            {"keys": ["a", "a"]},
            {"keys": "a", "right_keys": []},
            {"keys": "a", "delimiter": "||"},
            {"keys": "a", "limit": -1},
        ]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                audit(self.a, self.b, **args)

    def test_malformed_inputs(self):
        for csv in ["", "id,id\n1,2", "id,x\n1", "id\n1\n\n2", "z\n1", "id\n1\0"]:
            with self.subTest(csv=csv), self.assertRaises(ValueError):
                audit(*self.files(csv, "id\n1"), keys="id")

    def test_cli(self):
        args = [str(p) for p in self.files("id\n01\n", "id\n1\n")] + [
            "--on",
            "id",
            "--json",
            "--check",
        ]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(args), 1)
        self.assertEqual(json.loads(out.getvalue())["added_pairs"], 1)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main([*args, "--limit", "-1"]), 2)
        self.files("id\n1\n", "id\n1\n")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(args), 0)

    def test_large_product(self):
        r = audit(
            *self.files("id\n" + "001\n" * 20000, "id\n" + "1\n" * 30000),
            keys="id",
            limit=0,
        )
        self.assertEqual(r["added_pairs"], 600_000_000)
        self.assertFalse(r["added_examples"])

    def test_same_totals_can_hide_different_pairs(self):
        a, b = ["A", "B"], ["A", "C"]
        x, y = [1, 2], [2, 3]
        for p, q, r, s in [(a, x, b, y), (x, a, y, b)]:
            count, shared, examples = _counts(_index(p, q), _index(r, s), 1)
            self.assertEqual((count, shared, len(examples)), (1, 0, 1))

    def test_randomized_against_actual_pandas_merge(self):
        rng = random.Random(625)

        def table():
            return "id,z\n1,ZZ\nNA,AA\n" + "".join(
                rng.choice(["001", "1", "2", "NA", "+1", "1.0", "NULL", ""])
                + ","
                + rng.choice(["AA", "ZZ", "NA", "", "NULL"])
                + "\n"
                for _ in range(12)
            )

        def links(**opts):
            frames = [
                pd.read_csv(path, low_memory=False, **opts).assign(
                    **{side: range(1, 15)}
                )
                for path, side in [(self.a, "L"), (self.b, "R")]
            ]
            merged = frames[0].merge(frames[1], on=["id", "z"], how="inner")
            return set(zip(merged.L, merged.R))

        for _ in range(70):
            self.files(table(), table())
            r = audit(self.a, self.b, keys=["id", "z"], limit=500)
            literal, parsed = links(dtype=str, keep_default_na=False), links()
            self.assertEqual(r["shared_pairs"], len(literal & parsed))
            for kind, expected in [
                ("added", parsed - literal),
                ("lost", literal - parsed),
            ]:
                examples = r[kind + "_examples"]
                self.assertEqual(r[kind + "_pairs"], len(expected))
                self.assertEqual(
                    sum(w["group_difference"] for w in examples), len(expected)
                )
                for w in examples:
                    self.assertIn((w["left_record"], w["right_record"]), expected)


if __name__ == "__main__":
    unittest.main()
