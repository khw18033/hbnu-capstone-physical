-- =============================================================================
-- DS 기록 확인 (v1 · 261204) — 표마다 줄 수와 마지막으로 들어온 시각, 적재기가 읽은 자리. 읽기만 한다.
-- 실행(Windows cmd 에서):
--   wsl -d Ubuntu-26.04 -u postgres -- psql -X -d mk2 -f /mnt/c/mk2_edge/data_stream_fix/ds_history_laptop/ds_history_check_v1.sql
-- =============================================================================
SET client_encoding = 'UTF8';
SELECT '3 실행 이력 · 사건'       AS what, 'ds_orch_events'     AS tbl, count(*) AS rows, max(ingested_at) AS last_in FROM ds_orch_events
UNION ALL SELECT '3 실행 이력 · 요청',      'ds_orch_requests',   count(*), max(updated_at)  FROM ds_orch_requests
UNION ALL SELECT '3 실행 이력 · 실행 단위', 'ds_orch_units',      count(*), max(updated_at)  FROM ds_orch_units
UNION ALL SELECT '4 자원 기억 · 변화',      'ds_node_events',     count(*), max(ingested_at) FROM ds_node_events
UNION ALL SELECT '4 자원 기억 · 노드',      'ds_resource_nodes',  count(*), max(updated_at)  FROM ds_resource_nodes
UNION ALL SELECT '4 자원 기억 · 모델 조합', 'ds_resource_combos', count(*), max(updated_at)  FROM ds_resource_combos
UNION ALL SELECT '5 이동 감사',             'ds_nav_events',      count(*), max(ingested_at) FROM ds_nav_events
UNION ALL SELECT '6 작업 센터',             'ds_tasks',           count(*), max(updated_at)  FROM ds_tasks;

-- 적재기가 읽은 자리
SELECT source, position, updated_at FROM ds_ingest_marks ORDER BY source;

-- 최근 사건 다섯 (3 실행 이력)
SELECT ts, event, request_id, execution_id, code, left(doc->>'reason', 60) AS reason
FROM ds_orch_events ORDER BY ts DESC NULLS LAST LIMIT 5;
