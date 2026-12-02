"""The officer worklist (case list) shows what needs an officer: open needs, flags, waiting
approvals (ADR 0008) and when the Case last changed. Counts come from each Case timeline; there is
no ranking and no score (Hard rules 1, 2). Officer-only route. Synthetic data only."""
from datetime import datetime

import pytest

import app
from conftest import officer_env, sign_in_officer


@pytest.fixture
def eng(monkeypatch, tmp_path, client):
    monkeypatch.setenv("DEMO_OFFLINE", "1")
    monkeypatch.setenv("CASE_STORE_DIR", str(tmp_path / "cases"))
    officer_env(monkeypatch, tmp_path)
    monkeypatch.delattr(app._engine, "inst", raising=False)
    assert sign_in_officer(client).status_code == 303
    yield app._engine()[0]
    monkeypatch.delattr(app._engine, "inst", raising=False)


def _row(client, cid):
    r = client.get("/v2/engine/cases")
    assert r.status_code == 200
    return next(c for c in r.json()["cases"] if c["case_id"] == cid)


def test_each_row_carries_the_attention_counts(eng, client):
    st = eng.open_case("C12")
    row = _row(client, st.case_id)
    assert row["open_needs"] == len(st.open_needs) > 0
    assert row["flags"] == len(st.visits[-1].loan_file["flags"])
    assert row["waiting_approvals"] == 0
    assert datetime.fromisoformat(row["last_at"]) and row["last_at"] == eng.events(st.case_id)[-1].at


def test_a_waiting_proposal_is_counted_until_it_is_decided(eng, client):
    st = eng.open_case("C07")
    p = eng.propose_action(st.case_id, "draft_loan_packet", {}, "hermes-demo")
    assert _row(client, st.case_id)["waiting_approvals"] == 1
    eng.refuse_proposal(st.case_id, p["proposal_id"], "test.officer", "not now")
    assert _row(client, st.case_id)["waiting_approvals"] == 0


def test_the_officer_screen_has_the_worklist(eng, client):
    page = client.get("/").text
    for marker in ('id="wlFilters"', 'id="sessions"', 'id="queueBox"'):
        assert marker in page, marker
