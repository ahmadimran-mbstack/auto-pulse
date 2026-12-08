BEGIN;
SET LOCAL lock_timeout = '5s';

ALTER TABLE posts ADD COLUMN IF NOT EXISTS image_key TEXT;
ALTER TABLE posts ADD COLUMN IF NOT EXISTS image_thumb_key TEXT;
ALTER TABLE posts ADD COLUMN IF NOT EXISTS image_status TEXT DEFAULT 'none';
ALTER TABLE posts ADD COLUMN IF NOT EXISTS image_alt_text TEXT;
ALTER TABLE posts ADD COLUMN IF NOT EXISTS image_log_id UUID;
ALTER TABLE posts ADD COLUMN IF NOT EXISTS slack_file_id TEXT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'fk_posts_image_log_id_image_generation_log'
    ) THEN
        ALTER TABLE posts
            ADD CONSTRAINT fk_posts_image_log_id_image_generation_log
            FOREIGN KEY (image_log_id)
            REFERENCES image_generation_log(id)
            ON DELETE SET NULL;
    END IF;
END $$;

ALTER TABLE test_lab_runs ADD COLUMN IF NOT EXISTS include_image BOOLEAN NOT NULL DEFAULT false;

COMMIT;
