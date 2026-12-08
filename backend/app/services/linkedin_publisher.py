import datetime
import logging
import time
from typing import Optional, Tuple
from urllib.parse import quote
import uuid
import httpx
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.crypto import decrypt_text
from app.models.post import Post
from app.models.publication import PostPublication
from app.models.social_connection import SocialConnection
from app.services.image import (
    get_post_image_content_type,
    post_has_image,
    render_post_image,
)
from app.services.post_images import post_has_real_image
from app.services.storage import StorageError, get_storage_backend

MAX_LINKEDIN_IMAGE_BYTES = 20 * 1024 * 1024

logger = logging.getLogger(__name__)

# List of reserved characters in LinkedIn little text format
# Backslash must always be escaped first so subsequent escape backslashes are not doubled
RESERVED_CHARS = [
    ("\\", "\\\\"),
    ("|", "\\|"),
    ("{", "\\{"),
    ("}", "\\}"),
    ("@", "\\@"),
    ("[", "\\["),
    ("]", "\\]"),
    ("(", "\\("),
    (")", "\\)"),
    ("<", "\\<"),
    (">", "\\>"),
    ("#", "\\#"),
    ("*", "\\*"),
    ("_", "\\_"),
    ("~", "\\~"),
]

LINKEDIN_IMAGE_UPLOAD_RETRIES = 2
LINKEDIN_IMAGE_POLL_ATTEMPTS = 5
LINKEDIN_IMAGE_POLL_INTERVAL_SECONDS = 0.5


def escape_little_text(text: str) -> str:
    if not text:
        return ""
    result = text
    for char, replacement in RESERVED_CHARS:
        result = result.replace(char, replacement)
    return result


def map_linkedin_error(
    status_code: Optional[int],
    is_create_post_sent: bool,
    exc: Optional[Exception] = None,
) -> Tuple[str, str]:
    if status_code == 401:
        return "token_invalid", "LinkedIn access token is invalid or expired"
    if status_code == 403:
        return "permission_denied", "LinkedIn returned 403 Forbidden"
    if status_code in (400, 422):
        return "rejected_by_linkedin", f"LinkedIn rejected post with status {status_code}"
    if status_code == 429:
        return "rate_limited", "LinkedIn rate limit exceeded"

    if is_create_post_sent:
        return "outcome_unknown", "Network error or server error after create-post request was sent"

    return "step_failed", f"Step failure before post creation: {str(exc)[:100] if exc else 'unknown'}"


class LinkedInNotConnectedError(Exception):
    pass


class LinkedInTokenExpiredError(Exception):
    pass


class LinkedInReconnectRequiredError(Exception):
    pass


class LinkedInApiError(Exception):
    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        response_text: Optional[str] = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.response_text = response_text


def _build_linkedin_headers(access_token: str) -> dict:
    return {
        "Authorization": f"Bearer {access_token}",
        "Linkedin-Version": settings.LINKEDIN_API_VERSION,
        "X-Restli-Protocol-Version": "2.0.0",
    }


def _wait_for_linkedin_image_ready(
    http: httpx.Client,
    headers: dict,
    image_urn: str,
) -> Tuple[bool, Optional[int], Optional[str]]:
    """Poll LinkedIn Images API until the uploaded image is AVAILABLE."""
    status_url = f"https://api.linkedin.com/rest/images/{quote(image_urn, safe='')}"
    for poll_idx in range(LINKEDIN_IMAGE_POLL_ATTEMPTS):
        try:
            res = http.get(status_url, headers=headers)
        except Exception as exc:
            logger.warning(f"LinkedIn image status check failed ({image_urn}): {exc}")
            return True, None, None

        status_code = getattr(res, "status_code", None)
        if not isinstance(status_code, int):
            return True, None, None
        if status_code == 401:
            return False, 401, "LinkedIn access token is invalid or expired"
        if status_code in (404, 405):
            # Some mocks or older endpoints do not expose GET /rest/images/{urn}
            return True, None, None
        if status_code >= 400:
            return False, status_code, f"LinkedIn image status check returned {status_code}"

        try:
            data = res.json()
        except Exception:
            return True, None, None

        img_status = (
            data.get("status")
            or data.get("value", {}).get("status")
            or ""
        ).upper()
        if not img_status or img_status == "AVAILABLE":
            return True, None, None
        if img_status in {"PROCESSING_FAILED", "FAILED", "ERROR"}:
            return False, 502, f"LinkedIn image processing failed ({img_status})"

        if poll_idx < LINKEDIN_IMAGE_POLL_ATTEMPTS - 1:
            time.sleep(LINKEDIN_IMAGE_POLL_INTERVAL_SECONDS)

    return True, None, None


def _upload_image_to_linkedin_with_retry(
    http: httpx.Client,
    access_token: str,
    person_urn: str,
    image_bytes: bytes,
    content_type: str = "image/png",
    max_retries: int = LINKEDIN_IMAGE_UPLOAD_RETRIES,
) -> Tuple[Optional[str], Optional[int], Optional[str]]:
    """Upload image bytes to LinkedIn REST Images API with retries + backoff.

    Returns (image_urn, error_status_code, error_detail).
    """
    headers = _build_linkedin_headers(access_token)
    init_url = "https://api.linkedin.com/rest/images?action=initializeUpload"
    init_body = {"initializeUploadRequest": {"owner": person_urn}}

    last_status: Optional[int] = None
    last_detail: str = "LinkedIn image upload failed"

    for attempt in range(max_retries + 1):
        if attempt > 0:
            time.sleep(0.5 * (2 ** (attempt - 1)))

        try:
            init_res = http.post(init_url, json=init_body, headers=headers)
        except Exception as exc:
            last_status = None
            last_detail = f"LinkedIn image initialization failed: {str(exc)[:100]}"
            continue

        if init_res.status_code == 401:
            return None, 401, "LinkedIn access token is invalid or expired"
        if init_res.status_code != 200:
            last_status = init_res.status_code
            last_detail = f"LinkedIn image initialization failed with status {init_res.status_code}"
            continue

        init_data = init_res.json()
        upload_url = init_data.get("value", {}).get("uploadUrl")
        image_urn = init_data.get("value", {}).get("image")
        if not upload_url or not image_urn:
            last_status = None
            last_detail = "Missing uploadUrl or image URN from LinkedIn initializeUpload"
            continue

        put_headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": content_type,
        }
        try:
            put_res = http.put(upload_url, content=image_bytes, headers=put_headers)
        except Exception as exc:
            last_status = None
            last_detail = f"LinkedIn image binary upload failed: {str(exc)[:100]}"
            continue

        if put_res.status_code == 401:
            return None, 401, "LinkedIn access token is invalid or expired"
        if put_res.status_code not in (200, 201):
            last_status = put_res.status_code
            last_detail = f"LinkedIn image binary upload failed with status {put_res.status_code}"
            continue

        ready, ready_status, ready_err = _wait_for_linkedin_image_ready(http, headers, image_urn)
        if ready:
            return image_urn, None, None
        if ready_status == 401:
            return None, 401, ready_err
        last_status = ready_status
        last_detail = ready_err or "LinkedIn image did not become ready"

    return None, last_status, last_detail


def _create_linkedin_rest_post(
    http: httpx.Client,
    access_token: str,
    person_urn: str,
    commentary: str,
    visibility: str,
    image_urn: Optional[str] = None,
    alt_text: Optional[str] = None,
) -> httpx.Response:
    headers = _build_linkedin_headers(access_token)
    headers["Content-Type"] = "application/json"

    post_body: dict = {
        "author": person_urn,
        "commentary": commentary,
        "visibility": visibility,
        "distribution": {
            "feedDistribution": "MAIN_FEED",
            "targetEntities": [],
            "thirdPartyDistributionChannels": [],
        },
        "lifecycleState": "PUBLISHED",
    }

    if image_urn:
        media: dict = {"id": image_urn}
        if alt_text:
            media["altText"] = alt_text[:300]
        post_body["content"] = {"media": media}

    return http.post("https://api.linkedin.com/rest/posts", json=post_body, headers=headers)


def publish_post_to_linkedin(
    db: Session,
    post: Post,
    client: Optional[httpx.Client] = None,
) -> Tuple[bool, Optional[str], Optional[str], Optional[str]]:
    # Idempotency check: never create a second post if already published with an external_id
    existing_pub = (
        db.query(PostPublication)
        .filter(
            PostPublication.post_id == post.id,
            PostPublication.platform == "linkedin",
            PostPublication.status == "published",
            PostPublication.external_id.isnot(None),
        )
        .first()
    )
    if existing_pub and getattr(existing_pub, "platform", None) == "linkedin" and getattr(existing_pub, "external_id", None):
        return True, existing_pub.external_id, None, None

    # Step 1: Load and validate caller's social connection
    conn = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.user_id == post.user_id,
            SocialConnection.provider == "linkedin",
        )
        .first()
    )

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    if not conn or conn.status != "active" or not conn.access_token_enc or (conn.expires_at and conn.expires_at <= now_utc):
        logger.warning(f"Publish aborted for post {post.id}: LinkedIn connection missing or inactive")
        return False, None, "connection_inactive", "LinkedIn connection is missing or inactive"

    # Step 2: Decrypt the token only here
    try:
        access_token = decrypt_text(conn.access_token_enc)
    except Exception as exc:
        logger.error(f"Failed to decrypt LinkedIn token for user {post.user_id}: {exc}")
        return False, None, "step_failed", "Could not decrypt connection token"

    # Step 3: Read generated image bytes from R2 if present, or fall back to legacy image_spec
    png_bytes = None
    if post_has_real_image(post) and post.image_key:
        try:
            png_bytes = get_storage_backend().get(post.image_key)
        except StorageError as exc:
            logger.error(f"Could not read post image from storage for post {post.id}: {exc}")
            return False, None, "step_failed", "Could not read post image from storage"
        except Exception as exc:
            logger.error(f"Unexpected error reading post image for post {post.id}: {exc}")
            return False, None, "step_failed", "Could not read post image from storage"
    elif post_has_image(getattr(post, "image_spec", None)):
        try:
            png_bytes = render_post_image(post.image_spec)
        except Exception as exc:
            logger.error(f"Image rendering failed for post {post.id}: {exc}")
            return False, None, "step_failed", f"Failed to render post image: {str(exc)[:100]}"

    person_urn = (
        conn.provider_account_id
        if str(conn.provider_account_id).startswith("urn:li:")
        else f"urn:li:person:{conn.provider_account_id}"
    )

    http = client or httpx.Client(timeout=30.0)
    should_close_client = client is None

    try:
        image_urn = None
        if png_bytes is not None:
            if len(png_bytes) > MAX_LINKEDIN_IMAGE_BYTES:
                return False, None, "step_failed", "Rendered post image exceeds LinkedIn 20 MB limit"
            image_urn, err_status, err_detail = _upload_image_to_linkedin_with_retry(
                http=http,
                access_token=access_token,
                person_urn=person_urn,
                image_bytes=png_bytes,
                content_type=get_post_image_content_type(getattr(post, "image_spec", None)),
            )
            if not image_urn:
                if err_status == 401:
                    conn.status = "expired"
                    db.commit()
                err_code, mapped_detail = map_linkedin_error(err_status, is_create_post_sent=False)
                return False, None, err_code, err_detail or mapped_detail

        # Step 4: Create the post with escaped commentary (and image + altText if present)
        escaped_caption = escape_little_text(post.caption)
        raw_hashtags = post.hashtags or []
        formatted_tags = " ".join(f"#{t.lstrip('#')}" for t in raw_hashtags if t.strip())
        commentary = f"{escaped_caption}\n\n{formatted_tags}" if formatted_tags else escaped_caption

        alt_text = (
            getattr(post, "image_alt_text", None)
            or (post.image_spec or {}).get("alt_text")
            or (post.image_spec or {}).get("headline")
            or post.topic_title
        )

        try:
            post_res = _create_linkedin_rest_post(
                http=http,
                access_token=access_token,
                person_urn=person_urn,
                commentary=commentary,
                visibility=settings.LINKEDIN_VISIBILITY,
                image_urn=image_urn,
                alt_text=alt_text if image_urn else None,
            )
        except Exception as exc:
            err_code, err_detail = map_linkedin_error(None, is_create_post_sent=True, exc=exc)
            return False, None, err_code, err_detail

        if post_res.status_code == 201:
            external_urn = (
                post_res.headers.get("x-restli-id")
                or post_res.headers.get("X-RestLi-Id")
                or f"urn:li:share:{uuid.uuid4()}"
            )
            # Store external_id right after post creation for idempotency
            pub_row = (
                db.query(PostPublication)
                .filter(
                    PostPublication.post_id == post.id,
                    PostPublication.platform == "linkedin",
                )
                .first()
            )
            if pub_row and (
                isinstance(pub_row, PostPublication)
                or getattr(pub_row, "platform", None) == "linkedin"
            ):
                pub_row.status = "published"
                pub_row.external_id = external_urn
                pub_row.published_at = now_utc
                pub_row.error_code = None
                pub_row.error_detail = None
            post.status = "published"
            db.commit()
            return True, external_urn, None, None

        if post_res.status_code == 401:
            conn.status = "expired"
            db.commit()

        err_code, err_detail = map_linkedin_error(post_res.status_code, is_create_post_sent=True)
        return False, None, err_code, err_detail

    finally:
        if should_close_client:
            http.close()


def publish_direct_post(
    access_token: str,
    provider_account_id: str,
    commentary: str,
    visibility: str,
    image_bytes: Optional[bytes] = None,
    image_content_type: Optional[str] = None,
    alt_text: Optional[str] = None,
    client: Optional[httpx.Client] = None,
) -> str:
    """Publishes commentary and optional image directly from Composer via the shared LinkedIn REST helpers."""
    person_urn = (
        provider_account_id
        if provider_account_id.startswith("urn:li:")
        else f"urn:li:person:{provider_account_id}"
    )

    http = client or httpx.Client(timeout=30.0)
    should_close_client = client is None

    try:
        image_urn = None
        if image_bytes is not None:
            image_urn, err_status, err_detail = _upload_image_to_linkedin_with_retry(
                http=http,
                access_token=access_token,
                person_urn=person_urn,
                image_bytes=image_bytes,
                content_type=image_content_type or "image/png",
            )
            if not image_urn:
                if err_status == 401:
                    raise LinkedInTokenExpiredError("LinkedIn access token is invalid or expired.")
                raise LinkedInApiError(
                    err_detail or "LinkedIn image upload failed.",
                    status_code=err_status,
                )

        try:
            post_res = _create_linkedin_rest_post(
                http=http,
                access_token=access_token,
                person_urn=person_urn,
                commentary=commentary,
                visibility=visibility,
                image_urn=image_urn,
                alt_text=alt_text if image_urn else None,
            )
        except Exception as exc:
            logger.error(f"LinkedIn post creation network error: {exc}")
            raise LinkedInApiError("LinkedIn post creation failed due to network error.")

        if post_res.status_code == 201:
            return (
                post_res.headers.get("x-restli-id")
                or post_res.headers.get("X-RestLi-Id")
                or post_res.headers.get("Location")
                or f"urn:li:share:{uuid.uuid4()}"
            )

        if post_res.status_code == 401:
            raise LinkedInTokenExpiredError("LinkedIn access token is invalid or expired.")

        error_msg = f"LinkedIn post creation failed with status {post_res.status_code}"
        try:
            err_json = post_res.json()
            if "message" in err_json:
                error_msg = err_json["message"]
        except Exception:
            pass

        raise LinkedInApiError(
            error_msg,
            status_code=post_res.status_code,
            response_text=post_res.text[:500],
        )

    finally:
        if should_close_client:
            http.close()
