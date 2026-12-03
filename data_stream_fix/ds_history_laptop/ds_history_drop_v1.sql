-- =============================================================================
-- DS 기록 표 지우기 (v1 · 261204) — 되돌리기에서 「쌓인 기록까지 지운다」 를 골랐을 때만 쓴다.
-- ds_history_schema_v1.sql 이 만든 표 아홉 개를 지운다. 임무 이력 표(mission_runs · mission_run_images)는 건드리지 않는다.
-- 적용(WSL 에서 관리자 postgres 로 · ds_history_uninstall_v1.sh --drop-tables 가 부른다):
--   sudo -u postgres psql -X -d mk2 -v ON_ERROR_STOP=1 < /mnt/c/mk2_edge/data_stream_fix/ds_history_laptop/ds_history_drop_v1.sql
-- =============================================================================
SET client_encoding = 'UTF8';
DROP TABLE IF EXISTS
  ds_orch_events, ds_orch_requests, ds_orch_units, ds_node_events,
  ds_resource_nodes, ds_resource_combos, ds_nav_events, ds_tasks, ds_ingest_marks;
-- 확인 — 0 줄이어야 한다
SELECT table_name FROM information_schema.tables WHERE table_name LIKE 'ds\_%' ORDER BY table_name;
