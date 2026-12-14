"""The evaluation golden sets must be internally consistent and their expected answers
must match the data: every reference SQL / pandas expression is re-run here, so a wrong
"ground truth" fails CI instead of silently skewing the accuracy numbers."""

import json
import math
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
DATASETS = sorted((ROOT / "evaluation" / "datasets").glob("*_golden_set.jsonl"))
CASES = [json.loads(line) for path in DATASETS for line in path.read_text().splitlines() if line.strip()]
SOURCES = {"[Example] Music Database", "[Example] Sales Excel"}
CHECK_TYPES = {"number", "contains_all", "llm_judge", "refusal"}


@pytest.fixture(scope="module")
def db():
    con = sqlite3.connect(f"file:{ROOT / 'data/example_db/Digital-Music-Store.db'}?mode=ro", uri=True)
    yield con
    con.close()


@pytest.fixture(scope="module")
def df():
    return pd.read_excel(ROOT / "data/example_file/Product-Sales-Region.xlsx")


def test_dataset_shape():
    ids = [c["id"] for c in CASES]
    assert len(ids) == len(set(ids)), "duplicate case ids"
    assert len(CASES) >= 50
    for c in CASES:
        assert c["data_source"] in SOURCES, c["id"]
        assert c["check_type"] in CHECK_TYPES, c["id"]
        assert (c["check_type"] == "refusal") == (c["category"] == "should_refuse"), c["id"]
        if c["check_type"] in {"number", "contains_all", "llm_judge"}:
            assert c.get("expected") not in (None, "", []), c["id"]


@pytest.mark.parametrize("case", [c for c in CASES if c.get("reference")], ids=lambda c: c["id"])
def test_expected_matches_reference(case, db, df):
    (kind, code), = case["reference"].items()
    if kind == "sql":
        rows = db.execute(code).fetchall()
        value = rows[0][0] if case["check_type"] == "number" else [str(r[0]) for r in rows]
    else:
        value = eval(code, {"df": df, "pd": pd})  # trusted, repository-defined expressions
        if case["check_type"] != "number":
            value = [value] if isinstance(value, str) else [str(v) for v in value]

    if case["check_type"] == "number":
        assert math.isclose(float(value), float(case["expected"]), rel_tol=1e-9), (value, case["expected"])
    else:
        assert value == case["expected"]
