"""Public, read-only status of the staged V4 publication ledger.

Does not infer actual predictions from the V3 experimental preview.
"""
from fastapi import APIRouter
from app.analysis.prediction_ledger_v4 import ledger_readiness

router = APIRouter(prefix="/analysis/v4", tags=["Prediction ledger V4"])


@router.get("/ledger-readiness")
def readiness() -> dict:
    return ledger_readiness()
