# SPDX-License-Identifier: AGPL-3.0-only
"""Run a fabricated back-to-back matching benchmark without real bookings."""
from pathlib import Path
import json,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.return_assignment import optimize
EDGES=[{"driver":"driver-test-a","return":"request-test-x","incremental_value_cents":8000},
       {"driver":"driver-test-a","return":"request-test-y","incremental_value_cents":7000},
       {"driver":"driver-test-b","return":"request-test-x","incremental_value_cents":7500}]
if __name__=="__main__":
    result=optimize(EDGES)
    assert result["total_incremental_value_cents"]==14500 and not result["bookable"]
    print(json.dumps({"greedy_incremental_value_cents":8000,"optimal":result},indent=2))
