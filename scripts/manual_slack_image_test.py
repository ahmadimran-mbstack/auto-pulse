"""Manual dev-workspace verification for inline Slack approval images.

Usage:
  $env:SLACK_BOT_TOKEN="xoxb-..."
  $env:SLACK_CHANNEL_ID="D..."
  .venv\\Scripts\\python.exe scripts/manual_slack_image_test.py
"""

import io
import os
import sys
import time
import uuid
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.slack import post_approval_message, upload_file_external


def _make_sample_png() -> bytes:
    img = Image.new("RGB", (512, 512), color=(47, 128, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def main() -> int:
    token = os.environ.get("SLACK_BOT_TOKEN", "").strip()
    channel_id = os.environ.get("SLACK_CHANNEL_ID", "").strip()
    if not token or not channel_id:
        print("Set SLACK_BOT_TOKEN and SLACK_CHANNEL_ID in your environment first.")
        return 1

    png_bytes = _make_sample_png()
    t0 = time.perf_counter()
    file_id = upload_file_external(token, png_bytes, filename="manual_test.png")
    upload_ms = int(round((time.perf_counter() - t0) * 1000))
    print(f"upload_file_external: file_id={file_id}, elapsed_ms={upload_ms}")

    ch, ts, route = post_approval_message(
        bot_token=token,
        channel_id=channel_id,
        post_id=uuid.uuid4(),
        caption="Manual Slack image verification post.\n\nIf you see one message with the blue square image inline below, Method A works!",
        topic_title="Manual Slack Image Test",
        image_file_id=file_id,
        alt_text="Blue square test image",
    )
    print(f"post_approval_message: channel={ch}, ts={ts}, route={route}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
