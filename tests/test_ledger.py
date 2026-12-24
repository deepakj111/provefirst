import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from provefirst.ledger import Ledger, Status


@pytest.mark.parametrize("change", ["UPDATE evidence SET output = 'x'", "DELETE FROM evidence"])
def test_rows_cannot_be_changed(tmp_path, change):
    ledger = Ledger(tmp_path / "ledger.db")
    ledger.open_case("a", "slow", "test")
    ledger.add_evidence("a", "GetAlerts", {}, Status.DATA, "metric", "cpu high")
    with pytest.raises(sqlite3.IntegrityError, match="never changed"):
        ledger.db.execute(change)


def test_evidence_ids_stay_unique_with_several_writers(tmp_path):
    path = tmp_path / "ledger.db"
    Ledger(path).open_case("a", "slow", "test")

    def write(writer):
        ledger = Ledger(path)
        return [
            ledger.add_evidence("a", "GetAlerts", {"n": writer}, Status.DATA, "metric", "x").id
            for _ in range(20)
        ]

    with ThreadPoolExecutor(4) as pool:
        ids = [id_ for written in pool.map(write, range(4)) for id_ in written]
    assert sorted(ids, key=lambda id_: int(id_[1:])) == [f"E{n}" for n in range(1, 81)]
