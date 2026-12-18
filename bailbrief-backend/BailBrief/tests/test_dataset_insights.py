from bailbrief.dataset_insights import summarise


def row(**kw):
    base = {"case_id": "1", "court": "Delhi High Court", "date": "2021-01-02", "ipc_sections": "['420', '34']",
            "bail_type": "Regular", "bail_outcome": "Granted", "crime_type": "Fraud", "region": "Delhi",
            "accused_gender": "Male", "prior_cases": "No", "landmark_case": "False", "bail_cancellation_case": "False",
            "parity_argument_used": "True", "bias_flag": "False", "facts": "a b", "judgment_reason": "c", "summary": "d",
            "accused_name": "Secret Person"}
    return {**base, **kw}


def test_summary_counts_without_names():
    rows = [row(), row(bail_outcome="Rejected", court="Delhi High Court, Bench", date="1990-05-01")]
    data = summarise(rows)
    assert data["totals"]["judgments"] == 2 and data["totals"]["grantedPercent"] == 50.0
    assert data["totals"]["courts"] == 1 and data["before2000"] == 1
    assert data["topIpc"][0]["meaning"] in {"Cheating", "Common intention"}
    assert "Secret Person" not in str(data)
