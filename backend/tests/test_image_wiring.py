import datetime
import io
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import uuid

from fastapi.testclient import TestClient
import httpx
from PIL import Image
import pytest

from app.core.auth import User, current_user
from app.core.config import settings
from app.db.session import get_db
from app.main import app
from app.services import post_images, slack as slack_svc
from app.services.linkedin_publisher import publish_post_to_linkedin
from app.services.storage import LocalStorageBackend, reset_storage_backend_for_tests


def _sample_png_bytes() -> bytes:
    img = Image.new("RGB", (1080, 1080), color=(47, 128, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _FakeEmitter:
    def __init__(self):
        self.events = []

    def emit(self, event_type, message, agent=None, status=None, payload=None, flush_now=False):
        self.events.append({
            "type": event_type,
            "message": message,
            "agent": agent,
            "status": status,
            "payload": payload or {},
        })


class _FakeDB:
    def __init__(self, post_obj=None, log_obj=None, pub_obj=None, conn_obj=None):
        self.post_obj = post_obj
        self.log_obj = log_obj
        self.pub_obj = pub_obj
        self.conn_obj = conn_obj
        self.commits = 0
        self.rollbacks = 0

    def get(self, model, key):
        if model.__name__ == "ImageGenerationLog":
            return self.log_obj
        return None

    def query(self, model):
        name = model.__name__
        db = self

        class _Q:
            def filter(self, *args, **kwargs):
                return self

            def order_by(self, *args, **kwargs):
                return self

            def first(self):
                if name == "ImageGenerationLog":
                    return db.log_obj
                if name == "PostPublication":
                    return db.pub_obj
                if name == "SocialConnection":
                    return db.conn_obj
                return db.post_obj

            def count(self):
                return 0

        return _Q()

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


def _make_post(user_id="user-a", status="none", image_key=None, image_thumb_key=None):
    now = datetime.datetime.now(datetime.timezone.utc)
    return SimpleNamespace(
        id=uuid.uuid4(),
        user_id=user_id,
        run_date=now.date(),
        status="draft",
        topic_title="Test Topic",
        topic_url="https://example.com",
        caption="Short caption for testing.",
        hashtags=["Testing"],
        image_spec={"headline": "Clear Headline"},
        image_key=image_key,
        image_thumb_key=image_thumb_key,
        image_status=status,
        image_alt_text=None,
        image_log_id=None,
        slack_file_id=None,
        needs_review=False,
        created_at=now,
        updated_at=now,
    )


def test_attach_image_toggle_on_and_idempotent(tmp_path, monkeypatch):
    storage = LocalStorageBackend(str(tmp_path / "storage"))
    reset_storage_backend_for_tests(storage)

    png_path = tmp_path / "gen.png"
    png_path.write_bytes(_sample_png_bytes())

    post = _make_post()
    fake_db = _FakeDB(post_obj=post)
    monkeypatch.setattr(post_images, "object_session", lambda obj: fake_db)
    monkeypatch.setattr(
        post_images,
        "_run_generate_in_thread",
        lambda **kwargs: {
            "status": "ok",
            "image_path": str(png_path),
            "cost_usd": 0.02,
            "attempts": 1,
            "used_fallback_layout": False,
            "brand_warning": "Add your logo",
            "content": {"headline": "Clear Headline"},
        },
    )

    emitter = _FakeEmitter()
    res1 = post_images.attach_image_to_post(post, emitter=emitter)

    assert res1["image_status"] == "ready"
    assert post.image_key.startswith(f"generated-images/{post.user_id}/{post.id}/")
    assert post.image_thumb_key.endswith("_thumb.webp")
    assert post.image_alt_text == "Clear Headline"
    assert [e["type"] for e in emitter.events] == ["image_started", "image_completed"]
    assert "cost_usd" in emitter.events[1]["payload"]["details"]

    # Running a second time must be idempotent and not regenerate/upload
    called = {"count": 0}

    def _should_not_run(**kwargs):
        called["count"] += 1
        return {}

    monkeypatch.setattr(post_images, "_run_generate_in_thread", _should_not_run)
    res2 = post_images.attach_image_to_post(post, emitter=emitter)
    assert res2.get("skipped_duplicate") is True
    assert called["count"] == 0
    reset_storage_backend_for_tests(None)


def test_attach_image_failure_does_not_fail_post(tmp_path, monkeypatch):
    reset_storage_backend_for_tests(LocalStorageBackend(str(tmp_path / "storage")))
    post = _make_post()
    fake_db = _FakeDB(post_obj=post)
    monkeypatch.setattr(post_images, "object_session", lambda obj: fake_db)

    def _boom(**kwargs):
        raise RuntimeError("OpenAI down")

    monkeypatch.setattr(post_images, "_run_generate_in_thread", _boom)
    emitter = _FakeEmitter()
    res = post_images.attach_image_to_post(post, emitter=emitter)

    assert res["image_status"] == "failed"
    assert post.image_status == "failed"
    assert emitter.events[-1]["type"] == "image_failed"
    assert emitter.events[-1]["message"].startswith("Image failed:")
    assert "RuntimeError: OpenAI down" in emitter.events[-1]["payload"]["details"]["reason"]
    reset_storage_backend_for_tests(None)


def test_stuck_generating_image_reconciled_after_5_minutes(monkeypatch):
    old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=6)
    post_old = _make_post(status="generating")
    post_old.updated_at = old
    fake_db = _FakeDB(post_obj=post_old)
    monkeypatch.setattr(post_images, "object_session", lambda obj: fake_db)

    assert post_images.reconcile_stale_image(post_old) is True
    assert post_old.image_status == "failed"

    post_fresh = _make_post(status="generating")
    post_fresh.updated_at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=1)
    assert post_images.reconcile_stale_image(post_fresh) is False
    assert post_fresh.image_status == "generating"


def test_image_file_endpoint_ownership_and_no_raw_keys_in_api(tmp_path, monkeypatch):
    storage = LocalStorageBackend(str(tmp_path / "storage"))
    reset_storage_backend_for_tests(storage)
    post = _make_post(user_id="user-a", status="ready", image_key="generated-images/user-a/1/abc.png")
    storage.put(post.image_key, _sample_png_bytes(), content_type="image/png")

    monkeypatch.setattr("app.repositories.post.get_caller_post", lambda db, user_id, post_id: post if user_id == "user-a" else None)
    monkeypatch.setattr(post_images, "object_session", lambda obj: _FakeDB(post_obj=post))

    app.dependency_overrides[get_db] = lambda: _FakeDB(post_obj=post)
    app.dependency_overrides[current_user] = lambda: User(id="user-b", email="b@example.com")
    try:
        client = TestClient(app)
        resp_b = client.get(f"/posts/{post.id}/image/file")
        assert resp_b.status_code == 404

        app.dependency_overrides[current_user] = lambda: User(id="user-a", email="a@example.com")
        resp_a = client.get(f"/posts/{post.id}/image/file")
        assert resp_a.status_code == 200
        assert resp_a.headers["content-type"] == "image/png"
    finally:
        app.dependency_overrides.clear()
        reset_storage_backend_for_tests(None)


def test_slack_blocks_method_a_fallback_b_and_reuse():
    post_id = uuid.uuid4()
    blocks_a = slack_svc.build_approval_blocks(
        post_id=post_id,
        caption="Hello world",
        topic_title="Topic",
        image_file_id="F123",
        alt_text="Alt text",
    )
    img_blocks = [b for b in blocks_a if b["type"] == "image"]
    assert len(img_blocks) == 1
    assert img_blocks[0]["slack_file"] == {"id": "F123"}
    assert img_blocks[0]["alt_text"] == "Alt text"
    assert "http" not in blocks_a[1]["text"]["text"]

    # Method B fallback
    blocks_b = slack_svc.build_approval_blocks(
        post_id=post_id,
        caption="Hello world",
        topic_title="Topic",
        signed_image_url="https://r2.example.com/signed.png",
        alt_text="Alt text",
    )
    img_blocks_b = [b for b in blocks_b if b["type"] == "image"]
    assert img_blocks_b[0]["image_url"] == "https://r2.example.com/signed.png"

    # Text-only post has no image block and keeps buttons
    blocks_text = slack_svc.build_approval_blocks(
        post_id=post_id,
        caption="Hello world",
        topic_title="Topic",
    )
    assert not any(b["type"] == "image" for b in blocks_text)
    assert any(b["type"] == "actions" for b in blocks_text)


def test_linkedin_publish_retry_and_idempotency(tmp_path, monkeypatch):
    storage = LocalStorageBackend(str(tmp_path / "storage"))
    reset_storage_backend_for_tests(storage)
    post = _make_post(status="ready", image_key="generated-images/u/p/img.png")
    post.image_alt_text = "Headline Alt"
    storage.put(post.image_key, _sample_png_bytes(), content_type="image/png")

    from app.core.crypto import encrypt_text
    conn = SimpleNamespace(
        user_id=post.user_id,
        provider="linkedin",
        provider_account_id="acct-1",
        status="active",
        access_token_enc=encrypt_text("tok-123"),
        expires_at=None,
    )
    pub = SimpleNamespace(
        post_id=post.id,
        platform="linkedin",
        status="publishing",
        external_id=None,
        published_at=None,
        error_code=None,
        error_detail=None,
    )
    db = _FakeDB(post_obj=post, pub_obj=pub, conn_obj=conn)

    # 1. Failed image upload retries twice (3 attempts) and never publishes text-only
    attempts = {"init": 0, "post": 0}

    def fail_transport(request: httpx.Request) -> httpx.Response:
        if "initializeUpload" in str(request.url):
            attempts["init"] += 1
            return httpx.Response(500, json={"message": "err"})
        attempts["post"] += 1
        return httpx.Response(201, headers={"x-restli-id": "urn:li:share:999"})

    monkeypatch.setattr("app.services.linkedin_publisher.time.sleep", lambda s: None)
    client_fail = httpx.Client(transport=httpx.MockTransport(fail_transport))
    ok, ext_id, err_code, _ = publish_post_to_linkedin(db, post, client=client_fail)
    assert ok is False
    assert attempts["init"] == 3
    assert attempts["post"] == 0

    # 2. Successful upload + publish stores external_id; retry is idempotent
    def ok_transport(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "initializeUpload" in url:
            return httpx.Response(200, json={"value": {"uploadUrl": "https://upload.example.com/1", "image": "urn:li:image:1"}})
        if "upload.example.com" in url:
            return httpx.Response(201)
        if "/rest/images/" in url:
            return httpx.Response(200, json={"status": "AVAILABLE"})
        if "/rest/posts" in url:
            attempts["post"] += 1
            return httpx.Response(201, headers={"x-restli-id": "urn:li:share:123"})
        return httpx.Response(404)

    client_ok = httpx.Client(transport=httpx.MockTransport(ok_transport))
    ok2, ext_id2, _, _ = publish_post_to_linkedin(db, post, client=client_ok)
    assert ok2 is True
    assert ext_id2 == "urn:li:share:123"
    assert pub.external_id == "urn:li:share:123"

    # Retry after success must not create a second post
    ok3, ext_id3, _, _ = publish_post_to_linkedin(db, post, client=client_ok)
    assert ok3 is True
    assert ext_id3 == "urn:li:share:123"
    assert attempts["post"] == 1
    reset_storage_backend_for_tests(None)


def test_test_lab_defaults_and_batch_limit():
    assert settings.PLAYGROUND_GENERATE_IMAGE_DEFAULT is True
    assert settings.TEST_LAB_GENERATE_IMAGE_DEFAULT is False
    assert settings.TEST_LAB_MAX_IMAGES_PER_BATCH == 3


def test_post_detail_accepts_brand_warning_object():
    from app.schemas.post import BrandWarning, PostDetail
    from app.test_lab.schemas import TestLabPostPreview

    warning = BrandWarning(
        missing=["logo"],
        message="Your image has no logo.",
        action_label="Add brand details",
        action_path="/app/customize?tab=business",
    )

    detail = PostDetail(
        id=uuid.uuid4(),
        status="draft",
        run_date="2026-12-07",
        topic_title="Topic",
        topic_url="https://example.com",
        sources=[],
        caption="Caption",
        hashtags=[],
        created_at="2026-12-07T07:45:33Z",
        brand_warning=warning.model_dump(),
    )

    assert detail.brand_warning is not None
    assert detail.brand_warning.message == "Your image has no logo."

    preview = TestLabPostPreview(
        id=str(uuid.uuid4()),
        status="draft",
        topic_title="Topic",
        caption="Caption",
        brand_warning=warning.model_dump(),
    )
    assert preview.brand_warning is not None
    assert preview.brand_warning.action_path == "/app/customize?tab=business"
