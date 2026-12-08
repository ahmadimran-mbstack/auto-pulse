"""Integration tests for /customization API routes (CRUD, dedupe, IDOR, feature flag)."""

import uuid

import pytest

from app.core.auth import User, current_user
from app.core.config import settings
from app.db.session import SessionLocal
from app.main import app
from app.models.customization import (
    CustomizationDocument,
    CustomizationFact,
    CustomizationJob,
    CustomizationPostSample,
    CustomizationSettings,
    CustomizationVersion,
)
from app.services.storage import LocalStorageBackend, reset_storage_backend_for_tests


@pytest.fixture
def custom_env(tmp_path):
    orig_enabled = settings.CUSTOMIZATION_ENABLED
    settings.CUSTOMIZATION_ENABLED = True
    reset_storage_backend_for_tests(LocalStorageBackend(str(tmp_path)))
    uid_a = f"test-custom-a-{uuid.uuid4().hex[:8]}"
    uid_b = f"test-custom-b-{uuid.uuid4().hex[:8]}"
    active_user = {"uid": uid_a}

    def _override_user():
        return User(id=active_user["uid"], email="a@example.com", name="User A")

    app.dependency_overrides[current_user] = _override_user
    yield active_user, uid_a, uid_b
    app.dependency_overrides.pop(current_user, None)
    settings.CUSTOMIZATION_ENABLED = orig_enabled
    reset_storage_backend_for_tests(None)

    with SessionLocal() as db:
        for uid in (uid_a, uid_b):
            db.query(CustomizationJob).filter(CustomizationJob.user_id == uid).delete(synchronize_session=False)
            db.query(CustomizationFact).filter(CustomizationFact.user_id == uid).delete(synchronize_session=False)
            db.query(CustomizationPostSample).filter(CustomizationPostSample.user_id == uid).delete(synchronize_session=False)
            db.query(CustomizationSettings).filter(CustomizationSettings.user_id == uid).delete(synchronize_session=False)
            db.query(CustomizationVersion).filter(CustomizationVersion.user_id == uid).delete(synchronize_session=False)
            db.query(CustomizationDocument).filter(CustomizationDocument.user_id == uid).delete(synchronize_session=False)
        db.commit()


def test_feature_flag_off_returns_404(client, custom_env):
    settings.CUSTOMIZATION_ENABLED = False
    res = client.get("/customization")
    assert res.status_code == 404


def test_demo_video_urls_use_fixed_signed_keys_without_customization_gate(client, custom_env, monkeypatch):
    from app.api.routes import customization

    settings.CUSTOMIZATION_ENABLED = False
    calls = []

    class DemoStorage:
        def presigned_get(self, key, expires_in, filename, inline):
            calls.append((key, expires_in, filename, inline))
            return f"https://storage.example/{key}?signed"

    monkeypatch.setattr(customization, "get_storage_backend", lambda: DemoStorage())

    for demo_id, expected_key in (
        ("playground", "demo-videos/playground.webm"),
        ("customize", "demo-videos/customize.webm"),
    ):
        response = client.get(f"/customization/demo-videos/{demo_id}")
        assert response.status_code == 200
        assert response.json()["url"] == f"https://storage.example/{expected_key}?signed"
        assert calls[-1] == (expected_key, 3600, f"{demo_id}.webm", True)

    assert client.get("/customization/demo-videos/other").status_code == 404


def test_demo_video_url_requires_authentication(client, custom_env):
    from fastapi import HTTPException
    from app.core.auth import current_user

    def reject_user():
        raise HTTPException(status_code=401)

    app.dependency_overrides[current_user] = reject_user
    response = client.get("/customization/demo-videos/playground")
    assert response.status_code == 401


def test_upload_dedupe_idor_and_delete(client, custom_env):
    active_user, uid_a, uid_b = custom_env

    # Upload markdown playbook
    res = client.post(
        "/customization/documents",
        data={"kind": "playbook", "title": "Founder Playbook"},
        files={"file": ("playbook.md", b"# Rules\n\n- Keep hooks under 120 chars.\n", "text/markdown")},
    )
    assert res.status_code == 202, res.text
    doc = res.json()
    assert doc["kind"] == "playbook"
    assert doc["status"] == "uploaded"
    assert doc["duplicate"] is False
    doc_id = doc["id"]

    # Re-upload same file -> 200 duplicate
    res_dup = client.post(
        "/customization/documents",
        data={"kind": "playbook"},
        files={"file": ("playbook.md", b"# Rules\n\n- Keep hooks under 120 chars.\n", "text/markdown")},
    )
    assert res_dup.status_code == 200
    assert res_dup.json()["duplicate"] is True
    assert res_dup.json()["id"] == doc_id

    # IDOR: user B cannot access or delete user A's doc
    active_user["uid"] = uid_b
    assert client.get(f"/customization/documents/{doc_id}").status_code == 404
    assert client.patch(f"/customization/documents/{doc_id}", json={"enabled": False}).status_code == 404
    assert client.delete(f"/customization/documents/{doc_id}").status_code == 404

    # Back to user A
    active_user["uid"] = uid_a
    res_get = client.get(f"/customization/documents/{doc_id}")
    assert res_get.status_code == 200
    assert "Keep hooks under 120 chars" in res_get.json()["text_preview"]

    # Paste previous posts
    res_paste = client.post(
        "/customization/documents/paste",
        json={"kind": "previous_posts", "title": "My Posts", "text": "Post one content here.\n---\nPost two content here."},
    )
    assert res_paste.status_code == 202

    # Add business URL
    res_url = client.post(
        "/customization/urls",
        json={"url": "https://example.com/about", "title": "About"},
    )
    assert res_url.status_code == 202

    # Settings update
    res_set = client.put(
        "/customization/settings",
        json={"custom_instructions": "Always write in British English.", "business_mention": "natural"},
    )
    assert res_set.status_code == 200
    assert res_set.json()["custom_instructions"] == "Always write in British English."

    # Overview counts
    ov = client.get("/customization").json()
    assert ov["counts_by_kind"]["playbook"] == 1
    assert ov["counts_by_kind"]["previous_posts"] == 1
    assert ov["counts_by_kind"]["business"] == 1

    # Delete doc
    assert client.delete(f"/customization/documents/{doc_id}").status_code == 204
    assert client.get(f"/customization/documents/{doc_id}").status_code == 404


def test_patch_fact_core_and_soft_remove_with_ownership(client, custom_env):
    active_user, uid_a, uid_b = custom_env

    with SessionLocal() as db:
        doc = CustomizationDocument(
            user_id=uid_a,
            kind="business",
            source_type="url",
            title="example.com",
            source_url="https://example.com/",
            status="ready",
            enabled=True,
        )
        db.add(doc)
        db.flush()
        fact = CustomizationFact(
            user_id=uid_a,
            document_id=doc.id,
            kind="business_fact",
            category="product",
            text="Example cuts deploy time by 50%.",
            numbers=["50%"],
            evidence_quote="Example cuts deploy time by 50%.",
            source_label="example.com",
            is_core=False,
            removed=False,
            content_hash="abc123",
        )
        db.add(fact)
        db.commit()
        fact_id = str(fact.id)

    # IDOR: user B cannot patch user A's fact
    active_user["uid"] = uid_b
    assert client.patch(f"/customization/facts/{fact_id}", json={"is_core": True}).status_code == 404

    # User A toggles is_core -> True
    active_user["uid"] = uid_a
    res = client.patch(f"/customization/facts/{fact_id}", json={"is_core": True})
    assert res.status_code == 200
    assert res.json()["is_core"] is True
    assert res.json()["evidence_quote"] == "Example cuts deploy time by 50%."

    # Soft remove -> True, then undo -> False
    res_rem = client.patch(f"/customization/facts/{fact_id}", json={"removed": True})
    assert res_rem.status_code == 200
    assert res_rem.json()["removed"] is True

    res_undo = client.patch(f"/customization/facts/{fact_id}", json={"removed": False})
    assert res_undo.status_code == 200
    assert res_undo.json()["removed"] is False

    # Compile job was queued
    with SessionLocal() as db:
        jobs = db.query(CustomizationJob).filter(CustomizationJob.user_id == uid_a, CustomizationJob.job_type == "compile").all()
        assert len(jobs) >= 1
