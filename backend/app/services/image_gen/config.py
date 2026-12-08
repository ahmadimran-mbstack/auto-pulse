"""Single configuration module for AutoPulse image generation."""

import os
from pathlib import Path
from typing import Dict

# Model & rendering defaults (gpt-image-1 was shut down on Oct 23, 2026)
IMAGE_MODEL: str = "gpt-image-2.5-flare"
IMAGE_QUALITY: str = "low"
IMAGE_SIZE: str = "1024x1024"
OUTPUT_SIZE_PX: int = 1080

# Retry & regenerate caps
MAX_ATTEMPTS: int = 2
MAX_REGENERATES_PER_POST: int = 1

# Hard spend safety caps (USD)
BUDGET_CAP_USD: float = 4.50
PER_USER_MONTHLY_CAP_USD: float = float(os.environ.get("IMAGE_PER_USER_MONTHLY_CAP_USD", "0.50"))
WORST_CASE_COST_USD: float = 0.05

# Official OpenAI per-1M-token pricing (USD)
TOKEN_PRICES_PER_MILLION: Dict[str, Dict[str, float]] = {
    "gpt-image-2.5-flare": {
        "text_input": 5.00,
        "image_input": 8.00,
        "image_output": 30.00,
    },
    "gpt-image-2.5-sunburst": {
        "text_input": 5.00,
        "image_input": 8.00,
        "image_output": 30.00,
    },
    "gpt-image-2.6-flare": {
        "text_input": 5.00,
        "image_input": 8.00,
        "image_output": 30.00,
    },
    "gpt-image-2.6-sunburst": {
        "text_input": 5.00,
        "image_input": 8.00,
        "image_output": 30.00,
    },
}

# Output directory for generated images
BACKEND_DIR: Path = Path(__file__).resolve().parent.parent.parent.parent
GENERATED_IMAGES_DIR: Path = BACKEND_DIR / "generated_images"
PROMPT_CACHE_DIR: Path = GENERATED_IMAGES_DIR / "cache"
TEST_CARDS_DIR: Path = GENERATED_IMAGES_DIR / "test_cards"


def is_test_mock_mode() -> bool:
    """Explicit test-only mock guard; NEVER active in production or outside pytest/test env."""
    if os.environ.get("IMAGE_TEST_MODE", "").strip().lower() != "true":
        return False
    app_env = (
        os.environ.get("APP_ENV")
        or os.environ.get("ENVIRONMENT")
        or ""
    ).strip().lower()
    if app_env == "production":
        return False
    return bool(os.environ.get("PYTEST_CURRENT_TEST")) or app_env == "test"


def is_image_live() -> bool:
    """Mock mode is the default; live calls require IMAGE_LIVE=true."""
    value = os.environ.get("IMAGE_LIVE")
    if value is not None:
        return value.strip().lower() == "true"

    from app.core.config import settings

    return settings.IMAGE_LIVE


def get_openai_api_key() -> str:
    """Read OPENAI_API_KEY from the process environment or backend settings."""
    value = os.environ.get("OPENAI_API_KEY")
    if value:
        return value.strip()

    from app.core.config import settings

    return (settings.OPENAI_API_KEY or "").strip()


def get_token_prices(model: str) -> Dict[str, float]:
    """Return per-1M-token prices for a model."""
    return TOKEN_PRICES_PER_MILLION.get(model, TOKEN_PRICES_PER_MILLION[IMAGE_MODEL])
