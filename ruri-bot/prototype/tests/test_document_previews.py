"""Eval case 30: the officer sees the document itself for synthetic samples, next to its reading.

Document bytes are never stored (case_engine.submit_documents). The officer view can still show a
document when its content is one of the synthetic samples in samples_20, matched by the sha256
recorded on the Case timeline, never by file name: a real upload named like a sample shows
nothing. Any other upload answers "not kept". Officer-only. Synthetic data only (Hard rule 10).
"""
import io

import pytest

import app
import case_engine
import gate
from conftest import officer_env, sign_in_officer

S = case_engine.SAMPLES_20


@pytest.fixture
def officer(monkeypatch, tmp_path, client):
    monkeypatch.setenv("DEMO_OFFLINE", "1")
    monkeypatch.setenv("CASE_STORE_DIR", str(tmp_path / "cases"))
    officer_env(monkeypatch, tmp_path)
    monkeypatch.delattr(app._engine, "inst", raising=False)
    assert sign_in_officer(client).status_code == 303
    yield client
    monkeypatch.delattr(app._engine, "inst", raising=False)


def _img(client, cid, name):
    return client.get(f"/v2/engine/cases/{cid}/document-images/{name}")


def _upload(client, cid, filename, data):
    return client.post(f"/v2/engine/cases/{cid}/documents", data={"synthetic_ack": "1"},
                       files=[("files", (filename, io.BytesIO(data), "image/png"))])


def test_the_route_is_officer_only(officer, client):
    assert gate.needs_officer("GET", "/v2/engine/cases/C07-abcd1234/document-images/01_national_id.png")
    assert not gate.needs_officer("POST", "/v2/engine/cases/C07-abcd1234/documents"), "the borrower's upload stays open"
    cid = app._engine()[0].open_case("C07").case_id
    client.post("/logout")
    assert _img(client, cid, "01_national_id.png").status_code == 401


def test_a_sample_case_shows_its_own_synthetic_images(officer):
    cid = app._engine()[0].open_case("C07").case_id
    r = _img(officer, cid, "01_national_id.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.content == (S / "C07" / "01_national_id.png").read_bytes()


def test_an_uploaded_copy_of_a_sample_is_matched_by_content(officer):
    cid = app._engine()[0].open_case("C07").case_id
    data = (S / "followups" / "C07" / "06_loan_application_v2.png").read_bytes()
    r = _upload(officer, cid, "my_form.png", data)
    assert r.status_code == 200, r.text[:300]
    name = r.json()["rounds"][-1]["new_files"][0]
    assert "my_form" in name
    got = _img(officer, cid, name)
    assert got.status_code == 200 and got.content == data
    assert name in r.json()["document_previews"]


def test_a_real_upload_named_like_a_sample_shows_nothing(officer):
    cid = app._engine()[0].open_case("C07").case_id
    fake = b"\x89PNG\r\n\x1a\n" + b"not a synthetic sample" * 10
    r = _upload(officer, cid, "06_loan_application_v2.png", fake)
    assert r.status_code == 200, r.text[:300]
    name = r.json()["rounds"][-1]["new_files"][0]
    got = _img(officer, cid, name)
    assert got.status_code == 404 and "not kept" in got.json()["detail"]
    assert name not in r.json()["document_previews"]


@pytest.mark.parametrize("name", ["nope.png", "..%2F..%2Fapp.py", "01_national_id.json"])
def test_unknown_names_are_refused(officer, name):
    cid = app._engine()[0].open_case("C07").case_id
    assert _img(officer, cid, name).status_code == 404


def test_previews_are_listed_for_officers_only(officer, client):
    cid = app._engine()[0].open_case("C07").case_id
    names = officer.get(f"/v2/engine/cases/{cid}").json()["document_previews"]
    assert "01_national_id.png" in names
    client.post("/logout")
    assert client.get(f"/v2/engine/cases/{cid}").json().get("document_previews", []) == []


def test_the_officer_screen_shows_previews(officer):
    page = officer.get("/").text
    for marker in ("/document-images/", "docthumb", "File not kept"):
        assert marker in page, marker
