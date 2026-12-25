-- Adds the Google account id to databases created before it was part of
-- init/01_schema.sql. Idempotent: when the column already exists, the whole
-- ADD COLUMN is skipped, including its UNIQUE constraint.
-- Existing users get NULL, which is filled in at their first Google sign-in.

ALTER TABLE Users ADD COLUMN IF NOT EXISTS google_sub VARCHAR(255) NULL UNIQUE;
