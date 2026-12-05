# Pemetaan Fungsi → File Target

Dibuat otomatis dari nama fungsi di `bot.py`, `postgres_store.py`, `web_app.py` (5 Des 2026).
Klasifikasi berbasis nama: tinjau sebelum memindah. File di `docs/STRUKTUR_GITA.md` yang ditandai "pecah" dibagi lagi saat migrasi.

## gita/admin/repository.py — 2 fungsi, ±87 baris

- `insert_bot_log (postgres_store.py)`
- `fetch_bot_logs (postgres_store.py)`

## gita/admin/service.py — 9 fungsi, ±538 baris

- `mark_db_read_error (bot.py)`
- `mark_db_write_error (bot.py)`
- `is_transient_google_sheet_error (bot.py)`
- `is_google_sheet_quota_error (bot.py)`
- `build_owner_chat_ids (bot.py)`
- `get_primary_owner_chat_id (bot.py)`
- `launch_restart_script (bot.py)`
- `build_application (bot.py)`
- `main (bot.py)`

## gita/admin/telegram.py — 11 fungsi, ±323 baris

- `restart_service_command (bot.py)`
- `log_bot_usage (bot.py)`
- `start (bot.py)`
- `ping (bot.py)`
- `menu_command (bot.py)`
- `is_owner_user (bot.py)`
- `kirim_file_command (bot.py)`
- `is_primary_owner_user (bot.py)`
- `broadcast_job (bot.py)`
- `idgroup (bot.py)`
- `handle_error (bot.py)`

## gita/admin/web.py — 8 fungsi, ±310 baris

- `build_command_actions (web_app.py)`
- `build_command_result (web_app.py)`
- `run_command_action (web_app.py)`
- `build_empty_log_monitor_overview (web_app.py)`
- `build_log_monitor_overview (web_app.py)`
- `_owner_delete_allowed (web_app.py)`
- `command_center_page (web_app.py)`
- `log_monitor_page (web_app.py)`

## gita/assistant/repository.py — 1 fungsi, ±49 baris

- `fetch_bima_kpro_report_revision (postgres_store.py)`

## gita/assistant/service.py — 39 fungsi, ±905 baris

- `get_ops_vision_provider (bot.py)`
- `analyze_ops_image_with_live_ai (bot.py)`
- `build_ops_vision_prompt (bot.py)`
- `build_ops_repeat_request_ai_assessment (bot.py)`
- `get_drive_access_token (bot.py)`
- `search_google_drive_items (bot.py)`
- `build_drive_item_web_link (bot.py)`
- `download_drive_item_bytes (bot.py)`
- `extract_drive_item_text (bot.py)`
- `find_drive_document_items (bot.py)`
- `question_requests_drive_reading (bot.py)`
- `build_drive_document_context (bot.py)`
- `build_ai_drive_document_message (bot.py)`
- `build_ai_drive_search_message (bot.py)`
- `is_real_ai_enabled (bot.py)`
- `get_live_ai_provider (bot.py)`
- `get_live_ai_model (bot.py)`
- `get_live_ai_base_url (bot.py)`
- `get_live_ai_provider_label (bot.py)`
- `set_last_ai_error (bot.py)`
- `get_last_ai_error (bot.py)`
- `build_ai_diagnostic_message (bot.py)`
- `sanitize_ai_question (bot.py)`
- `format_live_ai_message (bot.py)`
- `clear_ai_conversation (bot.py)`
- `build_ai_conversation_key (bot.py)`
- `extract_openai_text (bot.py)`
- `get_ai_system_instructions (bot.py)`
- `build_live_ai_context_prompt (bot.py)`
- `append_ai_message_history (bot.py)`
- `call_ollama_live_ai (bot.py)`
- `call_openai_live_ai (bot.py)`
- `build_ai_help_message (bot.py)`
- `build_ai_teknisi_profile_message (bot.py)`
- `build_ai_evident_message (bot.py)`
- `build_ai_group_members_message (bot.py)`
- `build_ai_sto_members_message (bot.py)`
- `build_local_ai_response (bot.py)`
- `build_ai_response (bot.py)`

## gita/assistant/telegram.py — 3 fungsi, ±55 baris

- `ai_command (bot.py)`
- `ai_reset_command (bot.py)`
- `ai_diag_command (bot.py)`

## gita/assistant/web.py — 2 fungsi, ±64 baris

- `append_ai_chat_message (web_app.py)`
- `ai_page (web_app.py)`

## gita/attendance/jobs.py — 10 fungsi, ±203 baris

- `infer_stream_from_real_job (bot.py)`
- `send_briefing_personal_reminders (bot.py)`
- `send_briefing_initial_reminder (bot.py)`
- `send_briefing_final_reminder (bot.py)`
- `send_briefing_group_recap (bot.py)`
- `deliver_attendance_notifications (bot.py)`
- `_deliver_attendance_notifications (bot.py)`
- `scheduled_attendance_control (bot.py)`
- `send_group_reminder (bot.py)`
- `send_personal_reminder_job (bot.py)`

## gita/attendance/repository.py — 18 fungsi, ±665 baris

- `insert_attendance (postgres_store.py)`
- `_attendance_row_to_dict (postgres_store.py)`
- `fetch_attendance_for_date (postgres_store.py)`
- `fetch_attendance_between_dates (postgres_store.py)`
- `fetch_latest_attendance (postgres_store.py)`
- `fetch_recent_attendance_for_name (postgres_store.py)`
- `fetch_briefing_attendance_for_date (postgres_store.py)`
- `upsert_briefing_attendance (postgres_store.py)`
- `briefing_evidence_exists (postgres_store.py)`
- `get_attendance_by_date (postgres_store.py)`
- `insert_attendance_file (postgres_store.py)`
- `fetch_latest_integration_runs (postgres_store.py)`
- `fetch_latest_integration_jobs (postgres_store.py)`
- `fetch_latest_integration_data_rows (postgres_store.py)`
- `get_latest_success_integration_run (postgres_store.py)`
- `upsert_jadwal_kehadiran_entry (postgres_store.py)`
- `fetch_jadwal_kehadiran_for_month (postgres_store.py)`
- `_latest_integration_family_rows (postgres_store.py)`

## gita/attendance/service.py — 82 fungsi, ±2211 baris

- `get_rekap_sheet (bot.py)`
- `get_jadwal_kehadiran_sheet (bot.py)`
- `refresh_rekap_sheet (bot.py)`
- `refresh_jadwal_kehadiran_sheet (bot.py)`
- `rekap_sheet_call (bot.py)`
- `async_rekap_sheet_call (bot.py)`
- `jadwal_kehadiran_sheet_call (bot.py)`
- `normalize_real_job_label (bot.py)`
- `load_form_absen_values_cache (bot.py)`
- `save_form_absen_values_cache (bot.py)`
- `append_form_absen_values_cache (bot.py)`
- `get_telegram_columns_from_form (bot.py)`
- `get_pending_sto_options (bot.py)`
- `get_pending_sto_options_async (bot.py)`
- `get_pending_service_area_options (bot.py)`
- `get_pending_service_area_options_async (bot.py)`
- `parse_day_number (bot.py)`
- `find_rekap_layout (bot.py)`
- `find_rekap_row (bot.py)`
- `get_rekap_status_code (bot.py)`
- `get_layout_cell_value (bot.py)`
- `get_original_layout_cell_value (bot.py)`
- `set_layout_cell_value (bot.py)`
- `batch_update_rekap_cells (bot.py)`
- `update_rekap_meta (bot.py)`
- `update_rekap_for_status (bot.py)`
- `build_form_status_lookup (bot.py)`
- `sync_absent_to_rekap (bot.py)`
- `safe_sync_absent_to_rekap (bot.py)`
- `build_job_real_groups (bot.py)`
- `build_job_real_attendance_stats (bot.py)`
- `find_latest_download_files (bot.py)`
- `build_log_row_from_headers (bot.py)`
- `format_log_sheet_headers (bot.py)`
- `ensure_jadwal_kehadiran_sheet_headers (bot.py)`
- `format_jadwal_kehadiran_sheet_headers (bot.py)`
- `build_jadwal_kehadiran_payload_from_db_row (bot.py)`
- `get_jadwal_kehadiran_headers_and_rows_from_sheet (bot.py)`
- `get_jadwal_kehadiran_headers_and_rows (bot.py)`
- `normalize_jadwal_status (bot.py)`
- `format_rupiah (bot.py)`
- `format_display_value (bot.py)`
- `get_attachment_display_name (bot.py)`
- `build_submit_success_message (bot.py)`
- `build_row_from_headers (bot.py)`
- `get_evident_column_index (bot.py)`
- `get_tanggal_absen_column_index (bot.py)`
- `get_timestamp_column_index (bot.py)`
- `get_status_absen_column_index (bot.py)`
- `get_keterangan_column_index (bot.py)`
- `get_stream_column_index (bot.py)`
- `find_first_empty_row (bot.py)`
- `is_duplicate_evident (bot.py)`
- `get_telegram_user_absen_for_date (bot.py)`
- `is_duplicate_telegram_user_on_same_date (bot.py)`
- `is_late_submission (bot.py)`
- `build_late_ranking (bot.py)`
- `get_absen_today_map (bot.py)`
- `get_absen_today_map_async (bot.py)`
- `get_telegram_user_absen_for_date_async (bot.py)`
- `is_duplicate_telegram_user_on_same_date_async (bot.py)`
- `async_update_rekap_for_status (bot.py)`
- `get_target_absen_date (bot.py)`
- `build_absen_stats (bot.py)`
- `format_remaining_time (bot.py)`
- `build_reminder_message (bot.py)`
- `build_pretty_reminder_message (bot.py)`
- `build_pretty_belum_absen_message (bot.py)`
- `build_pretty_rekap_absen_message (bot.py)`
- `build_pretty_rekap_telat_message (bot.py)`
- `build_status_saya_message (bot.py)`
- `build_leaderboard_message (bot.py)`
- `build_riwayat_saya_message (bot.py)`
- `find_form_column_index (bot.py)`
- `build_personal_belum_absen_message (bot.py)`
- `send_personal_belum_absen_reminders (bot.py)`
- `_split_briefing_detail_messages (bot.py)`
- `build_briefing_recap_message (bot.py)`
- `load_briefing_group_message_refs (bot.py)`
- `save_briefing_group_message_refs (bot.py)`
- `upsert_briefing_group_message (bot.py)`
- `register_reminder_jobs (bot.py)`

## gita/attendance/telegram.py — 20 fungsi, ±652 baris

- `activity_attendance_command (bot.py)`
- `briefing_start (bot.py)`
- `briefing_evidence_submit (bot.py)`
- `isi (bot.py)`
- `pilih_keterangan (bot.py)`
- `isi_kendala_freetext (bot.py)`
- `isi_pending_sto (bot.py)`
- `isi_pending_service_area (bot.py)`
- `pilih_stream (bot.py)`
- `simpan_evident (bot.py)`
- `batal (bot.py)`
- `status_saya (bot.py)`
- `leaderboard_command (bot.py)`
- `riwayat_saya (bot.py)`
- `belum_absen (bot.py)`
- `rekap_absen (bot.py)`
- `rekap_telat (bot.py)`
- `sync_rekap_manual (bot.py)`
- `send_group_submission_result (bot.py)`
- `test_reminder (bot.py)`

## gita/attendance/web.py — 20 fungsi, ±675 baris

- `build_empty_absen_stats (web_app.py)`
- `is_late_attendance_row (web_app.py)`
- `format_data_field_label (web_app.py)`
- `build_db_job_real_attendance_stats (web_app.py)`
- `build_db_absen_stats (web_app.py)`
- `build_web_absen_stats (web_app.py)`
- `build_briefing_real_job_overview (web_app.py)`
- `build_empty_jadwal_kehadiran_overview (web_app.py)`
- `format_watchdog_results (web_app.py)`
- `send_group_reminder_from_web (web_app.py)`
- `build_attendance_trend (web_app.py)`
- `build_db_attendance_trend (web_app.py)`
- `build_attendance_heatmap (web_app.py)`
- `build_web_late_ranking (web_app.py)`
- `build_jadwal_kehadiran_overview (web_app.py)`
- `db_attendance_to_web_entry (web_app.py)`
- `build_recent_attendance (web_app.py)`
- `briefing_reason_update (web_app.py)`
- `jadwal_kehadiran_page (web_app.py)`
- `schedule_edit (web_app.py)`

## gita/bima/jobs.py — 5 fungsi, ±275 baris

- `_send_wfm_auto_download_unlocked (bot.py)`
- `send_wfm_auto_download (bot.py)`
- `keep_wfm_session_alive (bot.py)`
- `process_manual_wfm_sync_jobs (bot.py)`
- `process_bima_hybrid_job (bot.py)`

## gita/bima/repository.py — 1 fungsi, ±5 baris

- `_prefer_bima_identity (postgres_store.py)`

## gita/bima/service.py — 24 fungsi, ±511 baris

- `reporting_wfm_sync_date_range (bot.py)`
- `wfm_exclusive_end_date (bot.py)`
- `get_wfm_download_dir (bot.py)`
- `build_wfm_target_chat_ids (bot.py)`
- `normalize_wfm_sheet_cell (bot.py)`
- `is_empty_wfm_row (bot.py)`
- `load_wfm_xlsx_values (bot.py)`
- `get_wfm_gsheet_worksheet (bot.py)`
- `sync_wfm_download_to_gsheet (bot.py)`
- `sync_wfm_download_to_gsheet_async (bot.py)`
- `build_wfm_gsheet_caption_line (bot.py)`
- `parse_wfm_command_args (bot.py)`
- `run_wfm_download (bot.py)`
- `run_wfm_session_keepalive (bot.py)`
- `run_wfm_download_exclusive (bot.py)`
- `run_wfm_session_keepalive_exclusive (bot.py)`
- `send_wfm_document (bot.py)`
- `build_wfm_download_caption (bot.py)`
- `append_wfm_gsheet_status_to_caption (bot.py)`
- `bima_download_health (bot.py)`
- `check_bima_session_state (bot.py)`
- `record_bima_auto_cycle (bot.py)`
- `bima_auto_download_slots (bot.py)`
- `bima_scheduled_account (bot.py)`

## gita/bima/telegram.py — 4 fungsi, ±116 baris

- `download_wfm_command (bot.py)`
- `_download_wfm_for_owner (bot.py)`
- `bima_status_command (bot.py)`
- `bima_account_command (bot.py)`

## gita/bima/web.py — 1 fungsi, ±10 baris

- `bima_download_status_api (web_app.py)`

## gita/config.py — 8 fungsi, ±85 baris

- `parse_env_bool (bot.py)`
- `parse_env_int (bot.py)`
- `parse_env_int_tuple (bot.py)`
- `parse_env_hour_tuple (bot.py)`
- `_env_value (postgres_store.py)`
- `_env_bool (postgres_store.py)`
- `_env_int (postgres_store.py)`
- `_schema_name (postgres_store.py)`

## gita/ffg/jobs.py — 3 fungsi, ±197 baris

- `process_ffg_cycle_report_jobs (bot.py)`
- `schedule_ffg_continuous_measurements (bot.py)`
- `process_ffg_los_alert_jobs (bot.py)`

## gita/ffg/repository.py — 16 fungsi, ±1166 baris

- `get_ffg_monitoring_settings (postgres_store.py)`
- `update_ffg_monitoring_settings (postgres_store.py)`
- `_ffg_candidate_scope (postgres_store.py)`
- `fetch_ffg_measurement_control (postgres_store.py)`
- `enqueue_ffg_measurement_jobs (postgres_store.py)`
- `schedule_ffg_continuous_cycle (postgres_store.py)`
- `ffg_auth_recovery_status (postgres_store.py)`
- `enqueue_ffg_cycle_report_if_complete (postgres_store.py)`
- `ffg_daily_report_delivery_allowed (postgres_store.py)`
- `checkpoint_ffg_report_delivery (postgres_store.py)`
- `fetch_ffg_cycle_report (postgres_store.py)`
- `persist_ffg_measurement_results (postgres_store.py)`
- `fetch_ffg_los_alert_detail (postgres_store.py)`
- `pause_ffg_measurement_job (postgres_store.py)`
- `resume_ffg_measurement_jobs (postgres_store.py)`
- `fetch_ffg_warranty_dashboard (postgres_store.py)`

## gita/ffg/service.py — 7 fungsi, ±528 baris

- `_ffg_scope_label (bot.py)`
- `_ffg_duration_label (bot.py)`
- `build_ffg_completion_caption (bot.py)`
- `render_ffg_completion_image (bot.py)`
- `capture_ffg_dashboard_image (bot.py)`
- `build_ffg_completion_workbook (bot.py)`
- `build_ffg_los_alert_caption (bot.py)`

## gita/ffg/web.py — 10 fungsi, ±446 baris

- `ffg_warranty_page (web_app.py)`
- `enqueue_ffg_warranty_measurement (web_app.py)`
- `update_ffg_warranty_monitoring (web_app.py)`
- `_ffg_detail_dashboard (web_app.py)`
- `_ffg_json_value (web_app.py)`
- `ffg_warranty_details (web_app.py)`
- `_ffg_signal_status (web_app.py)`
- `_build_ffg_excel_workbook_legacy (web_app.py)`
- `_build_ffg_excel_workbook (web_app.py)`
- `ffg_warranty_details_excel (web_app.py)`

## gita/integrations/jobs.py — 1 fungsi, ±10 baris

- `storage_cleanup_job (bot.py)`

## gita/integrations/repository.py — 14 fungsi, ±691 baris

- `insert_integration_run (postgres_store.py)`
- `enqueue_integration_job (postgres_store.py)`
- `claim_integration_job (postgres_store.py)`
- `heartbeat_integration_job (postgres_store.py)`
- `complete_integration_job (postgres_store.py)`
- `fail_integration_job (postgres_store.py)`
- `recover_stale_integration_jobs (postgres_store.py)`
- `fetch_integration_runs (postgres_store.py)`
- `get_integration_run (postgres_store.py)`
- `fetch_integration_data_rows (postgres_store.py)`
- `replace_integration_data_rows (postgres_store.py)`
- `clear_previous_integration_runs (postgres_store.py)`
- `fetch_previous_integration_row_count (postgres_store.py)`
- `cleanup_integration_data_rows (postgres_store.py)`

## gita/integrations/service.py — 11 fungsi, ±238 baris

- `download_file_source (bot.py)`
- `normalize_table_rows (bot.py)`
- `looks_like_html_table (bot.py)`
- `load_html_table_values (bot.py)`
- `persist_integration_values_to_db (bot.py)`
- `persist_integration_values_to_db_async (bot.py)`
- `cleanup_local_download_files (bot.py)`
- `cleanup_integration_data_storage (bot.py)`
- `run_storage_cleanup (bot.py)`
- `normalize_table_values_for_image (bot.py)`
- `trim_empty_table_edges (bot.py)`

## gita/integrations/telegram.py — 1 fungsi, ±20 baris

- `cleanup_storage_command (bot.py)`

## gita/integrations/web.py — 2 fungsi, ±129 baris

- `build_integration_detail_overview (web_app.py)`
- `integration_detail_page (web_app.py)`

## gita/kpro/jobs.py — 7 fungsi, ±309 baris

- `sync_kpro_endstated_branch_snapshot_job (bot.py)`
- `kpro_report_capture_watch_job (bot.py)`
- `scheduled_kpro_report_capture_job (bot.py)`
- `send_kpro_without_bima_export (bot.py)`
- `check_kpro_n8n_session_job (bot.py)`
- `process_kpro_n8n_jobs (bot.py)`
- `send_kpro_auto_update (bot.py)`

## gita/kpro/repository.py — 10 fungsi, ±1927 baris

- `_parse_kpro_date (postgres_store.py)`
- `_normalize_kpro_header (postgres_store.py)`
- `_build_kpro_raw_objects (postgres_store.py)`
- `_deduplicate_kpro_normalized_rows (postgres_store.py)`
- `upsert_kpro_endstated_branch_rows (postgres_store.py)`
- `fetch_kpro_endstated_order_mapping (postgres_store.py)`
- `fetch_kpro_kendala_overview (postgres_store.py)`
- `fetch_kpro_analysis_overview (postgres_store.py)`
- `refresh_bima_kpro_reporting_canonical (postgres_store.py)`
- `fetch_bima_kpro_reporting_details (postgres_store.py)`

## gita/kpro/service.py — 27 fungsi, ±635 baris

- `export_latest_kpro_snapshot_file (bot.py)`
- `build_kpro_target_chat_ids (bot.py)`
- `normalize_kpro_sheet_values (bot.py)`
- `get_kpro_gsheet_worksheet (bot.py)`
- `build_kpro_gsheet_targets (bot.py)`
- `sync_kpro_values_to_gsheet (bot.py)`
- `enrich_endstated_branch_with_copy_endstated2 (bot.py)`
- `sync_kpro_endstated_branch_snapshot_to_db (bot.py)`
- `sync_kpro_endstated_branch_snapshot_to_db_async (bot.py)`
- `sync_kpro_values_to_gsheet_async (bot.py)`
- `record_kpro_no_download_async (bot.py)`
- `build_kpro_gsheet_caption_line (bot.py)`
- `load_kpro_report_capture_state (bot.py)`
- `save_kpro_report_capture_state (bot.py)`
- `build_kpro_report_fingerprint (bot.py)`
- `load_kpro_report_font (bot.py)`
- `save_kpro_report_capture_image (bot.py)`
- `build_kpro_report_capture_images (bot.py)`
- `build_kpro_report_collage (bot.py)`
- `build_kpro_report_text (bot.py)`
- `build_kpro_report_capture_payload (bot.py)`
- `send_kpro_report_capture_to_targets (bot.py)`
- `build_kpro_operator_chat_ids (bot.py)`
- `is_kpro_env_ready (bot.py)`
- `check_kpro_session_state (bot.py)`
- `build_bima_kpro_sync_cycle_id (bot.py)`
- `original_kpro_chain_slots (bot.py)`

## gita/kpro/telegram.py — 8 fungsi, ±345 baris

- `test_kpro_report_capture (bot.py)`
- `is_kpro_operator_user (bot.py)`
- `kpro_otp_relay_command (bot.py)`
- `kpro_otp_relay_forwarded_message (bot.py)`
- `send_kpro_endstate_capture (bot.py)`
- `kpro_status_command (bot.py)`
- `sync_kpro_snapshot_command (bot.py)`
- `kpro_endstate_command (bot.py)`

## gita/kpro/web.py — 11 fungsi, ±878 baris

- `build_kpro_analysis_web_overview (web_app.py)`
- `_build_bima_kpro_report_from_args (web_app.py)`
- `bima_kpro_report_page (web_app.py)`
- `validate_bima_kpro_period (web_app.py)`
- `fix_bima_kpro_period (web_app.py)`
- `reopen_bima_kpro_period (web_app.py)`
- `enqueue_bima_kpro_manual_sync (web_app.py)`
- `_filtered_bima_kpro_detail_rows (web_app.py)`
- `bima_kpro_report_details_api (web_app.py)`
- `bima_kpro_report_details_excel (web_app.py)`
- `kpro_analysis_page (web_app.py)`

## gita/ops/jobs.py — 4 fungsi, ±60 baris

- `initialize_surat_tugas_request_data (bot.py)`
- `ensure_sbb_draft_request (bot.py)`
- `initialize_sbb_request_data (bot.py)`
- `get_sbb_completion_entry (bot.py)`

## gita/ops/repository.py — 12 fungsi, ±446 baris

- `upsert_ops_request (postgres_store.py)`
- `fetch_pending_ops_requests (postgres_store.py)`
- `fetch_ops_requests (postgres_store.py)`
- `get_ops_request (postgres_store.py)`
- `fetch_ops_request_events (postgres_store.py)`
- `update_ops_request_fields (postgres_store.py)`
- `count_ops_requests_with_prefix (postgres_store.py)`
- `insert_ops_request_event (postgres_store.py)`
- `upsert_surat_tugas_request (postgres_store.py)`
- `fetch_surat_tugas_requests (postgres_store.py)`
- `get_surat_tugas_request (postgres_store.py)`
- `count_surat_tugas_requests_with_prefix (postgres_store.py)`

## gita/ops/service.py — 131 fungsi, ±3292 baris

- `get_sbb_sheet (bot.py)`
- `get_surat_tugas_sheet (bot.py)`
- `refresh_sbb_sheet (bot.py)`
- `refresh_surat_tugas_sheet (bot.py)`
- `sbb_sheet_call (bot.py)`
- `surat_tugas_sheet_call (bot.py)`
- `get_ops_approver_role_from_record (bot.py)`
- `get_ops_approver_contacts (bot.py)`
- `get_pending_ops_approval_entries (bot.py)`
- `build_sbb_row_from_headers (bot.py)`
- `ensure_sbb_sheet_headers (bot.py)`
- `format_sbb_sheet_headers (bot.py)`
- `ensure_surat_tugas_sheet_headers (bot.py)`
- `format_surat_tugas_sheet_headers (bot.py)`
- `get_next_surat_tugas_request_id (bot.py)`
- `build_surat_tugas_teknisi_lines (bot.py)`
- `build_surat_tugas_message (bot.py)`
- `build_surat_tugas_payload (bot.py)`
- `build_surat_tugas_row (bot.py)`
- `get_surat_tugas_headers_and_rows_from_sheet (bot.py)`
- `get_surat_tugas_headers_and_rows (bot.py)`
- `build_surat_tugas_distribution_message (bot.py)`
- `send_surat_tugas_notifications (bot.py)`
- `parse_surat_tugas_date (bot.py)`
- `format_surat_tugas_date (bot.py)`
- `parse_nominal_detail (bot.py)`
- `build_nominal_detail_text (bot.py)`
- `build_nominal_detail_rupiah_text (bot.py)`
- `get_total_nominal_from_amounts (bot.py)`
- `is_supported_ops_image (bot.py)`
- `prepare_ops_image_for_analysis (bot.py)`
- `analyze_ops_image_forensics (bot.py)`
- `parse_ops_datetime (bot.py)`
- `format_ops_datetime (bot.py)`
- `exif_fraction_to_float (bot.py)`
- `convert_exif_dms_to_decimal (bot.py)`
- `extract_exif_gps_coordinates (bot.py)`
- `extract_ops_image_metadata (bot.py)`
- `summarize_ops_editor_source (bot.py)`
- `summarize_ops_tamper_area (bot.py)`
- `build_ops_edit_detail_line (bot.py)`
- `build_ops_metadata_summary (bot.py)`
- `build_ops_device_line (bot.py)`
- `is_likely_plate_text (bot.py)`
- `build_plate_analysis_clarity_line (bot.py)`
- `build_plate_analysis_edit_line (bot.py)`
- `build_odo_analysis_visibility_line (bot.py)`
- `build_odo_analysis_compare_line (bot.py)`
- `extract_digits_for_odo (bot.py)`
- `analyze_ops_image_with_local_ocr (bot.py)`
- `build_ops_distance_plausibility_text (bot.py)`
- `analyze_ops_evidence (bot.py)`
- `split_ops_analysis_value (bot.py)`
- `get_ops_validation_badge (bot.py)`
- `build_ops_validation_summary (bot.py)`
- `normalize_ops_entry (bot.py)`
- `build_ops_payload_from_db_row (bot.py)`
- `build_ops_entry_from_payload (bot.py)`
- `build_ops_entry_from_db_row (bot.py)`
- `build_surat_tugas_payload_from_db_row (bot.py)`
- `get_next_sbb_request_id (bot.py)`
- `build_ops_capture_url (bot.py)`
- `build_ops_capture_inline_keyboard (bot.py)`
- `is_sbb_web_upload_continue_choice (bot.py)`
- `send_ops_capture_prompt (bot.py)`
- `build_sbb_draft_payload (bot.py)`
- `upsert_sbb_request_payload (bot.py)`
- `get_sbb_headers_and_rows_from_sheet (bot.py)`
- `ensure_sbb_draft_request_for_async (bot.py)`
- `get_sbb_file_dir (bot.py)`
- `get_sbb_headers_and_rows (bot.py)`
- `find_sbb_row_index_by_request_id (bot.py)`
- `get_sbb_request_entry (bot.py)`
- `get_sbb_request_entry_resilient (bot.py)`
- `get_all_sbb_request_entries (bot.py)`
- `split_ops_pipe_values (bot.py)`
- `is_ops_entry_open (bot.py)`
- `find_open_ops_for_request (bot.py)`
- `build_open_ops_block_message (bot.py)`
- `get_ops_selected_names_from_entry (bot.py)`
- `get_ops_participant_contacts (bot.py)`
- `get_ops_allowed_chat_ids (bot.py)`
- `get_ops_analysis_lines (bot.py)`
- `normalize_plate_for_compare (bot.py)`
- `build_compact_ops_plate_analysis (bot.py)`
- `build_ops_repeat_request_metrics (bot.py)`
- `build_ops_next_odo_simulation (bot.py)`
- `build_ops_accumulated_request_text (bot.py)`
- `build_ops_approval_summary_message (bot.py)`
- `load_ops_notification_message_ids_once (bot.py)`
- `save_ops_notification_message_ids (bot.py)`
- `remember_ops_notification_message (bot.py)`
- `get_ops_reply_message_id (bot.py)`
- `should_reply_to_ops_request (bot.py)`
- `send_ops_message_with_reply_fallback (bot.py)`
- `build_compact_ops_odo_analysis (bot.py)`
- `build_compact_ops_combined_analysis (bot.py)`
- `summarize_ops_device_text (bot.py)`
- `summarize_ops_gps_text (bot.py)`
- `summarize_ops_edit_text (bot.py)`
- `summarize_ops_plate_match_text (bot.py)`
- `summarize_ops_odo_match_text (bot.py)`
- `build_ops_short_evidence_lines (bot.py)`
- `build_ops_request_summary_message (bot.py)`
- `get_previous_completed_ops_by_plate (bot.py)`
- `build_ops_odo_comparison_text (bot.py)`
- `build_ops_repeat_request_relevance_text (bot.py)`
- `update_sbb_row_fields (bot.py)`
- `get_sbb_pending_completion_entries (bot.py)`
- `build_sbb_pending_completion_message (bot.py)`
- `build_sbb_profile_summary (bot.py)`
- `build_sbb_summary_text (bot.py)`
- `build_sbb_request_message (bot.py)`
- `get_ops_report_targets (bot.py)`
- `build_ops_requester_identity (bot.py)`
- `build_sbb_requester_label (bot.py)`
- `format_ops_analysis_block (bot.py)`
- `build_ops_distribution_message (bot.py)`
- `send_ops_attachment_to_chat (bot.py)`
- `notify_owner_plate_reupload (bot.py)`
- `notify_owner_odo_before_reupload (bot.py)`
- `send_ops_notifications_to_targets (bot.py)`
- `send_ops_notifications_to_participants (bot.py)`
- `send_ops_notification_to_owner (bot.py)`
- `send_ops_notifications_to_approvers (bot.py)`
- `get_sbb_keperluan_display_label (bot.py)`
- `build_sbb_owner_inline_keyboard (bot.py)`
- `build_sbb_requester_inline_keyboard (bot.py)`
- `get_sbb_recent_entries_for_chat (bot.py)`
- `build_sbb_saya_message (bot.py)`
- `build_sbb_recap_message (bot.py)`

## gita/ops/telegram.py — 66 fungsi, ±1929 baris

- `is_ops_approver_user (bot.py)`
- `save_sbb_file (bot.py)`
- `prompt_sbb_name_mode (bot.py)`
- `prompt_sbb_extra_names (bot.py)`
- `prompt_sbb_keperluan (bot.py)`
- `prompt_sbb_keperluan_detail (bot.py)`
- `prompt_sbb_next_nominal (bot.py)`
- `start_sbb_nominal_flow (bot.py)`
- `prompt_surat_tugas_name_mode (bot.py)`
- `prompt_surat_tugas_extra_names (bot.py)`
- `surat_tugas_command (bot.py)`
- `surat_tugas_primary_name (bot.py)`
- `surat_tugas_name_mode (bot.py)`
- `surat_tugas_extra_name (bot.py)`
- `surat_tugas_perihal (bot.py)`
- `surat_tugas_lokasi (bot.py)`
- `surat_tugas_kota_asal (bot.py)`
- `surat_tugas_kota_tujuan (bot.py)`
- `surat_tugas_tanggal_mulai (bot.py)`
- `surat_tugas_tanggal_selesai (bot.py)`
- `surat_tugas_rifo_ta (bot.py)`
- `surat_tugas_penginapan (bot.py)`
- `surat_tugas_transportasi (bot.py)`
- `surat_tugas_cc (bot.py)`
- `surat_tugas_confirm (bot.py)`
- `sbb_command (bot.py)`
- `sbb_primary_name (bot.py)`
- `sbb_name_mode (bot.py)`
- `sbb_extra_name (bot.py)`
- `sbb_keperluan (bot.py)`
- `sbb_keperluan_detail (bot.py)`
- `sbb_nominal (bot.py)`
- `sbb_tujuan (bot.py)`
- `sbb_plat (bot.py)`
- `sbb_plat_evident (bot.py)`
- `sbb_plat_evident_text (bot.py)`
- `sbb_plat_review (bot.py)`
- `sbb_jenis (bot.py)`
- `sbb_odo (bot.py)`
- `sbb_odo_evident (bot.py)`
- `sbb_odo_evident_text (bot.py)`
- `sbb_odo_review (bot.py)`
- `sbb_metode (bot.py)`
- `sbb_rekening (bot.py)`
- `finalize_sbb_submission (bot.py)`
- `sbb_confirm (bot.py)`
- `sbb_owner_broadcast_choice (bot.py)`
- `approve_sbb_command (bot.py)`
- `begin_sbb_approval_flow (bot.py)`
- `approve_sbb_callback (bot.py)`
- `approve_sbb_nominal (bot.py)`
- `approve_sbb_evident (bot.py)`
- `reject_sbb_command (bot.py)`
- `reject_sbb_callback (bot.py)`
- `sbb_complete_command (bot.py)`
- `begin_sbb_completion_flow (bot.py)`
- `sbb_complete_callback (bot.py)`
- `sbb_complete_pick (bot.py)`
- `sbb_complete_odo (bot.py)`
- `sbb_complete_odo_evident (bot.py)`
- `finalize_sbb_completion_submission (bot.py)`
- `sbb_complete_odo_evident_text (bot.py)`
- `sbb_complete_nota (bot.py)`
- `sbb_complete_nota_text (bot.py)`
- `sbb_saya_command (bot.py)`
- `rekap_sbb_command (bot.py)`

## gita/ops/web.py — 25 fungsi, ±706 baris

- `build_empty_ops_overview (web_app.py)`
- `build_empty_surat_tugas_overview (web_app.py)`
- `get_ops_capture_kind (web_app.py)`
- `save_ops_capture_upload (web_app.py)`
- `build_ops_capture_entry_summary (web_app.py)`
- `summarize_ops_entries (web_app.py)`
- `build_ops_overview_from_db (web_app.py)`
- `summarize_surat_tugas_entries (web_app.py)`
- `build_surat_tugas_overview_from_db (web_app.py)`
- `build_ops_detail_overview (web_app.py)`
- `build_surat_tugas_detail_overview (web_app.py)`
- `build_ops_overview (web_app.py)`
- `build_surat_tugas_overview (web_app.py)`
- `approve_ops_web_action (web_app.py)`
- `reject_ops_web_action (web_app.py)`
- `build_ops_capture_page_data (web_app.py)`
- `upload_ops_capture_web_action (web_app.py)`
- `ops_page (web_app.py)`
- `ops_detail_page (web_app.py)`
- `ops_capture_page (web_app.py)`
- `ops_capture_upload (web_app.py)`
- `approval_ops_approve (web_app.py)`
- `approval_ops_reject (web_app.py)`
- `surat_tugas_page (web_app.py)`
- `surat_tugas_detail_page (web_app.py)`

## gita/reporting/jobs.py — 3 fungsi, ±83 baris

- `sync_rekap_periodic (bot.py)`
- `send_group_final_report (bot.py)`
- `send_scheduled_work_order_progress_report (bot.py)`

## gita/reporting/repository.py — 18 fungsi, ±839 baris

- `get_bot_log_summary (postgres_store.py)`
- `get_attendance_summary (postgres_store.py)`
- `list_reporting_periods (postgres_store.py)`
- `fetch_reporting_fixed_rows (postgres_store.py)`
- `save_reporting_period_validation (postgres_store.py)`
- `fix_reporting_period (postgres_store.py)`
- `reopen_reporting_period (postgres_store.py)`
- `earliest_active_reporting_date (postgres_store.py)`
- `fetch_latest_integration_snapshot (postgres_store.py)`
- `upsert_rekap_daily_snapshot (postgres_store.py)`
- `fetch_rekap_daily_snapshot (postgres_store.py)`
- `_normalize_canonical_service_number (postgres_store.py)`
- `_canonical_service_number (postgres_store.py)`
- `fetch_work_order_progress_by_flag (postgres_store.py)`
- `fetch_work_order_progress_by_sa_sto (postgres_store.py)`
- `fetch_work_order_progress_by_sa_sto_category (postgres_store.py)`
- `fetch_work_order_ps_by_technician (postgres_store.py)`
- `fetch_performance_dashboard (postgres_store.py)`

## gita/reporting/service.py — 21 fungsi, ±620 baris

- `reporting_sync_date_range (bot.py)`
- `get_form_absen_values_for_report (bot.py)`
- `update_rekap_summary_row (bot.py)`
- `update_rekap_left_summary (bot.py)`
- `persist_rekap_snapshot_to_db (bot.py)`
- `map_real_job_to_report_group (bot.py)`
- `build_group_status_report (bot.py)`
- `report_title (bot.py)`
- `report_section (bot.py)`
- `parse_report_watch_range (bot.py)`
- `build_summary (bot.py)`
- `build_job_real_report_lines (bot.py)`
- `build_belum_absen_names_report (bot.py)`
- `build_semua_teknisi_today_report (bot.py)`
- `build_pretty_final_report_intro (bot.py)`
- `strip_html_report (bot.py)`
- `build_briefing_group_report (bot.py)`
- `send_final_report_to_group (bot.py)`
- `build_work_order_report_keyboard (bot.py)`
- `send_work_order_progress_report (bot.py)`
- `partition_work_order_progress_topics (bot.py)`

## gita/reporting/telegram.py — 2 fungsi, ±33 baris

- `test_laporan_akhir (bot.py)`
- `work_order_progress_report_command (bot.py)`

## gita/reporting/web.py — 15 fungsi, ±408 baris

- `plain_report (web_app.py)`
- `build_integration_status_report (web_app.py)`
- `build_log_status_report (web_app.py)`
- `send_final_report_from_web (web_app.py)`
- `report_snapshot_unavailable (web_app.py)`
- `report_snapshot_status (web_app.py)`
- `include_scheduled_productivity_rows (web_app.py)`
- `productivity_range_category (web_app.py)`
- `performance_dashboard_page (web_app.py)`
- `performance_technician_ps_details (web_app.py)`
- `_report_source_rows (web_app.py)`
- `_parse_period_month (web_app.py)`
- `re_distribution_api (web_app.py)`
- `re_distribution_details_api (web_app.py)`
- `_reconcile_dispatch_technicians (web_app.py)`

## gita/shared/cache.py — 8 fungsi, ±218 baris

- `build_cache_key (bot.py)`
- `get_cached_value (bot.py)`
- `set_cached_value (bot.py)`
- `get_derived_cached_value (bot.py)`
- `invalidate_cache (bot.py)`
- `get_stale_cached_sheet_value (bot.py)`
- `cached_sheet_call (bot.py)`
- `async_cached_sheet_call (bot.py)`

## gita/shared/database.py — 9 fungsi, ±212 baris

- `db_read_available (bot.py)`
- `db_write_available (bot.py)`
- `database_backend_info (postgres_store.py)`
- `is_write_enabled (postgres_store.py)`
- `is_read_enabled (postgres_store.py)`
- `_connect (postgres_store.py)`
- `get_connection (postgres_store.py)`
- `run_migrations (postgres_store.py)`
- `health_check (postgres_store.py)`

## gita/shared/files.py — 3 fungsi, ±16 baris

- `slugify_file_part (bot.py)`
- `resolve_bot_path (bot.py)`
- `_path_inside_workspace (bot.py)`

## gita/shared/google.py — 29 fungsi, ±381 baris

- `get_google_client (bot.py)`
- `get_google_spreadsheet (bot.py)`
- `get_google_worksheet (bot.py)`
- `get_sheet (bot.py)`
- `get_data_sheet (bot.py)`
- `get_log_sheet (bot.py)`
- `refresh_sheet (bot.py)`
- `refresh_data_sheet (bot.py)`
- `refresh_log_sheet (bot.py)`
- `get_google_retry_after_seconds (bot.py)`
- `wait_for_gsheet_write_slot (bot.py)`
- `run_gsheet_write (bot.py)`
- `open_log_sheet_circuit (bot.py)`
- `get_sheet_cooldown_remaining (bot.py)`
- `open_sheet_circuit (bot.py)`
- `sheet_call (bot.py)`
- `data_sheet_call (bot.py)`
- `log_sheet_call (bot.py)`
- `async_sheet_call (bot.py)`
- `async_data_sheet_call (bot.py)`
- `async_log_sheet_call (bot.py)`
- `run_gsheet_sync_with_retry (bot.py)`
- `get_external_google_worksheet (bot.py)`
- `read_gsheet_range_values (bot.py)`
- `render_gsheet_values_image (bot.py)`
- `export_gsheet_range_pdf (bot.py)`
- `render_gsheet_range_capture_image (bot.py)`
- `ensure_log_sheet_headers (bot.py)`
- `parse_sheet_timestamp (bot.py)`

## gita/shared/images.py — 4 fungsi, ±62 baris

- `render_pdf_first_page_to_image (bot.py)`
- `resize_image_to_width (bot.py)`
- `crop_image_to_visible_content (bot.py)`
- `image_file_to_base64 (bot.py)`

## gita/shared/telegram_ui.py — 5 fungsi, ±64 baris

- `chunk_buttons (bot.py)`
- `make_keyboard (bot.py)`
- `make_dynamic_keyboard (bot.py)`
- `split_telegram_text (bot.py)`
- `save_telegram_file (bot.py)`

## gita/shared/text.py — 41 fungsi, ±443 baris

- `normalize_text (bot.py)`
- `normalize_name_key (bot.py)`
- `find_record_value (bot.py)`
- `find_data_row_index_by_chat_id (bot.py)`
- `parse_structured_log_detail (bot.py)`
- `build_session_watchdog_target_chat_ids (bot.py)`
- `safe_text_size (bot.py)`
- `parse_positive_integer (bot.py)`
- `parse_request_date_only (bot.py)`
- `safe_parse_json_object (bot.py)`
- `header_matches (bot.py)`
- `get_last_column_letter (bot.py)`
- `build_menu_message (bot.py)`
- `load_session_watchdog_statuses (bot.py)`
- `save_session_watchdog_statuses (bot.py)`
- `session_status_command (bot.py)`
- `build_session_watchdog_caption (bot.py)`
- `run_session_watchdog_checks (bot.py)`
- `send_session_watchdog_alerts (bot.py)`
- `normalize_name (postgres_store.py)`
- `_parse_local_datetime (postgres_store.py)`
- `_parse_local_date (postgres_store.py)`
- `_date_only (postgres_store.py)`
- `_json_dump (postgres_store.py)`
- `_int_or_none (postgres_store.py)`
- `_decimal_or_none (postgres_store.py)`
- `_first_value (postgres_store.py)`
- `_payload_request_time (postgres_store.py)`
- `_payload_request_date (postgres_store.py)`
- `_month_range (postgres_store.py)`
- `_normalized_raw_key (postgres_store.py)`
- `_first_non_empty (postgres_store.py)`
- `_filter_values (postgres_store.py)`
- `_merge_totals (postgres_store.py)`
- `_parse_optional_date (postgres_store.py)`
- `is_safe_login_target (web_app.py)`
- `require_web_login (web_app.py)`
- `web_session_is_valid (web_app.py)`
- `login (web_app.py)`
- `normalize_branch_service_area (web_app.py)`
- `build_group_overview (web_app.py)`

## gita/tactical/jobs.py — 5 fungsi, ±107 baris

- `send_tactical_auto_summary_all (bot.py)`
- `tactical_attendance_sync_job (bot.py)`
- `tactical_attendance_deferred_job (bot.py)`
- `tactical_master_sync_job (bot.py)`
- `tactical_monthly_sync_job (bot.py)`

## gita/tactical/repository.py — 16 fungsi, ±555 baris

- `normalize_tactical_attendance_code (postgres_store.py)`
- `tactical_status_is_submitted (postgres_store.py)`
- `tactical_status_is_present (postgres_store.py)`
- `tactical_status_category (postgres_store.py)`
- `tactical_row_is_submitted (postgres_store.py)`
- `tactical_row_status_category (postgres_store.py)`
- `upsert_tactical_daily_status (postgres_store.py)`
- `upsert_tactical_daily_status_rows (postgres_store.py)`
- `fetch_tactical_status_for_date (postgres_store.py)`
- `fetch_tactical_status_between_dates (postgres_store.py)`
- `fetch_latest_tactical_status (postgres_store.py)`
- `upsert_tactical_monthly_presence_rows (postgres_store.py)`
- `fetch_tactical_monthly_presence (postgres_store.py)`
- `fetch_latest_tactical_monthly_batch (postgres_store.py)`
- `upsert_tactical_master_rows (postgres_store.py)`
- `fetch_latest_tactical_master_rows (postgres_store.py)`

## gita/tactical/service.py — 13 fungsi, ±459 baris

- `cleanup_tactical_session (bot.py)`
- `send_tactical_captcha_photo (bot.py)`
- `is_tactical_env_ready (bot.py)`
- `parse_tactical_master_table (bot.py)`
- `sync_tactical_master_rows (bot.py)`
- `parse_tactical_summary_args (bot.py)`
- `format_tactical_filter_value (bot.py)`
- `parse_tactical_technician_table (bot.py)`
- `_sync_tactical_attendance_gsheet (bot.py)`
- `sync_tactical_attendance_rows (bot.py)`
- `sync_tactical_monthly_presence (bot.py)`
- `send_tactical_summary_to_chat (bot.py)`
- `check_tactical_session_state (bot.py)`

## gita/tactical/telegram.py — 15 fungsi, ±608 baris

- `get_tactical_session_key (bot.py)`
- `abort_tactical_session_after_delivery_failure (bot.py)`
- `tactical_login_command (bot.py)`
- `tactical_captcha_input (bot.py)`
- `tactical_otp_input (bot.py)`
- `tactical_cancel (bot.py)`
- `tactical_status_command (bot.py)`
- `tactical_absen_sync_command (bot.py)`
- `tactical_month_sync_command (bot.py)`
- `tactical_master_sync_command (bot.py)`
- `tactical_sync_all_command (bot.py)`
- `send_tactical_summary_capture (bot.py)`
- `tactical_summary_command (bot.py)`
- `tactical_assurance_command (bot.py)`
- `tactical_summary_all_command (bot.py)`

## gita/tactical/web.py — 6 fungsi, ±396 baris

- `_tactical_raw_value (web_app.py)`
- `build_tactical_readonly_profile (web_app.py)`
- `build_empty_tactical_monthly_overview (web_app.py)`
- `build_tactical_monthly_overview (web_app.py)`
- `_master_tactical_comparison (web_app.py)`
- `tactical_monthly_attendance_page (web_app.py)`

## gita/technicians/jobs.py — 5 fungsi, ±62 baris

- `initialize_form_data_for_teknisi_async (bot.py)`
- `initialize_form_data_for_teknisi (bot.py)`
- `get_current_isi_teknisi_options (bot.py)`
- `get_current_isi_teknisi_options_async (bot.py)`
- `send_owner_approval_reminder (bot.py)`

## gita/technicians/repository.py — 32 fungsi, ±1387 baris

- `normalize_nik (postgres_store.py)`
- `_get_or_create_technician_id (postgres_store.py)`
- `update_technician_contact (postgres_store.py)`
- `get_technician_by_nik (postgres_store.py)`
- `get_technician_by_chat_id (postgres_store.py)`
- `update_technician_contact_by_nik (postgres_store.py)`
- `_approval_key (postgres_store.py)`
- `upsert_pending_account_approval (postgres_store.py)`
- `fetch_pending_account_approvals (postgres_store.py)`
- `get_pending_account_approval (postgres_store.py)`
- `resolve_pending_account_approval (postgres_store.py)`
- `fetch_technicians (postgres_store.py)`
- `fetch_recent_attendance_for_technician (postgres_store.py)`
- `fetch_active_technicians (postgres_store.py)`
- `fetch_technician_dependency_counts (postgres_store.py)`
- `archive_technician (postgres_store.py)`
- `restore_archived_technician (postgres_store.py)`
- `permanently_delete_technician (postgres_store.py)`
- `get_technician_by_name (postgres_store.py)`
- `get_technician_by_telegram_identity (postgres_store.py)`
- `upsert_technician (postgres_store.py)`
- `get_technician_by_id (postgres_store.py)`
- `replace_technician_assets (postgres_store.py)`
- `fetch_technician_assets (postgres_store.py)`
- `_has_profile_value (postgres_store.py)`
- `build_technician_identity_merge_preview (postgres_store.py)`
- `fetch_technician_identity_merge_candidates (postgres_store.py)`
- `preview_technician_identity_merge (postgres_store.py)`
- `merge_technician_identity (postgres_store.py)`
- `update_technician_profile (postgres_store.py)`
- `fetch_technician_360 (postgres_store.py)`
- `get_absent_technicians (postgres_store.py)`

## gita/technicians/service.py — 59 fungsi, ±1513 baris

- `normalize_nik_key (bot.py)`
- `build_teknisi_display_name (bot.py)`
- `is_target_attendance_technician (bot.py)`
- `fetch_valid_db_tacc_technicians (bot.py)`
- `build_static_teknisi_records (bot.py)`
- `db_technicians_to_master_records (bot.py)`
- `load_data_master_records_cache (bot.py)`
- `save_data_master_records_cache (bot.py)`
- `load_data_master_records_memory (bot.py)`
- `save_data_master_records_memory (bot.py)`
- `update_data_master_contact_cache (bot.py)`
- `sync_teknisi_contact_after_isi (bot.py)`
- `prepare_teknisi_records (bot.py)`
- `get_teknisi_master_records (bot.py)`
- `get_teknisi_options (bot.py)`
- `get_teknisi_profile (bot.py)`
- `get_log_contact_columns (bot.py)`
- `get_data_contact_columns (bot.py)`
- `find_data_row_index_by_nik (bot.py)`
- `find_data_row_index_by_teknisi_name (bot.py)`
- `update_data_contact_row (bot.py)`
- `update_data_telegram_contact_for_teknisi (bot.py)`
- `update_data_telegram_contact_by_chat_id (bot.py)`
- `sync_data_contacts_from_log (bot.py)`
- `build_pending_approval_key (bot.py)`
- `build_pending_approval_entry_from_db_row (bot.py)`
- `get_pending_approval_entries_from_log (bot.py)`
- `get_pending_approval_entries (bot.py)`
- `find_pending_approval_entry (bot.py)`
- `build_owner_pending_approval_reminder_message (bot.py)`
- `build_pending_approval_list_message (bot.py)`
- `build_teknisi_telegram_contact_map (bot.py)`
- `get_teknisi_telegram_contact (bot.py)`
- `build_teknisi_telegram_contact_map_async (bot.py)`
- `get_teknisi_telegram_contact_async (bot.py)`
- `find_teknisi_by_telegram_identity (bot.py)`
- `find_teknisi_by_telegram_identity_async (bot.py)`
- `get_teknisi_profile_async (bot.py)`
- `get_latest_absen_for_teknisi_async (bot.py)`
- `get_auto_stream_for_teknisi_async (bot.py)`
- `resolve_teknisi_for_absen_async (bot.py)`
- `get_auto_stream_for_teknisi (bot.py)`
- `get_unique_master_field_options (bot.py)`
- `resolve_teknisi_for_absen (bot.py)`
- `split_sto_labels (bot.py)`
- `build_pending_approval_message (bot.py)`
- `get_nama_teknisi_column_index (bot.py)`
- `is_duplicate_teknisi_on_same_date (bot.py)`
- `count_late_submissions_for_teknisi (bot.py)`
- `get_available_teknisi_options_for_today (bot.py)`
- `get_teknisi_master_records_async (bot.py)`
- `get_teknisi_options_async (bot.py)`
- `get_available_teknisi_options_for_today_async (bot.py)`
- `is_duplicate_teknisi_on_same_date_async (bot.py)`
- `get_group_member_contacts (bot.py)`
- `get_latest_absen_for_teknisi (bot.py)`
- `find_teknisi_candidates (bot.py)`
- `find_teknisi_by_nik (bot.py)`
- `_technician_sto_values (bot.py)`

## gita/technicians/telegram.py — 7 fungsi, ±365 baris

- `submit_pending_approval_request (bot.py)`
- `pilih_teknisi (bot.py)`
- `isi_pending_nik (bot.py)`
- `cari_teknisi (bot.py)`
- `pending_approval_command (bot.py)`
- `approve_pending_account (bot.py)`
- `reject_pending_account (bot.py)`

## gita/technicians/web.py — 30 fungsi, ±833 baris

- `build_db_technician_profiles (web_app.py)`
- `build_technician_data_fields (web_app.py)`
- `build_empty_approval_overview (web_app.py)`
- `build_approval_overview (web_app.py)`
- `build_browser_location_line (web_app.py)`
- `append_browser_location_to_analysis (web_app.py)`
- `notify_pending_account_approved_web (web_app.py)`
- `notify_pending_account_rejected_web (web_app.py)`
- `get_db_teknisi_profile (web_app.py)`
- `get_web_teknisi_profile (web_app.py)`
- `get_web_teknisi_names (web_app.py)`
- `get_web_latest_absen_for_teknisi (web_app.py)`
- `build_db_teknisi_rows (web_app.py)`
- `build_teknisi_rows (web_app.py)`
- `approve_pending_account_web_action (web_app.py)`
- `reject_pending_account_web_action (web_app.py)`
- `teknisi_list (web_app.py)`
- `master_teknisi_page (web_app.py)`
- `master_teknisi_create (web_app.py)`
- `_master_cleanup_redirect (web_app.py)`
- `master_teknisi_archive (web_app.py)`
- `master_teknisi_restore (web_app.py)`
- `master_teknisi_delete (web_app.py)`
- `teknisi_detail (web_app.py)`
- `teknisi_detail_by_id (web_app.py)`
- `teknisi_edit (web_app.py)`
- `teknisi_merge_legacy (web_app.py)`
- `approval_page (web_app.py)`
- `approval_account_approve (web_app.py)`
- `approval_account_reject (web_app.py)`

## gita/web/core.py — 17 fungsi, ±328 baris

- `get_google_credentials (bot.py)`
- `web_auth_is_configured (web_app.py)`
- `verify_web_credentials (web_app.py)`
- `private_page_cache_policy (web_app.py)`
- `logout (web_app.py)`
- `safe_web_data (web_app.py)`
- `web_db_read_enabled (web_app.py)`
- `parse_selected_date (web_app.py)`
- `parse_selected_month (web_app.py)`
- `build_page_context (web_app.py)`
- `run_async_task (web_app.py)`
- `run_telegram_task (web_app.py)`
- `log_web_action (web_app.py)`
- `get_web_upload_context (web_app.py)`
- `extract_uploaded_file_text (web_app.py)`
- `dashboard (web_app.py)`
- `health (web_app.py)`

## gita/work_orders/jobs.py — 5 fungsi, ±321 baris

- `send_or_update_incomplete_order_warning (bot.py)`
- `promote_owner_warning_to_complete_order (bot.py)`
- `send_assigned_order_to_group (bot.py)`
- `send_new_work_order_notifications (bot.py)`
- `_deliver_new_work_order_notifications (bot.py)`

## gita/work_orders/repository.py — 32 fungsi, ±1654 baris

- `_work_order_status_label (postgres_store.py)`
- `_work_order_raw_value (postgres_store.py)`
- `_is_masked_work_order_value (postgres_store.py)`
- `_format_work_order_number (postgres_store.py)`
- `_format_work_order_datetime (postgres_store.py)`
- `_valid_work_order_text (postgres_store.py)`
- `_work_order_coordinates (postgres_store.py)`
- `_enrich_work_order_presentation (postgres_store.py)`
- `sync_work_orders_from_sources (postgres_store.py)`
- `get_work_order_notification_settings (postgres_store.py)`
- `update_work_order_notification_settings (postgres_store.py)`
- `discover_new_startwork_notifications (postgres_store.py)`
- `claim_pending_new_order_notifications (postgres_store.py)`
- `wait_for_work_order_notification_data (postgres_store.py)`
- `reset_new_order_notification_queue (postgres_store.py)`
- `new_order_notification_delivery_eligible (postgres_store.py)`
- `requeue_work_order_notification (postgres_store.py)`
- `get_work_order_new_notification (postgres_store.py)`
- `fetch_work_order_notification_deliveries (postgres_store.py)`
- `record_work_order_notification_delivery (postgres_store.py)`
- `finish_work_order_new_notification (postgres_store.py)`
- `fetch_work_order_filter_options (postgres_store.py)`
- `fetch_work_orders (postgres_store.py)`
- `get_work_order_detail (postgres_store.py)`
- `get_work_order_assignment (postgres_store.py)`
- `assign_work_order_notification (postgres_store.py)`
- `create_work_order_assignment (postgres_store.py)`
- `release_work_order_assignment (postgres_store.py)`
- `mark_work_order_assignment_sent (postgres_store.py)`
- `_work_order_update_actor (postgres_store.py)`
- `authorize_work_order_update (postgres_store.py)`
- `insert_work_order_update (postgres_store.py)`

## gita/work_orders/service.py — 23 fungsi, ±384 baris

- `build_work_order_admin_chat_ids (bot.py)`
- `build_work_order_admin_destinations (bot.py)`
- `dedicated_work_order_group (bot.py)`
- `route_work_order_topic (bot.py)`
- `is_muara_teweh_order (bot.py)`
- `build_work_order_personal_destinations (bot.py)`
- `build_new_order_admin_keyboard (bot.py)`
- `build_incomplete_order_keyboard (bot.py)`
- `_work_order_value (bot.py)`
- `_work_order_monotype_block (bot.py)`
- `is_ao_indihome_create_order (bot.py)`
- `evaluate_ao_indihome_create_completeness (bot.py)`
- `evaluate_work_order_dispatch_completeness (bot.py)`
- `build_incomplete_order_message (bot.py)`
- `build_full_work_order_lines (bot.py)`
- `build_new_order_admin_message (bot.py)`
- `build_bot_assignment_message (bot.py)`
- `build_bot_assignment_keyboard (bot.py)`
- `update_new_order_admin_messages (bot.py)`
- `build_work_order_notification_settings_message (bot.py)`
- `filter_work_order_assignment_technicians (bot.py)`
- `build_work_order_technician_picker (bot.py)`
- `build_work_order_update_status_label (bot.py)`

## gita/work_orders/telegram.py — 15 fungsi, ±516 baris

- `is_work_order_admin_user (bot.py)`
- `work_order_notification_settings_command (bot.py)`
- `work_order_notification_settings_callback (bot.py)`
- `work_order_incomplete_recheck_callback (bot.py)`
- `work_order_admin_assign_start (bot.py)`
- `work_order_admin_assign_page (bot.py)`
- `work_order_admin_assign_search_prompt (bot.py)`
- `work_order_admin_assign_noop (bot.py)`
- `work_order_admin_assign_search (bot.py)`
- `work_order_admin_assign_select (bot.py)`
- `work_order_admin_assign_partner_select (bot.py)`
- `work_order_admin_assign_cancel (bot.py)`
- `work_order_update_menu (bot.py)`
- `work_order_update_callback (bot.py)`
- `work_order_update_note (bot.py)`

## gita/work_orders/web.py — 15 fungsi, ±979 baris

- `_hierarchy_sto_labels (web_app.py)`
- `build_partner_personnel_hierarchy (web_app.py)`
- `build_work_order_assignment_message (web_app.py)`
- `build_work_order_update_keyboard (web_app.py)`
- `send_work_order_assignment_notification (web_app.py)`
- `send_work_order_assignment_group_notification (web_app.py)`
- `_normalize_dispatch_service_area (web_app.py)`
- `dispatch_final_status_class (web_app.py)`
- `work_orders_page (web_app.py)`
- `work_orders_sync (web_app.py)`
- `work_order_detail_page (web_app.py)`
- `work_order_assign (web_app.py)`
- `send_work_order_release_notification (web_app.py)`
- `work_order_release (web_app.py)`
- `work_order_admin_update (web_app.py)`
