-- index sqlite_autoindex_account_settings_1 on account_settings
(autoindex)

-- index idx_auth_challenges_expiry on auth_challenges
CREATE INDEX idx_auth_challenges_expiry ON auth_challenges(expires_at)

-- index idx_auth_challenges_lookup on auth_challenges
CREATE INDEX idx_auth_challenges_lookup ON auth_challenges(account_id, purpose, consumed_at, expires_at)

-- index sqlite_autoindex_auth_challenges_1 on auth_challenges
(autoindex)

-- index idx_discovery_feedback_day on discovery_feedback
CREATE INDEX idx_discovery_feedback_day ON discovery_feedback(account_id, post_date)

-- index idx_discovery_feedback_site on discovery_feedback
CREATE INDEX idx_discovery_feedback_site ON discovery_feedback(account_id, kind, source_host)

-- index uq_discovery_feedback_in_force on discovery_feedback
CREATE UNIQUE INDEX uq_discovery_feedback_in_force ON discovery_feedback(account_id, post_date, topic_slug, source_url) WHERE kind = 'off_topic' AND withdrawn_at IS NULL

-- index idx_discovery_operations_created on discovery_operations
CREATE INDEX idx_discovery_operations_created ON discovery_operations(created_at)

-- index idx_discovery_operations_due on discovery_operations
CREATE INDEX idx_discovery_operations_due ON discovery_operations(state, next_poll_at)

-- index idx_discovery_operations_run on discovery_operations
CREATE INDEX idx_discovery_operations_run ON discovery_operations(run_id)

-- index sqlite_autoindex_discovery_operations_1 on discovery_operations
(autoindex)

-- index idx_discovery_queries_created on discovery_queries
CREATE INDEX idx_discovery_queries_created ON discovery_queries(created_at)

-- index idx_discovery_queries_owner on discovery_queries
CREATE INDEX idx_discovery_queries_owner ON discovery_queries(account_id, topic_slug, created_at)

-- index idx_discovery_queries_run on discovery_queries
CREATE INDEX idx_discovery_queries_run ON discovery_queries(run_id)

-- index idx_discovery_quota_days_day on discovery_quota_days
CREATE INDEX idx_discovery_quota_days_day ON discovery_quota_days(local_day)

-- index sqlite_autoindex_discovery_quota_days_1 on discovery_quota_days
(autoindex)

-- index idx_discovery_runs_created on discovery_runs
CREATE INDEX idx_discovery_runs_created ON discovery_runs(created_at)

-- index idx_discovery_runs_cutoff on discovery_runs
CREATE INDEX idx_discovery_runs_cutoff ON discovery_runs(state, cutoff_at)

-- index idx_discovery_runs_submit on discovery_runs
CREATE INDEX idx_discovery_runs_submit ON discovery_runs(state, submit_at)

-- index sqlite_autoindex_discovery_runs_1 on discovery_runs
(autoindex)

-- index sqlite_autoindex_discovery_runs_2 on discovery_runs
(autoindex)

-- index sqlite_autoindex_discovery_shadow_comparisons_1 on discovery_shadow_comparisons
(autoindex)

-- index sqlite_autoindex_discovery_shadow_comparisons_2 on discovery_shadow_comparisons
(autoindex)

-- index sqlite_autoindex_discovery_shadow_ratings_1 on discovery_shadow_ratings
(autoindex)

-- index idx_generation_usage_account on generation_usage
CREATE INDEX idx_generation_usage_account ON generation_usage(account_id, local_day)

-- index idx_generation_usage_actor on generation_usage
CREATE INDEX idx_generation_usage_actor ON generation_usage(actor, local_day)

-- index idx_generation_usage_created on generation_usage
CREATE INDEX idx_generation_usage_created ON generation_usage(created_at)

-- index idx_generation_usage_day on generation_usage
CREATE INDEX idx_generation_usage_day ON generation_usage(local_day, provider)

-- index idx_generation_usage_owner on generation_usage
CREATE INDEX idx_generation_usage_owner ON generation_usage(owner_kind, owner_id, id)

-- index idx_leads_created on leads
CREATE INDEX idx_leads_created ON leads(created_at DESC)

-- index idx_leads_email on leads
CREATE INDEX idx_leads_email ON leads(email, updated_at DESC)

-- index idx_leads_status on leads
CREATE INDEX idx_leads_status ON leads(status, created_at DESC)

-- index sqlite_autoindex_leads_1 on leads
(autoindex)

-- index sqlite_autoindex_moderation_events_1 on moderation_events
(autoindex)

-- index sqlite_autoindex_moderator_accounts_1 on moderator_accounts
(autoindex)

-- index sqlite_autoindex_moderator_accounts_2 on moderator_accounts
(autoindex)

-- index idx_moderator_identities_account on moderator_identities
CREATE INDEX idx_moderator_identities_account ON moderator_identities(account_id, provider)

-- index sqlite_autoindex_moderator_identities_1 on moderator_identities
(autoindex)

-- index idx_moderator_sessions_account on moderator_sessions
CREATE INDEX idx_moderator_sessions_account ON moderator_sessions(account_id, revoked_at, expires_at)

-- index idx_moderator_sessions_created on moderator_sessions
CREATE INDEX idx_moderator_sessions_created ON moderator_sessions(created_at DESC)

-- index idx_moderator_sessions_expiry on moderator_sessions
CREATE INDEX idx_moderator_sessions_expiry ON moderator_sessions(expires_at)

-- index sqlite_autoindex_moderator_sessions_1 on moderator_sessions
(autoindex)

-- index sqlite_autoindex_news_normalized_1 on news_normalized
(autoindex)

-- index idx_oauth_states_expiry on oauth_states
CREATE INDEX idx_oauth_states_expiry ON oauth_states(expires_at)

-- index sqlite_autoindex_oauth_states_1 on oauth_states
(autoindex)

-- index idx_owner_sources_due on owner_sources
CREATE INDEX idx_owner_sources_due ON owner_sources(state, next_check_at)

-- index idx_owner_sources_feed on owner_sources
CREATE INDEX idx_owner_sources_feed ON owner_sources(feed_url)

-- index idx_owner_sources_host on owner_sources
CREATE INDEX idx_owner_sources_host ON owner_sources(account_id, host)

-- index idx_owner_sources_topic on owner_sources
CREATE INDEX idx_owner_sources_topic ON owner_sources(account_id, topic_slug, kind, state)

-- index sqlite_autoindex_owner_sources_1 on owner_sources
(autoindex)

-- index idx_policy_decisions_created on policy_decisions
CREATE INDEX idx_policy_decisions_created ON policy_decisions(created_at)

-- index idx_policy_decisions_owner on policy_decisions
CREATE INDEX idx_policy_decisions_owner ON policy_decisions(account_id, topic_slug, created_at)

-- index sqlite_autoindex_policy_decisions_1 on policy_decisions
(autoindex)

-- index idx_policy_denylist_register on policy_denylist
CREATE INDEX idx_policy_denylist_register ON policy_denylist(register, status)

-- index sqlite_autoindex_policy_denylist_1 on policy_denylist
(autoindex)

-- index idx_policy_names_normalized on policy_names
CREATE INDEX idx_policy_names_normalized ON policy_names(normalized)

-- index idx_policy_names_register on policy_names
CREATE INDEX idx_policy_names_register ON policy_names(register, status)

-- index sqlite_autoindex_policy_names_1 on policy_names
(autoindex)

-- index idx_policy_sync_runs_register on policy_sync_runs
CREATE INDEX idx_policy_sync_runs_register ON policy_sync_runs(register, finished_at)

-- index idx_policy_sync_runs_started on policy_sync_runs
CREATE INDEX idx_policy_sync_runs_started ON policy_sync_runs(started_at)

-- index idx_post_drafts_owner_date on post_drafts
CREATE INDEX idx_post_drafts_owner_date ON post_drafts(owner_account_id, scheduled_post_date, created_at)

-- index idx_post_drafts_scheduled_post_date on post_drafts
CREATE INDEX idx_post_drafts_scheduled_post_date ON post_drafts(scheduled_post_date, created_at)

-- index idx_post_drafts_scheduled_publish on post_drafts
CREATE INDEX idx_post_drafts_scheduled_publish ON post_drafts(state, scheduled_publish_at)

-- index sqlite_autoindex_post_drafts_1 on post_drafts
(autoindex)

-- index idx_post_image_links_owner on post_image_links
CREATE INDEX idx_post_image_links_owner ON post_image_links(owner_kind, owner_id, id)

-- index sqlite_autoindex_post_image_links_1 on post_image_links
(autoindex)

-- index sqlite_autoindex_post_images_1 on post_images
(autoindex)

-- index idx_published_posts_date_visibility on published_posts
CREATE INDEX idx_published_posts_date_visibility ON published_posts(post_date, visibility)

-- index sqlite_autoindex_published_posts_1 on published_posts
(autoindex)

-- index uq_published_posts_public_date on published_posts
CREATE UNIQUE INDEX uq_published_posts_public_date ON published_posts(post_date) WHERE visibility = 'public'

-- index sqlite_autoindex_runtime_settings_1 on runtime_settings
(autoindex)

-- index idx_security_events_account on security_events
CREATE INDEX idx_security_events_account ON security_events(account_id, created_at DESC)

-- index idx_security_events_created on security_events
CREATE INDEX idx_security_events_created ON security_events(created_at DESC)

-- index idx_security_events_type on security_events
CREATE INDEX idx_security_events_type ON security_events(event_type, created_at DESC)

-- index sqlite_autoindex_security_events_1 on security_events
(autoindex)

-- index sqlite_autoindex_sources_1 on sources
(autoindex)

-- index idx_surface_accounts_owner on surface_accounts
CREATE INDEX idx_surface_accounts_owner ON surface_accounts(owner_account_id, kind, title)

-- index sqlite_autoindex_surface_accounts_1 on surface_accounts
(autoindex)

-- index sqlite_autoindex_surface_accounts_2 on surface_accounts
(autoindex)

-- index idx_surface_content_entity on surface_content
CREATE INDEX idx_surface_content_entity ON surface_content(entity_kind, entity_key)

-- index sqlite_autoindex_surface_content_1 on surface_content
(autoindex)

-- index idx_surface_publications_due on surface_publications
CREATE INDEX idx_surface_publications_due ON surface_publications(state, scheduled_at)

-- index idx_surface_publications_entity on surface_publications
CREATE INDEX idx_surface_publications_entity ON surface_publications(entity_kind, entity_key)

-- index sqlite_autoindex_surface_publications_1 on surface_publications
(autoindex)

-- index sqlite_autoindex_surface_showcases_1 on surface_showcases
(autoindex)

-- index sqlite_autoindex_surface_showcases_2 on surface_showcases
(autoindex)

-- index idx_topic_briefs_state on topic_briefs
CREATE INDEX idx_topic_briefs_state ON topic_briefs(state, created_at)

-- index sqlite_autoindex_topic_briefs_1 on topic_briefs
(autoindex)

-- index uq_topic_briefs_in_force on topic_briefs
CREATE UNIQUE INDEX uq_topic_briefs_in_force ON topic_briefs(account_id, topic_slug) WHERE state = 'active'

-- index idx_usage_rate_checks_provider on usage_rate_checks
CREATE INDEX idx_usage_rate_checks_provider ON usage_rate_checks(provider, checked_at)

-- index sqlite_autoindex_usage_rates_1 on usage_rates
(autoindex)

-- index uq_weekly_summaries_digest_id on weekly_summaries
CREATE UNIQUE INDEX uq_weekly_summaries_digest_id ON weekly_summaries(digest_id)

-- index uq_weekly_summaries_owner_week on weekly_summaries
CREATE UNIQUE INDEX uq_weekly_summaries_owner_week ON weekly_summaries(owner_account_id, week_key)

-- table account_settings on account_settings
CREATE TABLE account_settings ( account_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT, PRIMARY KEY (account_id, key) )

-- table auth_challenges on auth_challenges
CREATE TABLE auth_challenges ( challenge_id TEXT PRIMARY KEY, purpose TEXT NOT NULL, account_id TEXT NOT NULL, destination TEXT NOT NULL, code_hash TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, last_sent_at TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 5, resend_count INTEGER NOT NULL DEFAULT 0, consumed_at TEXT, consumed_reason TEXT, ip TEXT, payload_json TEXT NOT NULL DEFAULT '{}' )

-- table discovery_feedback on discovery_feedback
CREATE TABLE discovery_feedback ( id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT NOT NULL, draft_id TEXT NOT NULL, run_id TEXT NOT NULL, post_date TEXT NOT NULL, topic_slug TEXT NOT NULL, brief_version INTEGER NOT NULL, source_url TEXT NOT NULL, source_host TEXT NOT NULL, story_id TEXT, kind TEXT NOT NULL CHECK (kind IN ('off_topic', 'exclude_site', 'catalog_add')), reason TEXT CHECK ( reason IS NULL OR reason IN ('off_topic', 'outdated', 'advertising', 'duplicate', 'unreliable', 'other') ), note TEXT CHECK (note IS NULL OR length(note) BETWEEN 1 AND 200), scope TEXT CHECK (scope IS NULL OR scope IN ('topic', 'niche')), created_by TEXT NOT NULL, created_at TEXT NOT NULL, withdrawn_by TEXT, withdrawn_at TEXT, CHECK ((kind = 'off_topic') = (reason IS NOT NULL)), CHECK (note IS NULL OR coalesce(reason, '') = 'other'), CHECK ((kind = 'exclude_site') = (scope IS NOT NULL)), CHECK ((withdrawn_at IS NULL) = (withdrawn_by IS NULL)), CHECK (withdrawn_at IS NULL OR kind = 'off_topic') )

-- table discovery_operations on discovery_operations
CREATE TABLE discovery_operations ( id INTEGER PRIMARY KEY AUTOINCREMENT, operation_id TEXT UNIQUE, purpose TEXT NOT NULL, run_id TEXT, account_id TEXT NOT NULL, payer_account_id TEXT NOT NULL, topic_slug TEXT, brief_version INTEGER, policy_version INTEGER NOT NULL, query_id INTEGER, state TEXT NOT NULL DEFAULT 'submitting', created_at TEXT NOT NULL, submitted_at TEXT, next_poll_at TEXT, polls INTEGER NOT NULL DEFAULT 0, ready_at TEXT, closed_at TEXT, results INTEGER, reason TEXT, updated_at TEXT NOT NULL )

-- table discovery_queries on discovery_queries
CREATE TABLE discovery_queries ( id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, kind TEXT NOT NULL, channel TEXT NOT NULL, purpose TEXT NOT NULL, account_id TEXT NOT NULL, topic_slug TEXT, brief_version INTEGER, policy_version INTEGER NOT NULL, run_id TEXT, operation_id TEXT, query_text TEXT, params_json TEXT NOT NULL DEFAULT '{}', url_sha256 TEXT, gate_mode TEXT NOT NULL DEFAULT 'enforce', gates_json TEXT NOT NULL DEFAULT '{}', outcome TEXT NOT NULL, results INTEGER, dropped INTEGER, http_status INTEGER, robots TEXT, material TEXT, error TEXT )

-- table discovery_quota_days on discovery_quota_days
CREATE TABLE discovery_quota_days ( account_id TEXT NOT NULL, local_day TEXT NOT NULL, mode TEXT NOT NULL, kind TEXT NOT NULL, topic_slug TEXT NOT NULL DEFAULT '', used INTEGER NOT NULL DEFAULT 0, returned INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL, PRIMARY KEY(account_id, local_day, mode, kind, topic_slug) )

-- table discovery_runs on discovery_runs
CREATE TABLE discovery_runs ( id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL UNIQUE, account_id TEXT NOT NULL, payer_account_id TEXT NOT NULL, mode TEXT NOT NULL, post_date TEXT NOT NULL, topic_slug TEXT NOT NULL, brief_version INTEGER NOT NULL, policy_version INTEGER NOT NULL, attempt INTEGER NOT NULL DEFAULT 1, trigger TEXT NOT NULL DEFAULT 'schedule', state TEXT NOT NULL, submit_at TEXT, cutoff_at TEXT, generate_at TEXT, claimed_at TEXT, lease_until TEXT, params_json TEXT NOT NULL DEFAULT '{}', counters_json TEXT NOT NULL DEFAULT '{}', cost_rub_micros INTEGER, reason TEXT, trace_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL, updated_at TEXT NOT NULL, finished_at TEXT, UNIQUE(account_id, post_date, topic_slug, brief_version, attempt) )

-- table discovery_shadow_comparisons on discovery_shadow_comparisons
CREATE TABLE discovery_shadow_comparisons ( id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT NOT NULL, post_date TEXT NOT NULL, topic_slug TEXT NOT NULL, run_id TEXT NOT NULL UNIQUE, run_state TEXT NOT NULL CHECK (run_state IN ('ready', 'partial', 'failed')), run_reason TEXT, draft_id TEXT, v1_side TEXT CHECK (v1_side IS NULL OR v1_side IN ('A', 'B')), k INTEGER NOT NULL CHECK (k >= 0), rating TEXT CHECK (rating IS NULL OR rating IN ('better', 'same', 'worse')), rated_by TEXT, rated_at TEXT, cost_rub_micros INTEGER, created_at TEXT NOT NULL, UNIQUE(account_id, post_date), CHECK ((rating IS NULL) = (rated_at IS NULL) AND (rating IS NULL) = (rated_by IS NULL)), CHECK (rating IS NULL OR v1_side IS NOT NULL), CHECK (cost_rub_micros IS NULL OR (cost_rub_micros >= 0 AND rating IS NOT NULL)) )

-- table discovery_shadow_ratings on discovery_shadow_ratings
CREATE TABLE discovery_shadow_ratings ( id INTEGER PRIMARY KEY AUTOINCREMENT, comparison_id INTEGER NOT NULL, list_side TEXT NOT NULL CHECK (list_side IN ('v1', 'v2')), position INTEGER NOT NULL CHECK (position >= 1), source_url TEXT NOT NULL, source_host TEXT NOT NULL, title TEXT NOT NULL CHECK (length(title) <= 300), excerpt TEXT NOT NULL CHECK (length(excerpt) <= 300), label INTEGER CHECK (label IS NULL OR label IN (0, 1, 2)), labeled_by TEXT, labeled_at TEXT, created_at TEXT NOT NULL, UNIQUE(comparison_id, list_side, position), CHECK ((label IS NULL) = (labeled_at IS NULL) AND (label IS NULL) = (labeled_by IS NULL)) )

-- table generation_usage on generation_usage
CREATE TABLE generation_usage ( id INTEGER PRIMARY KEY AUTOINCREMENT, call_id TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, local_day TEXT NOT NULL, actor TEXT NOT NULL, trigger TEXT NOT NULL DEFAULT '', owner_kind TEXT NOT NULL DEFAULT 'none', owner_id TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL, category TEXT NOT NULL, round INTEGER NOT NULL DEFAULT 0, provider TEXT NOT NULL, model TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, input_tokens INTEGER, input_cached_tokens INTEGER, output_tokens INTEGER, reasoning_tokens INTEGER, units INTEGER NOT NULL DEFAULT 0, currency TEXT, cost_micros INTEGER, rate_ids_json TEXT NOT NULL DEFAULT '[]', raw_usage_json TEXT NOT NULL DEFAULT '{}', error TEXT , account_id TEXT)

-- table leads on leads
CREATE TABLE leads ( id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new', closed_reason TEXT, admin_note TEXT, name TEXT NOT NULL, email TEXT NOT NULL, company TEXT, phone TEXT, interest TEXT, message TEXT, language TEXT NOT NULL DEFAULT 'ru', source_page TEXT, utm_json TEXT NOT NULL DEFAULT '{}', consent_version TEXT NOT NULL, consent_at TEXT NOT NULL, ip TEXT, status_changed_at TEXT, status_changed_by TEXT, notified_at TEXT )

-- table moderation_events on moderation_events
CREATE TABLE moderation_events ( id INTEGER PRIMARY KEY AUTOINCREMENT, draft_id TEXT NOT NULL, request_id TEXT NOT NULL, action TEXT NOT NULL, actor TEXT NOT NULL, comment_text TEXT, created_at TEXT NOT NULL, UNIQUE(request_id) )

-- table moderator_accounts on moderator_accounts
CREATE TABLE moderator_accounts ( account_id TEXT PRIMARY KEY, login TEXT NOT NULL UNIQUE COLLATE NOCASE, role TEXT NOT NULL DEFAULT 'moderator', password_hash TEXT, email TEXT, email_verified_at TEXT, display_name TEXT, status TEXT NOT NULL DEFAULT 'active', login_2fa_enabled INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, created_by TEXT, updated_at TEXT NOT NULL, password_changed_at TEXT, last_login_at TEXT , access_requested_at TEXT, access_request_note TEXT, monthly_budget_rub_micros INTEGER, privacy_consent_version TEXT, privacy_consent_at TEXT)

-- table moderator_identities on moderator_identities
CREATE TABLE moderator_identities ( id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT NOT NULL, provider TEXT NOT NULL, subject TEXT NOT NULL, login_hint TEXT, email_hint TEXT, linked_at TEXT NOT NULL, linked_by TEXT, last_login_at TEXT, UNIQUE(provider, subject) )

-- table moderator_sessions on moderator_sessions
CREATE TABLE moderator_sessions ( session_id TEXT PRIMARY KEY, account_id TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, revoked_at TEXT, revoked_by TEXT, revoke_reason TEXT, auth_method TEXT NOT NULL, ip TEXT, user_agent TEXT )

-- table news_normalized on news_normalized
CREATE TABLE news_normalized ( id INTEGER PRIMARY KEY AUTOINCREMENT, source_name TEXT NOT NULL, title TEXT NOT NULL, canonical_url TEXT NOT NULL, dedup_signature TEXT NOT NULL, language TEXT NOT NULL, quality_score REAL NOT NULL, published_at TEXT NOT NULL, UNIQUE(canonical_url, dedup_signature) )

-- table news_raw on news_raw
CREATE TABLE news_raw ( id INTEGER PRIMARY KEY AUTOINCREMENT, source_name TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL, language TEXT NOT NULL, published_at TEXT NOT NULL, fetched_at TEXT NOT NULL )

-- table oauth_states on oauth_states
CREATE TABLE oauth_states ( state TEXT PRIMARY KEY, provider TEXT NOT NULL DEFAULT 'yandex', mode TEXT NOT NULL, code_verifier TEXT NOT NULL, account_id TEXT, redirect_to TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, ip TEXT )

-- table owner_sources on owner_sources
CREATE TABLE owner_sources ( id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT NOT NULL, topic_slug TEXT NOT NULL, url TEXT NOT NULL, host TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'catalog', state TEXT NOT NULL, origin TEXT NOT NULL, title TEXT, why TEXT, tier INTEGER, language TEXT, feed_url TEXT, feed_kind TEXT, feed_status TEXT, feed_last_entry_at TEXT, brief_version INTEGER, checked_at TEXT, next_check_at TEXT, failures INTEGER NOT NULL DEFAULT 0, error TEXT, added_at TEXT NOT NULL, added_by TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT, UNIQUE(account_id, topic_slug, url) )

-- table policy_decisions on policy_decisions
CREATE TABLE policy_decisions ( id INTEGER PRIMARY KEY AUTOINCREMENT, decision_id TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, account_id TEXT NOT NULL, topic_slug TEXT, brief_version INTEGER, kind TEXT NOT NULL, trigger TEXT, policy_version INTEGER NOT NULL, tier TEXT, primary_code TEXT, codes_json TEXT NOT NULL DEFAULT '[]', outcome TEXT NOT NULL, votes_json TEXT NOT NULL DEFAULT '[]', dictionary_json TEXT NOT NULL DEFAULT '[]', conditions_json TEXT NOT NULL DEFAULT '[]', actor TEXT NOT NULL, comment TEXT, refers_to TEXT, input_sha256 TEXT, input_text TEXT )

-- table policy_denylist on policy_denylist
CREATE TABLE policy_denylist ( id INTEGER PRIMARY KEY AUTOINCREMENT, address TEXT NOT NULL, kind TEXT NOT NULL, register TEXT NOT NULL, entry_ref TEXT, entry_name TEXT, source_url TEXT, status TEXT NOT NULL DEFAULT 'active', added_at TEXT NOT NULL, added_by TEXT NOT NULL, removed_at TEXT, removed_by TEXT, note TEXT, UNIQUE(address, kind, register) )

-- table policy_names on policy_names
CREATE TABLE policy_names ( id INTEGER PRIMARY KEY AUTOINCREMENT, register TEXT NOT NULL, entry_ref TEXT NOT NULL, entity_kind TEXT NOT NULL, name TEXT NOT NULL, normalized TEXT NOT NULL, form TEXT NOT NULL DEFAULT 'register', mark_kind TEXT, included_on TEXT, excluded_on TEXT, status TEXT NOT NULL DEFAULT 'active', added_at TEXT NOT NULL, added_by TEXT NOT NULL, removed_at TEXT, UNIQUE(register, entry_ref, normalized) )

-- table policy_sync_runs on policy_sync_runs
CREATE TABLE policy_sync_runs ( id INTEGER PRIMARY KEY AUTOINCREMENT, register TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL, source_url TEXT, source_updated_at TEXT, content_sha256 TEXT, entries_read INTEGER, entries_in_force INTEGER, added INTEGER, removed INTEGER, diff_json TEXT NOT NULL DEFAULT '{}', error TEXT, notified_at TEXT )

-- table post_drafts on post_drafts
CREATE TABLE post_drafts ( draft_id TEXT PRIMARY KEY, state TEXT NOT NULL, body_ru TEXT NOT NULL, body_en TEXT, image_url TEXT, source_links_json TEXT NOT NULL, created_at TEXT NOT NULL, moderation_deadline_at TEXT NOT NULL, regenerate_attempts INTEGER NOT NULL DEFAULT 0, skip_reason TEXT, metadata_json TEXT NOT NULL DEFAULT '{}', scheduled_post_date TEXT, scheduled_publish_at TEXT, parent_draft_id TEXT , owner_account_id TEXT)

-- table post_image_links on post_image_links
CREATE TABLE post_image_links ( id INTEGER PRIMARY KEY AUTOINCREMENT, image_id INTEGER NOT NULL, owner_kind TEXT NOT NULL, owner_id TEXT NOT NULL, image_prompt TEXT, prompt_source TEXT, provider TEXT, created_at TEXT NOT NULL, UNIQUE(image_id, owner_kind, owner_id) )

-- table post_images on post_images
CREATE TABLE post_images ( id INTEGER PRIMARY KEY AUTOINCREMENT, sha256 TEXT NOT NULL UNIQUE, media_type TEXT NOT NULL, bytes BLOB NOT NULL, created_at TEXT NOT NULL )

-- table published_posts on published_posts
CREATE TABLE published_posts ( id INTEGER PRIMARY KEY AUTOINCREMENT, draft_id TEXT NOT NULL UNIQUE, post_date TEXT NOT NULL, body_ru TEXT NOT NULL, body_en TEXT, image_url TEXT NOT NULL, source_links_json TEXT NOT NULL, created_at TEXT NOT NULL, visibility TEXT NOT NULL DEFAULT 'public' )

-- table runtime_settings on runtime_settings
CREATE TABLE runtime_settings ( key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT )

-- table security_events on security_events
CREATE TABLE security_events ( id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, event_type TEXT NOT NULL, outcome TEXT NOT NULL, account_id TEXT, target_account_id TEXT, login_attempted TEXT, auth_method TEXT, session_id TEXT, ip TEXT, user_agent TEXT, reason TEXT, payload_json TEXT NOT NULL DEFAULT '{}' )

-- table sources on sources
CREATE TABLE sources ( id INTEGER PRIMARY KEY AUTOINCREMENT, source_name TEXT NOT NULL UNIQUE, source_type TEXT NOT NULL )

-- table sqlite_sequence on sqlite_sequence
CREATE TABLE sqlite_sequence(name,seq)

-- table surface_accounts on surface_accounts
CREATE TABLE surface_accounts ( surface_id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0, config_json TEXT NOT NULL DEFAULT '{}', secret_ciphertext BLOB, secret_hint TEXT, secret_updated_at TEXT, status TEXT NOT NULL DEFAULT 'unverified', status_checked_at TEXT, status_detail TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, created_by TEXT, owner_account_id TEXT, UNIQUE(kind, title) )

-- table surface_content on surface_content
CREATE TABLE surface_content ( id INTEGER PRIMARY KEY AUTOINCREMENT, surface_id TEXT NOT NULL, entity_kind TEXT NOT NULL, entity_key TEXT NOT NULL, title_override TEXT, body_override TEXT, image_url_override TEXT, adapted_by TEXT, adapted_at TEXT, metadata_json TEXT NOT NULL DEFAULT '{}', updated_at TEXT NOT NULL, updated_by TEXT, UNIQUE(surface_id, entity_kind, entity_key) )

-- table surface_publications on surface_publications
CREATE TABLE surface_publications ( id INTEGER PRIMARY KEY AUTOINCREMENT, surface_id TEXT NOT NULL, entity_kind TEXT NOT NULL, entity_key TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'idle', scheduled_at TEXT, claimed_at TEXT, published_at TEXT, external_id TEXT, external_url TEXT, attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at TEXT, last_error TEXT, idempotency_key TEXT, content_hash TEXT, followup_ids_json TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(surface_id, entity_kind, entity_key) )

-- table surface_showcases on surface_showcases
CREATE TABLE surface_showcases ( surface_id TEXT PRIMARY KEY, slug TEXT NOT NULL, token TEXT NOT NULL UNIQUE, enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, created_by TEXT, updated_at TEXT NOT NULL, updated_by TEXT, token_rotated_at TEXT )

-- table topic_briefs on topic_briefs
CREATE TABLE topic_briefs ( id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT NOT NULL, topic_slug TEXT NOT NULL, version INTEGER NOT NULL, level TEXT NOT NULL DEFAULT 'topic', state TEXT NOT NULL, tier TEXT, verdict TEXT, primary_code TEXT, codes_json TEXT NOT NULL DEFAULT '[]', policy_version INTEGER, conditions_json TEXT NOT NULL DEFAULT '[]', approved_by TEXT, approved_at TEXT, approved_policy_version INTEGER, brief_json TEXT NOT NULL, origin TEXT NOT NULL, created_at TEXT NOT NULL, created_by TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT, UNIQUE(account_id, topic_slug, version) )

-- table usage_rate_checks on usage_rate_checks
CREATE TABLE usage_rate_checks ( id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL, checked_at TEXT NOT NULL, status TEXT NOT NULL, source TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '', rates_found INTEGER NOT NULL DEFAULT 0, rates_added INTEGER NOT NULL DEFAULT 0 )

-- table usage_rates on usage_rates
CREATE TABLE usage_rates ( id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL, model TEXT NOT NULL, unit TEXT NOT NULL, window TEXT NOT NULL DEFAULT 'any', currency TEXT NOT NULL, price_micros INTEGER NOT NULL, effective_from TEXT NOT NULL, source TEXT NOT NULL, note TEXT, created_at TEXT NOT NULL, created_by TEXT, UNIQUE(provider, model, unit, window, effective_from) )

-- table weekly_summaries on weekly_summaries
CREATE TABLE weekly_summaries ( id INTEGER PRIMARY KEY AUTOINCREMENT, week_key TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'published', body_ru TEXT NOT NULL, body_en TEXT, image_url TEXT, source_links_json TEXT NOT NULL, created_at TEXT NOT NULL, visibility TEXT NOT NULL DEFAULT 'public', metadata_json TEXT NOT NULL DEFAULT '{}' , owner_account_id TEXT, digest_id TEXT)
