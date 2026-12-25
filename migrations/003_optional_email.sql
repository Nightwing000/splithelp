-- Lets a group member be added without an email (e.g. "Member 3"), for
-- people who will never sign in. Such a member can't sign in until an email
-- is set. Idempotent: dropping NOT NULL twice is harmless.

ALTER TABLE Users ALTER COLUMN email DROP NOT NULL;
