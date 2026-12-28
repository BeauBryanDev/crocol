-- The in-memory search index replaces Chroma Cloud, which closed on
-- 2026-12-22. The 'chroma' target stays valid: its last row is history.
ALTER TABLE ops.sync_state DROP CONSTRAINT sync_state_target_check;
ALTER TABLE ops.sync_state ADD CONSTRAINT sync_state_target_check
    CHECK (target IN ('rag', 'chroma', 'kg', 'search_index')
           OR target LIKE 'spatial\_%' OR target LIKE 'production\_%');
