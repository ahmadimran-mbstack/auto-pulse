import datetime
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import BackgroundTasks, Response

from app.api.routes import playground as playground_routes
from app.core.auth import User
from app.models.post import GenerationRun, PlaygroundRun, Post, RunEvent
from app.models.profile import Profile
from app.schemas.post import PlaygroundRunCreateRequest


class _FakeQuery:
    def __init__(self, rows):
        self._rows = list(rows)

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)

    def scalar(self):
        if not self._rows:
            return None
        row = self._rows[0]
        return getattr(row, "seq", row)


class _FakeDB:
    def __init__(self, model_map=None):
        self.model_map = model_map or {}
        self.added = []
        self.committed = 0

    def query(self, model):
        if hasattr(model, "class_") and model.class_ is RunEvent:
            events = self.model_map.get(RunEvent, [])
            return _FakeQuery(sorted(events, key=lambda e: e.seq, reverse=True))
        return _FakeQuery(self.model_map.get(model, []))

    def add(self, obj):
        self.added.append(obj)
        if isinstance(obj, RunEvent):
            self.model_map.setdefault(RunEvent, []).append(obj)

    def commit(self):
        self.committed += 1

    def rollback(self):
        pass


def test_create_playground_run_toggle_on_emits_pending_and_stores_flag(monkeypatch):
    run_id = uuid.uuid4()
    user = User(id="user-1", email="a@b.com", name="A")
    profile = Profile(user_id="user-1", niche_description="AI Engineering")
    p_run = PlaygroundRun(
        id=run_id,
        user_id="user-1",
        status="queued",
        round=0,
        created_at=datetime.datetime.now(datetime.timezone.utc),
    )
    gen_run = GenerationRun(
        id=run_id,
        user_id="user-1",
        run_date=datetime.date.today(),
        run_type="manual",
        status="queued",
    )
    db = _FakeDB({Profile: [profile], PlaygroundRun: [p_run], GenerationRun: [gen_run], RunEvent: []})

    monkeypatch.setattr("app.api.routes.playground.acquire_manual_run_lock", lambda *a, **kw: (True, None))
    monkeypatch.setattr("app.services.quota.check_and_reserve_run", lambda *a, **kw: (gen_run, None))
    monkeypatch.setattr("app.api.routes.playground.uuid.uuid4", lambda: run_id)

    bg = BackgroundTasks()
    res = playground_routes.create_playground_run(
        background_tasks=bg,
        payload=PlaygroundRunCreateRequest(generate_image=True),
        user=user,
        db=db,
    )

    assert res.run_id == run_id
    assert p_run.trace["image_enabled"] is True
    img_events = [e for e in db.added if isinstance(e, RunEvent)]
    assert len(img_events) == 1
    assert img_events[0].type == "image_pending"
    assert img_events[0].status == "pending"
    assert img_events[0].seq == 1


def test_create_playground_run_toggle_off_emits_skipped_and_slot_empty(monkeypatch):
    run_id = uuid.uuid4()
    user = User(id="user-1", email="a@b.com", name="A")
    profile = Profile(user_id="user-1", niche_description="AI Engineering")
    p_run = PlaygroundRun(
        id=run_id,
        user_id="user-1",
        status="queued",
        round=0,
        created_at=datetime.datetime.now(datetime.timezone.utc),
    )
    gen_run = GenerationRun(
        id=run_id,
        user_id="user-1",
        run_date=datetime.date.today(),
        run_type="manual",
        status="queued",
    )
    db = _FakeDB({Profile: [profile], PlaygroundRun: [p_run], GenerationRun: [gen_run], RunEvent: []})

    monkeypatch.setattr("app.api.routes.playground.acquire_manual_run_lock", lambda *a, **kw: (True, None))
    monkeypatch.setattr("app.services.quota.check_and_reserve_run", lambda *a, **kw: (gen_run, None))
    monkeypatch.setattr("app.api.routes.playground.uuid.uuid4", lambda: run_id)

    bg = BackgroundTasks()
    playground_routes.create_playground_run(
        background_tasks=bg,
        payload=PlaygroundRunCreateRequest(generate_image=False),
        user=user,
        db=db,
    )

    assert p_run.trace["image_enabled"] is False
    img_events = [e for e in db.added if isinstance(e, RunEvent)]
    assert len(img_events) == 1
    assert img_events[0].type == "image_skipped"
    assert img_events[0].status == "skipped"

    detail = playground_routes.get_playground_run(run_id, Response(), user=user, db=db)
    assert detail.image_enabled is False
    assert detail.image_status == "none"
    assert detail.image_url is None


def test_poll_right_after_text_commit_never_returns_skipped(monkeypatch):
    """Simulates a poll landing after text commit (status='succeeded') before image_started."""
    run_id = uuid.uuid4()
    post_id = uuid.uuid4()
    now = datetime.datetime.now(datetime.timezone.utc)
    user = User(id="user-1", email="a@b.com", name="A")

    p_run = PlaygroundRun(
        id=run_id,
        user_id="user-1",
        status="succeeded",
        round=1,
        trace={"image_enabled": True},
        started_at=now - datetime.timedelta(seconds=5),
        finished_at=now,
        created_at=now - datetime.timedelta(seconds=5),
    )
    gen_run = GenerationRun(id=run_id, user_id="user-1", post_id=post_id, status="succeeded")
    post = Post(
        id=post_id,
        user_id="user-1",
        caption="Test caption",
        image_status="generating",
        updated_at=now,
        created_at=now,
    )
    pending_evt = RunEvent(
        run_id=run_id,
        user_id="user-1",
        seq=1,
        created_at=now - datetime.timedelta(seconds=5),
        type="image_pending",
        agent="image",
        status="pending",
        message="Waiting to generate image",
        payload={"image_enabled": True},
    )
    completed_evt = RunEvent(
        run_id=run_id,
        user_id="user-1",
        seq=2,
        created_at=now,
        type="run_completed",
        agent="editor",
        status="done",
        message="Finished after 1 round.",
        payload={"rounds_used": 1},
    )
    db = _FakeDB({
        PlaygroundRun: [p_run],
        GenerationRun: [gen_run],
        Post: [post],
        RunEvent: [pending_evt, completed_evt],
    })
    monkeypatch.setattr("app.services.post_images.object_session", lambda obj: db)

    detail = playground_routes.get_playground_run(run_id, Response(), user=user, db=db)
    assert detail.image_enabled is True
    assert detail.image_status == "generating"

    events_res = playground_routes.get_playground_run_events(run_id, Response(), after_seq=0, user=user, db=db)
    types = [e.type for e in events_res.events]
    assert "image_pending" in types
    assert "image_skipped" not in types


def test_legacy_run_image_enabled_is_none():
    p_run = PlaygroundRun(
        id=uuid.uuid4(),
        user_id="user-1",
        status="succeeded",
        trace={"finder": {"angle": "legacy"}},
        created_at=datetime.datetime.now(datetime.timezone.utc),
    )
    assert playground_routes._get_run_image_enabled(p_run) is None


def test_pending_image_timeout_marks_failed_with_reason(monkeypatch):
    run_id = uuid.uuid4()
    post_id = uuid.uuid4()
    old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=120)
    user_id = "user-1"

    p_run = PlaygroundRun(
        id=run_id,
        user_id=user_id,
        status="succeeded",
        trace={"image_enabled": True},
        finished_at=old,
        created_at=old,
    )
    post = Post(
        id=post_id,
        user_id=user_id,
        caption="Test",
        image_status="generating",
        updated_at=old,
        created_at=old,
    )
    pending_evt = RunEvent(
        run_id=run_id,
        user_id=user_id,
        seq=1,
        created_at=old,
        type="image_pending",
        agent="image",
        status="pending",
        message="Waiting to generate image",
        payload={"image_enabled": True},
    )
    db = _FakeDB({PlaygroundRun: [p_run], Post: [post], RunEvent: [pending_evt]})
    monkeypatch.setattr(playground_routes.settings, "PLAYGROUND_IMAGE_PENDING_TIMEOUT_SECONDS", 90)

    timed_out = playground_routes._reconcile_playground_image_timeout(p_run, post, user_id, db)
    assert timed_out is True
    assert post.image_status == "failed"
    failed_events = [e for e in db.added if isinstance(e, RunEvent) and e.type == "image_failed"]
    assert len(failed_events) == 1
    assert failed_events[0].payload["details"]["reason"] == "timed out"
