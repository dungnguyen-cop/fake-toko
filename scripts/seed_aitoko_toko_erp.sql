-- Dataset B: Toko ERP-aligned E2E seed (`aitoko_toko_erp_e2e`)
-- Schema-exact idempotent seed matching Toko constructions (工事親番 + 枝番, 首都圏 / 地方, ≥1億円, AC-27, AC-29/30, carry-over).
-- NEVER run against developer's `aitoko_db`.

DO $$
DECLARE
    v_tokyo_id   uuid;
    v_kanto_id   uuid;
    v_osaka_id   uuid;
    v_tohoku_id  uuid;
    v_site_e00   uuid;
    v_site_o00   uuid;
    v_r1         uuid;
    v_r2         uuid;
    v_r_o1       uuid;
    v_raw_e      bigint;
    v_snap_e     bigint;
    v_raw_o      bigint;
    v_snap_o     bigint;
    v_run_id     uuid := gen_random_uuid();
    v_f1         uuid;
    v_f2         uuid;
    v_f3         uuid;
    v_f4         uuid;
    v_admin_id   uuid;
    v_tax_ver    text;
    v_eq_axis    text;
    v_eq_key     text;
    v_ev_axis    text;
    v_ev_key     text;
    v_ju_axis    text;
    v_ju_key     text;
BEGIN
    -- Branches (slug, name, position)
    INSERT INTO branches (slug, name, position) VALUES ('tokyo', '東京支社', 1) ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name RETURNING id INTO v_tokyo_id;
    INSERT INTO branches (slug, name, position) VALUES ('kanto', '関東支社', 2) ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name RETURNING id INTO v_kanto_id;
    INSERT INTO branches (slug, name, position) VALUES ('osaka', '大阪支社', 3) ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name RETURNING id INTO v_osaka_id;
    INSERT INTO branches (slug, name, position) VALUES ('tohoku', '東北支社', 4) ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name RETURNING id INTO v_tohoku_id;

    -- Sites: Tokyo 25東0123-00 (首都圏) & Osaka 25阪0789-00 (地方)
    INSERT INTO sites (slug, name, branch_id, main_work_no, collect, start_on)
    VALUES ('25e0123-00', '東京駅前再開発ビル電気設備工事', v_tokyo_id, '25東0123', true, '2026-01-10')
    ON CONFLICT (slug) DO UPDATE SET main_work_no = EXCLUDED.main_work_no, branch_id = EXCLUDED.branch_id
    RETURNING id INTO v_site_e00;

    INSERT INTO sites (slug, name, branch_id, main_work_no, collect, start_on)
    VALUES ('25o0789-00', '梅田メディカルタワー電気工事', v_osaka_id, '25阪0789', true, '2026-01-15')
    ON CONFLICT (slug) DO UPDATE SET main_work_no = EXCLUDED.main_work_no, branch_id = EXCLUDED.branch_id
    RETURNING id INTO v_site_o00;

    -- S+ Jobs / Folders / Blueprints / Annotations
    INSERT INTO splus_jobs (id, job_name, status, splus_created_at, splus_updated_at, raw)
    VALUES
        (9101, '25東0123 東京駅前再開発ビル', 1, '2026-01-10 09:00:00', '2026-12-26 07:00:00', '{}'::jsonb),
        (9201, '25阪0789 梅田メディカルタワー', 1, '2026-01-15 09:00:00', '2026-12-26 07:00:00', '{}'::jsonb)
    ON CONFLICT (id) DO NOTHING;

    INSERT INTO splus_folders (job_id, id, name, has_children, blueprint_count, hidden, is_trashed, raw)
    VALUES
        (9101, 910101, '2F', false, 1, false, false, '{}'::jsonb),
        (9201, 920101, '3F', false, 1, false, false, '{}'::jsonb)
    ON CONFLICT (job_id, id) DO NOTHING;

    INSERT INTO splus_blueprints (job_id, id, folder_id, title, is_trashed, raw)
    VALUES
        (9101, 9101011, 910101, '2F 照明平面図', false, '{}'::jsonb),
        (9201, 9201011, 920101, '3F 動力平面図', false, '{}'::jsonb)
    ON CONFLICT (job_id, id) DO NOTHING;

    INSERT INTO splus_annotations (job_id, id, blueprint_id, title, hidden, raw)
    VALUES
        (9101, 910101101, 9101011, '2F 執務室A', 0, '{}'::jsonb),
        (9201, 920101101, 9201011, '3F ナースステーション', 0, '{}'::jsonb)
    ON CONFLICT (job_id, id) DO NOTHING;

    -- External links (process + splus)
    INSERT INTO site_external_links (site_id, system, external_key, state, splus_job_id, evidence)
    VALUES
        (v_site_e00, 'process', '25東0123-00', 'confirmed', NULL, 'Toko ERP 25東0123-00 (振替元 24東9876)'),
        (v_site_e00, 'splus', '9101', 'confirmed', 9101, 'Toko ERP S+ link'),
        (v_site_o00, 'process', '25阪0789-00', 'confirmed', NULL, 'Toko ERP 25阪0789-00'),
        (v_site_o00, 'splus', '9201', 'confirmed', 9201, 'Toko ERP S+ link')
    ON CONFLICT DO NOTHING;

    -- Confirmed inspection rounds (AC-29/30: pending schedule below must NOT appear in v_inspection_round)
    INSERT INTO inspection_rounds (site_id, type, start_on, end_on, status, source, process_id)
    VALUES (v_site_e00, '中間検査', '2026-10-15', '2026-10-15', 'done', 'csv', 'PROC-25E0123-00-01')
    RETURNING id INTO v_r1;

    INSERT INTO inspection_rounds (site_id, type, start_on, end_on, status, source, process_id)
    VALUES (v_site_e00, '中間検査', '2026-11-18', '2026-11-18', 'planned', 'csv', 'PROC-25E0123-00-05')
    RETURNING id INTO v_r2;

    INSERT INTO inspection_rounds (site_id, type, start_on, end_on, status, source, process_id)
    VALUES (v_site_o00, '中間検査', '2026-10-20', '2026-10-20', 'done', 'csv', 'PROC-25O0789-00-01')
    RETURNING id INTO v_r_o1;

    INSERT INTO inspection_pending (site_id, type, month, part, process_id)
    VALUES (v_site_e00, '竣工検査', '2027-03', '下旬', 'PROC-25E0123-00-37');

    -- Raw versions + snapshots
    INSERT INTO splus_raw_versions (resource, source_id, content_hash, payload, source_updated_raw, first_run_id, job_id)
    VALUES ('remainings_snapshot', 910101101, decode(repeat('a', 64), 'hex'), '[]'::jsonb, '2026-12-26 07:00:00', v_run_id, 9101)
    RETURNING id INTO v_raw_e;

    INSERT INTO splus_annotation_snapshots (job_id, annotation_id, run_id, raw_version_id, content_hash, id_set_hash, remaining_count, image_count, status)
    VALUES (9101, 910101101, v_run_id, v_raw_e, decode(repeat('a', 64), 'hex'), decode(repeat('b', 64), 'hex'), 3, 0, 'current')
    RETURNING id INTO v_snap_e;

    INSERT INTO splus_raw_versions (resource, source_id, content_hash, payload, source_updated_raw, first_run_id, job_id)
    VALUES ('remainings_snapshot', 920101101, decode(repeat('c', 64), 'hex'), '[]'::jsonb, '2026-12-26 07:00:00', v_run_id, 9201)
    RETURNING id INTO v_raw_o;

    INSERT INTO splus_annotation_snapshots (job_id, annotation_id, run_id, raw_version_id, content_hash, id_set_hash, remaining_count, image_count, status)
    VALUES (9201, 920101101, v_run_id, v_raw_o, decode(repeat('c', 64), 'hex'), decode(repeat('d', 64), 'hex'), 1, 0, 'current')
    RETURNING id INTO v_snap_o;

    INSERT INTO splus_remainings (snapshot_id, splus_id, icon_no, status, place_str, unit_name, floor_name, category_name, rectification, is_confirmed, splus_created_at, splus_updated_at, raw)
    VALUES
        (v_snap_e, 910101, 1, 1, '照明器具カバー取付未施工', '執務室A', '2F', '電気', 'カバー取付', false, now() - interval '2 day', now(), '{"comment":"照明器具カバー取付未施工"}'::jsonb),
        (v_snap_e, 910102, 2, 1, '=SUM(A1) 接地線テプラ未貼付', '電気室', '1F', '電気', '銘板貼付', false, now() - interval '2 day', now(), '{"comment":"=SUM(A1) 接地線テプラ未貼付"}'::jsonb),
        (v_snap_e, 910103, 3, 2, 'ケーブル支持間隔不備', 'EPS', '2F', '電気', 'サドル追加', true, now() - interval '2 day', now(), '{"comment":"ケーブル支持間隔不備"}'::jsonb),
        (v_snap_o, 920101, 1, 1, 'ナースコール表示灯点灯不良', 'ナースステーション', '3F', '弱電', '配線再接続', false, now() - interval '1 day', now(), '{"comment":"ナースコール表示灯点灯不良"}'::jsonb)
    ON CONFLICT DO NOTHING;

    INSERT INTO findings (source, site_id, job_id, annotation_id, fingerprint, current_splus_id, current_snapshot_id, gate_state, lifecycle_state, identity_status, parent_status, match_kind, content_hash, text_hash, registered_at, updated_at)
    VALUES ('splus', v_site_e00, 9101, 910101101, decode('1111111111111111', 'hex'), 910101, v_snap_e, 'active', 'live', 'confirmed', 'ok', 'exact', decode(repeat('1', 64), 'hex'), decode(repeat('2', 64), 'hex'), now() - interval '2 day', now())
    RETURNING id INTO v_f1;

    INSERT INTO findings (source, site_id, job_id, annotation_id, fingerprint, current_splus_id, current_snapshot_id, gate_state, lifecycle_state, identity_status, parent_status, match_kind, content_hash, text_hash, registered_at, updated_at)
    VALUES ('splus', v_site_e00, 9101, 910101101, decode('2222222222222222', 'hex'), 910102, v_snap_e, 'active', 'live', 'confirmed', 'ok', 'exact', decode(repeat('3', 64), 'hex'), decode(repeat('4', 64), 'hex'), now() - interval '2 day', now())
    RETURNING id INTO v_f2;

    INSERT INTO findings (source, site_id, job_id, annotation_id, fingerprint, current_splus_id, current_snapshot_id, gate_state, lifecycle_state, identity_status, parent_status, match_kind, content_hash, text_hash, registered_at, updated_at)
    VALUES ('splus', v_site_e00, 9101, 910101101, decode('3333333333333333', 'hex'), 910103, v_snap_e, 'active', 'live', 'confirmed', 'ok', 'exact', decode(repeat('5', 64), 'hex'), decode(repeat('6', 64), 'hex'), now() - interval '2 day', now())
    RETURNING id INTO v_f3;

    INSERT INTO findings (source, site_id, job_id, annotation_id, fingerprint, current_splus_id, current_snapshot_id, gate_state, lifecycle_state, identity_status, parent_status, match_kind, content_hash, text_hash, registered_at, updated_at)
    VALUES ('splus', v_site_o00, 9201, 920101101, decode('4444444444444444', 'hex'), 920101, v_snap_o, 'active', 'live', 'confirmed', 'ok', 'exact', decode(repeat('7', 64), 'hex'), decode(repeat('8', 64), 'hex'), now() - interval '1 day', now())
    RETURNING id INTO v_f4;

    UPDATE splus_remainings SET finding_id = v_f1 WHERE splus_id = 910101;
    UPDATE splus_remainings SET finding_id = v_f2 WHERE splus_id = 910102;
    UPDATE splus_remainings SET finding_id = v_f3 WHERE splus_id = 910103;
    UPDATE splus_remainings SET finding_id = v_f4 WHERE splus_id = 920101;

    INSERT INTO finding_qc (finding_id, equipment, event, judgement, cause, cause_state, review, confidence, updated_at)
    VALUES
        (v_f1, '照明器具', '未施工', '是正必要', '確認不足', 'ai', 'confirmed', 0.94, now()),
        (v_f2, '分電盤', '表示不備', '是正必要', '要確認', 'needs_check', 'waiting', 0.72, now()),
        (v_f3, '配線・ケーブル', '支持不備', '是正必要', '施工不良', 'human', 'confirmed', 0.98, now()),
        (v_f4, '弱電設備', '作動不良', '是正必要', '確認不足', 'ai', 'waiting', 0.85, now())
    ON CONFLICT (finding_id) DO NOTHING;

    -- Carry-over: v_f1 belongs to BOTH r1 (remaining flag) and r2 (waiting recheck) -> row_count = 5, unique_findings = 4!
    INSERT INTO inspection_memberships (inspection_id, finding_id, basis, origin_round_id)
    VALUES
        (v_r1, v_f1, 'period', NULL),
        (v_r2, v_f1, 'carry', v_r1),
        (v_r1, v_f2, 'period', NULL),
        (v_r1, v_f3, 'period', NULL),
        (v_r_o1, v_f4, 'period', NULL)
    ON CONFLICT DO NOTHING;

    INSERT INTO inspection_remaining_flags (inspection_id, finding_id, label_at_first_flag)
    VALUES (v_r1, v_f1, '残工事')
    ON CONFLICT DO NOTHING;

    INSERT INTO inspection_carries (finding_id, from_round_id, to_round_id, source_flag_label, status)
    VALUES (v_f1, v_r1, v_r2, '残工事', 'waiting')
    ON CONFLICT DO NOTHING;

    INSERT INTO report_selections (inspection_id, finding_id, selected, reason)
    VALUES (v_r1, v_f3, true, '主要指摘')
    ON CONFLICT DO NOTHING;

    -- Seed dictionary row using existing taxonomy version/values when available
    SELECT version INTO v_tax_ver FROM taxonomy_versions ORDER BY seq DESC LIMIT 1;
    SELECT axis, key INTO v_eq_axis, v_eq_key FROM taxonomy_values WHERE axis = 'equipment' ORDER BY sort_order LIMIT 1;
    SELECT axis, key INTO v_ev_axis, v_ev_key FROM taxonomy_values WHERE axis = 'event' ORDER BY sort_order LIMIT 1;
    SELECT axis, key INTO v_ju_axis, v_ju_key FROM taxonomy_values WHERE axis = 'judgement' ORDER BY sort_order LIMIT 1;
    IF v_tax_ver IS NOT NULL AND v_eq_key IS NOT NULL THEN
        INSERT INTO dict_sentences (
            origin, text_raw, text_norm, text_norm_hash, normalization_version, taxonomy_version,
            equipment, event, judgement,
            approval_status, occurrence_count, version
        ) VALUES (
            'customer_confirmed',
            '照明器具カバー取付未施工',
            text_norm_v3('照明器具カバー取付未施工'),
            sha256(convert_to(text_norm_v3('照明器具カバー取付未施工'), 'UTF8')),
            'text-normalization-v3',
            v_tax_ver,
            v_eq_key,
            v_ev_key,
            v_ju_key,
            'approved',
            12,
            1
        ) ON CONFLICT DO NOTHING;
    END IF;

    -- Handoff contract v1
    SELECT id INTO v_admin_id FROM users WHERE username = 'admin' LIMIT 1;
    INSERT INTO handoff_contract_versions (
        version, destination, reader_role, frequency, mode, file_name_pattern,
        encoding, schema_version, retention_days, datasets, changed_fields, saved_by
    ) VALUES (
        1,
        's3://aitoko-outbound/toko/',
        'toko-integration-reader',
        'daily_0700',
        'diff_weekly_full',
        '{dataset}_{yyyymmdd}_{jobId}.csv',
        'utf8_bom',
        'v1',
        90,
        ARRAY['v_shiteki','v_site_summary','v_inspection_round','v_review_queue','v_dictionary'],
        ARRAY['destination','readerRole','frequency','mode','fileNamePattern','encoding','schemaVersion','retentionDays','datasets'],
        v_admin_id
    ) ON CONFLICT (version) DO NOTHING;
END $$;
