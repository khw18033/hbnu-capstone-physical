-- =============================================================================
-- DS 기록 — 데이터 스트림(DS)이 파일 · Redis 에 남기던 기록 3 · 4 · 5 · 6 을 PostgreSQL(mk2)에 정식으로 쌓는 표  (v1 · 261204)
-- 임무 이력 표(schema_v2.sql)와 같은 틀: 원본 문서를 통째로 doc(JSONB)에 넣고, 찾을 때 쓰는 칸만 꺼내 둔다.
--
--   DS 의 기록                     읽는 곳                                  표                   한 줄 =
--   3 실행 이력(사건)              Redis orchestration_stream (orch/1)      ds_orch_events       사건 한 건      (event_id)
--   3 실행 이력(요청 · 실행 단위)  state/orchestrator_state.json            ds_orch_requests     요청 하나       (바뀌면 덮어씀)
--                                                                          ds_orch_units        실행 단위 하나  (바뀌면 덮어씀)
--   4 자원 기억(변화)              Redis node_resource_stream (node/1)      ds_node_events       노드 변화 한 건 (Redis 항목 번호)
--   4 자원 기억(지금 값)           state/resource_memory.json               ds_resource_nodes    노드 하나       (덮어씀)
--                                                                          ds_resource_combos   모델 조합 하나  (덮어씀)
--   5 이동 감사                    state/nav_audit.jsonl                    ds_nav_events        한 줄           (줄 내용 해시)
--   6 작업 센터                    state/tasks/<id>/task.json · log.txt     ds_tasks             작업 하나       (바뀌면 덮어씀)
--   (적재기)                       어디까지 읽었나                          ds_ingest_marks
--
-- 왜 DB 에: Redis 는 꺼지면 비고(저장 끔) 스트림은 1000 건이 넘으면 오래된 것부터 지워진다 — 3 의 사건 · 4 의 변화는
--   지금 영구 기록이 없다. resource_memory.json 은 몇 초마다 다시 써진다. 작업 폴더는 「끝난 것 지우기」 로 폴더째 지워진다.
-- 적재기(ds_history_ingester.py)는 DS 의 파일 · Redis 를 읽기만 한다.
-- 공통 규약(통합데이터규약 v2)에 맞추는 일은 나중에 doc 을 풀어 한다 — 그래서 원본을 빠짐없이 doc 에 둔다.
-- 글자 칸은 길이를 두지 않는다(TEXT) — DS 의 이름 · 번호 길이가 바뀌어도 넣기가 멈추지 않게.
--
-- 적용(WSL 에서 관리자 postgres 로 · ds_history_install_v1.sh 가 부른다). 다시 돌려도 된다(IF NOT EXISTS):
--   sudo -u postgres psql -X -d mk2 -v ON_ERROR_STOP=1 < /mnt/c/mk2_edge/data_stream_fix/ds_history_laptop/ds_history_schema_v1.sql
-- 지우기(되돌리기): ds_history_drop_v1.sql
-- =============================================================================

SET client_encoding = 'UTF8';

-- 3 실행 이력 — 사건 (orchestration_stream 의 항목 하나 = 한 줄)
CREATE TABLE IF NOT EXISTS ds_orch_events (
  event_id       TEXT         PRIMARY KEY,        -- orch/1 event_id (기록 한 건마다 고유 — 겹친 기록을 거른다)
  event          TEXT         NOT NULL,           -- requested · cluster_checked · planned · applied · running · stopped · degraded · fallback · replanned · failed
  request_id     TEXT         NOT NULL,           -- 런처에서 한 번 요청한 것
  execution_id   TEXT,                            -- 그 요청을 실제로 띄운 한 번 (정해지기 전이면 NULL)
  mode           TEXT,                            -- k3s | local
  code           TEXT,                            -- 이유 코드 (거절 · 실패 · 낮춤 · 대기에만)
  function_name  TEXT,                            -- 기능 이름 (있을 때만)
  ts             TIMESTAMPTZ,                     -- 기록의 ts (+09:00)
  redis_id       TEXT         NOT NULL,           -- 스트림 항목 번호
  doc            JSONB        NOT NULL,           -- 항목 전체 (request · plan · detail 은 JSON 으로 풀어 둔다)
  ingested_at    TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ds_orch_events_request_idx ON ds_orch_events (request_id);
CREATE INDEX IF NOT EXISTS ds_orch_events_ts_idx      ON ds_orch_events (ts);

-- 3 실행 이력 — 요청 (orchestrator_state.json 의 requests 하나 = 한 줄, 바뀌면 덮어씀)
CREATE TABLE IF NOT EXISTS ds_orch_requests (
  request_id     TEXT         PRIMARY KEY,
  status         TEXT,                            -- requested · planned …
  execution_id   TEXT,
  mode           TEXT,
  doc            JSONB        NOT NULL,           -- requests[<request_id>] 전체 (plan · refused 포함)
  first_seen     TIMESTAMPTZ  NOT NULL DEFAULT now(),
  updated_at     TIMESTAMPTZ  NOT NULL DEFAULT now()
);

-- 3 실행 이력 — 실행 단위 (orchestrator_state.json 의 units 하나 = 한 줄, 바뀌면 덮어씀)
CREATE TABLE IF NOT EXISTS ds_orch_units (
  unit_id        TEXT         PRIMARY KEY,        -- gpu-… · cpu-…
  kind           TEXT,                            -- gpu | cpu
  status         TEXT,                            -- starting · loaded · running · stopped · failed · replaced …
  request_id     TEXT,
  execution_id   TEXT,
  node           TEXT,
  doc            JSONB        NOT NULL,           -- units[<unit_id>] 전체
  first_seen     TIMESTAMPTZ  NOT NULL DEFAULT now(),
  updated_at     TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ds_orch_units_request_idx ON ds_orch_units (request_id);

-- 4 자원 기억 — 노드 변화 (node_resource_stream 의 항목 하나 = 한 줄)
CREATE TABLE IF NOT EXISTS ds_node_events (
  redis_id       TEXT         PRIMARY KEY,        -- 스트림 항목 번호 (node/1 에는 고유 번호 칸이 없다)
  node           TEXT         NOT NULL,
  change         TEXT         NOT NULL,           -- added · removed · ready · not_ready · baseline · service · usage · caps
  role           TEXT,
  source         TEXT,                            -- k3s | local
  ts             TIMESTAMPTZ,
  doc            JSONB        NOT NULL,           -- 항목 전체 (gpu · baseline 은 JSON 으로 풀어 둔다)
  ingested_at    TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ds_node_events_node_ts_idx ON ds_node_events (node, ts);

-- 4 자원 기억 — 지금 값 (resource_memory.json 의 nodes 하나 = 한 줄, 덮어씀)
CREATE TABLE IF NOT EXISTS ds_resource_nodes (
  node           TEXT         PRIMARY KEY,
  doc            JSONB        NOT NULL,           -- nodes[<노드>] 전체 (identity · baseline · caps · thermal · usage · net …)
  first_seen     TIMESTAMPTZ  NOT NULL DEFAULT now(),
  updated_at     TIMESTAMPTZ  NOT NULL DEFAULT now()
);

-- 4 자원 기억 — 지금 값 (resource_memory.json 의 combos 하나 = 한 줄, 덮어씀)
CREATE TABLE IF NOT EXISTS ds_resource_combos (
  combo_key      TEXT         PRIMARY KEY,        -- gpu|… · cost|…
  kind           TEXT,                            -- 열쇠의 첫 토막 (gpu | cost)
  doc            JSONB        NOT NULL,           -- combos[<열쇠>] 전체
  first_seen     TIMESTAMPTZ  NOT NULL DEFAULT now(),
  updated_at     TIMESTAMPTZ  NOT NULL DEFAULT now()
);

-- 5 이동 감사 (nav_audit.jsonl 한 줄 = 한 줄)
CREATE TABLE IF NOT EXISTS ds_nav_events (
  line_hash      TEXT         PRIMARY KEY,        -- 줄 내용의 sha256 (같은 줄을 두 번 넣지 않는다)
  robot          TEXT,
  event          TEXT,
  plan_id        TEXT,
  source         TEXT,
  status         TEXT,
  ts             TIMESTAMPTZ,
  doc            JSONB        NOT NULL,           -- 줄 전체
  ingested_at    TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ds_nav_events_robot_ts_idx ON ds_nav_events (robot, ts);

-- 6 작업 센터 (state/tasks/<id>/task.json 하나 = 한 줄, 바뀌면 덮어씀 — 「끝난 것 지우기」 로 폴더가 지워져도 남는다)
CREATE TABLE IF NOT EXISTS ds_tasks (
  task_id        TEXT         PRIMARY KEY,
  kind           TEXT,                            -- fetch_models · cluster_join · preview_test …
  title          TEXT,
  status         TEXT,                            -- queued · running · done · failed · cancelled
  rc             INTEGER,
  created        TIMESTAMPTZ,
  started        TIMESTAMPTZ,
  ended          TIMESTAMPTZ,
  doc            JSONB        NOT NULL,           -- task.json 전체
  log_tail       TEXT,                            -- log.txt 의 마지막 40줄 (작업 센터 「로그」 기본 꼬리와 같은 길이)
  first_seen     TIMESTAMPTZ  NOT NULL DEFAULT now(),
  updated_at     TIMESTAMPTZ  NOT NULL DEFAULT now()
);

-- 적재기 — 어디까지 읽었나 (redis:<스트림> = 마지막 항목 번호 · file:nav_audit.jsonl = <inode>:<바이트 위치>)
CREATE TABLE IF NOT EXISTS ds_ingest_marks (
  source         TEXT         PRIMARY KEY,
  position       TEXT         NOT NULL,
  updated_at     TIMESTAMPTZ  NOT NULL DEFAULT now()
);

-- 프로그램 계정(mk2_app) — 임무 이력 표와 같게 읽기 · 넣기 · 덮어쓰기만. 지우기(DELETE)는 주지 않는다.
GRANT SELECT, INSERT, UPDATE ON
  ds_orch_events, ds_orch_requests, ds_orch_units, ds_node_events,
  ds_resource_nodes, ds_resource_combos, ds_nav_events, ds_tasks, ds_ingest_marks
TO mk2_app;

-- 확인 — mk2_app 권한이 표마다 INSERT, SELECT, UPDATE 셋이어야 한다 (9줄)
SELECT table_name, string_agg(privilege_type, ', ' ORDER BY privilege_type) AS mk2_app_privileges
FROM information_schema.role_table_grants
WHERE grantee = 'mk2_app' AND table_name LIKE 'ds\_%'
GROUP BY table_name
ORDER BY table_name;
