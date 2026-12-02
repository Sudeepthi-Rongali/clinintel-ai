import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from clinintel import analytics, etl, synth  # noqa: E402


@pytest.fixture(scope="session")
def generated():
    return synth.generate(120, return_manifest=True)


@pytest.fixture(scope="session")
def db(generated):
    bundles, _ = generated
    con, report = etl.load_bundles(bundles)
    return con, report


@pytest.fixture(scope="session")
def retriever(db):
    return analytics.build_retriever(db[0])
