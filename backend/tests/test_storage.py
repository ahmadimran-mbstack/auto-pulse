from app.services.storage import S3StorageBackend


class PresignClient:
    def __init__(self):
        self.call = None

    def generate_presigned_url(self, operation, Params, ExpiresIn):
        self.call = (operation, Params, ExpiresIn)
        return "https://storage.example/signed"


def test_presigned_get_uses_attachment_by_default():
    storage = S3StorageBackend.__new__(S3StorageBackend)
    storage.bucket = "test-bucket"
    storage.client = PresignClient()

    url = storage.presigned_get("documents/original", filename="report.pdf")

    assert url == "https://storage.example/signed"
    assert storage.client.call == (
        "get_object",
        {
            "Bucket": "test-bucket",
            "Key": "documents/original",
            "ResponseContentDisposition": 'attachment; filename="report.pdf"',
        },
        300,
    )


def test_presigned_get_supports_inline_video_playback():
    storage = S3StorageBackend.__new__(S3StorageBackend)
    storage.bucket = "test-bucket"
    storage.client = PresignClient()

    url = storage.presigned_get(
        "demo-videos/playground.webm", filename="playground.webm", inline=True
    )

    assert url == "https://storage.example/signed"
    assert storage.client.call == (
        "get_object",
        {
            "Bucket": "test-bucket",
            "Key": "demo-videos/playground.webm",
            "ResponseContentDisposition": 'inline; filename="playground.webm"',
        },
        300,
    )
