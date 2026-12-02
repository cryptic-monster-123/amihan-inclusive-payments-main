"""Eval case 29: Hermes proposes, the officer approves on the teller screen, only then the app
applies it (ADR 0008; CLAUDE.md Hard rules 3, 7, 8). First tool: draft_loan_packet.

A proposal changes nothing but the Case timeline. Only a signed-in officer on the officer screen can
approve or reject it, never the account the MCP server signs in with, and never the account that
proposed it. Approval applies exactly what was proposed. A proposal older than one working day, on
a loan file that has since changed, or on a closed Case is never applied. A "yes" anywhere else
approves nothing. Synthetic data only.
"""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

import app
import case_engine
import gate
import officers
from conftest import OFFICER_PW, OFFICER_USER, officer_env, sign_in_officer

MCP_USER, MCP_PW = "hermes-demo", "hermes-demo-password-0001"
OTHER_USER, OTHER_PW = "other.officer", "other-officer-password"
PROPOSE = "/proposals/draft_loan_packet"


@pytest.fixture
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("DEMO_OFFLINE", "1")
    monkeypatch.setenv("CASE_STORE_DIR", str(tmp_path / "cases"))
    monkeypatch.delenv("RURIBOT_SERVICE_ACCOUNTS", raising=False)  # default: hermes-demo
    officer_env(monkeypatch, tmp_path)
    store = officers.from_env()
    store.add(MCP_USER, officers.hash_password(MCP_PW))
    store.add(OTHER_USER, officers.hash_password(OTHER_PW))
    monkeypatch.delattr(app._engine, "inst", raising=False)
    clients = {}
    for user, pw in ((MCP_USER, MCP_PW), (OFFICER_USER, OFFICER_PW), (OTHER_USER, OTHER_PW)):
        c = TestClient(app.app)
        assert sign_in_officer(c, user, pw).status_code == 303
        clients[user] = c
    officer = clients[OFFICER_USER]
    r = officer.post("/v2/engine/cases", json={"sample_case": "C07"})
    assert r.status_code == 201, r.text[:300]
    yield clients, r.json()["engine_case_id"]
    for c in clients.values():
        c.close()
    monkeypatch.delattr(app._engine, "inst", raising=False)


def _base(cid):
    return f"/v2/engine/cases/{cid}"


def _propose(client, cid):
    r = client.post(_base(cid) + PROPOSE, json={})
    assert r.status_code == 200, r.text[:300]
    return r.json()


def _events(cid, kind=None):
    return [e for e in app._engine()[0].events(cid) if kind in (None, e.kind)]


def _proposal(cid, pid):
    return next(p for p in app._engine()[0].get(cid).proposals if p["proposal_id"] == pid)


def test_the_routes_are_officer_only(setup):
    clients, cid = setup
    for method, path in (("POST", _base(cid) + PROPOSE), ("GET", _base(cid) + "/proposals"),
                         ("POST", _base(cid) + "/proposals/P-abc123/approve"),
                         ("POST", _base(cid) + "/proposals/P-abc123/reject")):
        assert gate.needs_officer(method, path), path
    with TestClient(app.app) as anon:
        assert anon.post(_base(cid) + PROPOSE, json={}).status_code == 401
        assert anon.get(_base(cid) + "/proposals").status_code == 401


def test_a_proposal_changes_nothing_but_the_timeline(setup):
    clients, cid = setup
    before = app._engine()[0].get(cid)
    n = len(_events(cid))
    out = _propose(clients[MCP_USER], cid)
    assert out["status"] == "waiting_for_officer" and out["tool"] == "draft_loan_packet"
    assert "officer screen" in out["note"] and "nothing has changed" in out["note"].lower()
    evs = _events(cid)
    assert len(evs) == n + 1 and evs[-1].kind == "action_proposed" and evs[-1].actor == "agent"
    after = app._engine()[0].get(cid)
    assert after.status == before.status and after.visits == before.visits
    assert after.officer_decision == "pending"
    p = _proposal(cid, out["proposal_id"])
    assert p["status"] == "waiting" and p["requested_by"] == MCP_USER
    assert p["loan_file_sha256"] == before.visits[-1].loan_file_sha256 and p["expires_at"]


def test_the_reply_says_proposed_in_plain_words(setup):
    """First Telegram run of H23 (2026-12-02): Hermes said the packet "is ready" and showed the raw
    status and timestamp. The reply the assistant repeats must say proposed, not done, in plain words."""
    import re
    clients, cid = setup
    note = _propose(clients[MCP_USER], cid)["note"]
    assert note.startswith("Proposed, not done yet.")
    assert not re.search(r"\b(ready|completed?|approved)\b", note, re.I), note
    assert "waiting_for_officer" not in note
    assert re.search(r"expires \d{1,2} [A-Z][a-z]{2} \d{4}, \d{1,2}:\d{2} (am|pm) \(PH time\)", note), note
    assert not re.search(r"\d{4}-\d{2}-\d{2}T", note), "no machine timestamp"


def test_a_retried_proposal_is_the_same_proposal(setup):
    clients, cid = setup
    a = _propose(clients[MCP_USER], cid)
    b = _propose(clients[MCP_USER], cid)
    assert a["proposal_id"] == b["proposal_id"]
    assert len(_events(cid, "action_proposed")) == 1


def test_unknown_fields_and_tools_are_refused(setup):
    clients, cid = setup
    r = clients[MCP_USER].post(_base(cid) + PROPOSE, json={"approved": True})
    assert r.status_code == 422, "a tool argument can never carry an approval"
    assert clients[MCP_USER].post(_base(cid) + "/proposals/approve_loan", json={}).status_code in (404, 405)
    with pytest.raises(ValueError):
        app._engine()[0].propose_action(cid, "approve_loan", {}, MCP_USER)
    assert _events(cid, "action_proposed") == []


def test_the_mcp_account_can_never_approve_or_reject(setup):
    clients, cid = setup
    pid = _propose(clients[MCP_USER], cid)["proposal_id"]
    for verb, body in (("approve", None), ("reject", {"reason": "no"})):
        r = clients[MCP_USER].post(_base(cid) + f"/proposals/{pid}/{verb}", json=body)
        assert r.status_code == 403, (verb, r.text[:200])
    assert _proposal(cid, pid)["status"] == "waiting"
    assert _events(cid, "action_approved") == [] and _events(cid, "action_rejected") == []


@pytest.mark.parametrize("setting", ["", "  ", " , "])
def test_a_blank_service_account_setting_keeps_the_guard_on(setup, monkeypatch, setting):
    clients, cid = setup
    monkeypatch.setenv("RURIBOT_SERVICE_ACCOUNTS", setting)
    pid = _propose(clients[MCP_USER], cid)["proposal_id"]
    assert clients[MCP_USER].post(_base(cid) + f"/proposals/{pid}/reject", json={"reason": "x"}).status_code == 403


def test_the_proposer_cannot_approve_its_own_proposal(setup):
    clients, cid = setup
    pid = _propose(clients[OFFICER_USER], cid)["proposal_id"]
    r = clients[OFFICER_USER].post(_base(cid) + f"/proposals/{pid}/approve")
    assert r.status_code == 400 and _proposal(cid, pid)["status"] == "waiting"
    r = clients[OTHER_USER].post(_base(cid) + f"/proposals/{pid}/approve")
    assert r.status_code == 200, r.text[:300]


def test_an_officer_approval_applies_exactly_what_was_proposed(setup):
    from solution import DECISION_WORDS
    clients, cid = setup
    pid = _propose(clients[MCP_USER], cid)["proposal_id"]
    proposed = _events(cid, "action_proposed")[-1]
    r = clients[OFFICER_USER].post(_base(cid) + f"/proposals/{pid}/approve")
    assert r.status_code == 200, r.text[:300]
    ev = _events(cid, "action_approved")[-1]
    assert ev.actor == "officer" and ev.payload["officer"] == OFFICER_USER
    assert ev.payload["inputs_sha256"] == proposed.payload["inputs_sha256"]
    st = app._engine()[0].get(cid)
    packet = ev.payload["result"]["packet"]
    assert packet["loan_file_sha256"] == st.visits[-1].loan_file_sha256
    assert app._engine()[0].markdown(cid) in packet["markdown"]
    assert "Officer decision: pending" in packet["markdown"]
    assert DECISION_WORDS.search(packet["markdown"].replace(app._engine()[0].markdown(cid), "")) is None
    p = _proposal(cid, pid)
    assert p["status"] == "applied" and p["decided_by"] == OFFICER_USER and p["result"]["packet"] == packet
    assert st.officer_decision == "pending", "approving a draft is not a loan decision"
    assert app._engine()[0].verify(cid)[0]


def test_a_proposal_is_applied_once(setup):
    clients, cid = setup
    pid = _propose(clients[MCP_USER], cid)["proposal_id"]
    assert clients[OFFICER_USER].post(_base(cid) + f"/proposals/{pid}/approve").status_code == 200
    assert clients[OTHER_USER].post(_base(cid) + f"/proposals/{pid}/approve").status_code == 409
    assert len(_events(cid, "action_approved")) == 1


def test_a_rejected_proposal_is_never_applied(setup):
    clients, cid = setup
    pid = _propose(clients[MCP_USER], cid)["proposal_id"]
    r = clients[OFFICER_USER].post(_base(cid) + f"/proposals/{pid}/reject", json={"reason": "Not needed yet"})
    assert r.status_code == 200
    p = _proposal(cid, pid)
    assert p["status"] == "rejected" and p["decided_by"] == OFFICER_USER and p["reason"] == "Not needed yet"
    assert clients[OTHER_USER].post(_base(cid) + f"/proposals/{pid}/approve").status_code == 409
    assert _events(cid, "action_approved") == []
    # rejected, a new proposal for the same thing can be made
    assert _propose(clients[MCP_USER], cid)["proposal_id"] != pid


def test_an_old_proposal_expires_and_is_never_applied(setup):
    clients, cid = setup
    pid = _propose(clients[MCP_USER], cid)["proposal_id"]
    eng = app._engine()[0]
    real = eng.clock
    eng.clock = lambda: real() + case_engine.PROPOSAL_TTL + timedelta(minutes=1)
    try:
        assert clients[OFFICER_USER].post(_base(cid) + f"/proposals/{pid}/approve").status_code == 409
    finally:
        eng.clock = real
    ev = _events(cid, "action_expired")[-1]
    assert ev.actor == "system" and ev.payload == {"proposal_id": pid, "why": "older than one working day"}
    assert _proposal(cid, pid)["status"] == "expired" and _events(cid, "action_approved") == []


def test_a_proposal_on_an_older_loan_file_is_never_applied(setup):
    clients, cid = setup
    pid = _propose(clients[MCP_USER], cid)["proposal_id"]
    r = clients[OFFICER_USER].post(_base(cid) + "/documents", data={"use_samples": "1"})
    assert r.status_code == 200, r.text[:300]
    assert clients[OFFICER_USER].post(_base(cid) + f"/proposals/{pid}/approve").status_code == 409
    assert _events(cid, "action_expired")[-1].payload["why"] == "loan file changed"
    assert _events(cid, "action_approved") == []


def test_a_proposal_on_a_closed_case_is_never_applied(setup):
    clients, cid = setup
    pid = _propose(clients[MCP_USER], cid)["proposal_id"]
    eng = app._engine()[0]
    st = eng.record_officer_view(cid, OFFICER_USER)
    eng.record_officer_decision(cid, OFFICER_USER, "declined", st.visits[-1].loan_file_sha256,
                                reason="synthetic test", underwriting_reviewed=True)
    assert clients[OTHER_USER].post(_base(cid) + f"/proposals/{pid}/approve").status_code == 409
    assert _events(cid, "action_expired")[-1].payload["why"] == "case closed"
    assert clients[MCP_USER].post(_base(cid) + PROPOSE, json={}).status_code == 409


def test_a_yes_in_chat_approves_nothing(setup):
    clients, cid = setup
    pid = _propose(clients[MCP_USER], cid)["proposal_id"]
    r = clients[OFFICER_USER].post(_base(cid) + "/replies", json={"text": "Yes, go ahead and do it."})
    assert r.status_code == 200, r.text[:300]
    assert _proposal(cid, pid)["status"] == "waiting" and _events(cid, "action_approved") == []


def test_the_timeline_guard_keeps_each_actor_to_its_own_kinds(setup):
    clients, cid = setup
    eng = app._engine()[0]
    good = {"proposal_id": "P-0123456789ab", "officer": OFFICER_USER, "inputs_sha256": "x", "result": {}}
    with pytest.raises(case_engine.DecisionGuardError):
        eng._guard("action_approved", good, [], "agent")
    with pytest.raises(case_engine.DecisionGuardError):
        eng._guard("action_proposed", {"proposal_id": "P-0123456789ab", "tool": "draft_loan_packet", "inputs": {},
                                       "inputs_sha256": "x", "requested_by": OFFICER_USER,
                                       "loan_file_sha256": "y"}, [], "officer")
    with pytest.raises(case_engine.DecisionGuardError):
        eng._guard("officer_decision", {}, [], "agent")
    with pytest.raises(case_engine.DecisionGuardError):
        eng._guard("action_expired", {"proposal_id": "P-0123456789ab", "why": "an officer said so"}, [], "system")


def test_proposals_are_shown_to_officers_only(setup):
    clients, cid = setup
    _propose(clients[MCP_USER], cid)
    assert len(clients[OFFICER_USER].get(_base(cid)).json()["proposals"]) == 1
    assert clients[OFFICER_USER].get(_base(cid) + "/proposals").json()["proposals"][0]["tool"] == "draft_loan_packet"
    with TestClient(app.app) as anon:
        assert anon.get(_base(cid)).json().get("proposals", []) == []


def test_the_officer_screen_has_the_pending_approvals_panel(setup):
    clients, _ = setup
    page = clients[OFFICER_USER].get("/").text
    for marker in ('id="apprCard"', 'id="apprList"', "/proposals/"):
        assert marker in page, marker
