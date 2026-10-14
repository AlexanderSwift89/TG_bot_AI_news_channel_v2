-- index idx_candidates_created on candidates
CREATE INDEX idx_candidates_created ON candidates(created_at)

-- index sqlite_autoindex_candidates_1 on candidates
(autoindex)

-- index idx_embeddings_keep on embeddings
CREATE INDEX idx_embeddings_keep ON embeddings(keep_until)

-- index sqlite_autoindex_embeddings_1 on embeddings
(autoindex)

-- index idx_feed_cache_fetched on feed_cache
CREATE INDEX idx_feed_cache_fetched ON feed_cache(fetched_at)

-- index sqlite_autoindex_feed_cache_1 on feed_cache
(autoindex)

-- index idx_fetch_log_created on fetch_log
CREATE INDEX idx_fetch_log_created ON fetch_log(created_at)

-- index idx_robots_cache_expires on robots_cache
CREATE INDEX idx_robots_cache_expires ON robots_cache(expires_at)

-- index sqlite_autoindex_robots_cache_1 on robots_cache
(autoindex)

-- index idx_stories_created on stories
CREATE INDEX idx_stories_created ON stories(created_at)

-- index sqlite_autoindex_stories_1 on stories
(autoindex)

-- index idx_texts_fetched on texts
CREATE INDEX idx_texts_fetched ON texts(fetched_at)

-- index idx_texts_keep on texts
CREATE INDEX idx_texts_keep ON texts(keep_until)

-- index sqlite_autoindex_texts_1 on texts
(autoindex)

-- table candidates on candidates
CREATE TABLE candidates ( id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, account_id TEXT NOT NULL, candidate_id TEXT NOT NULL, url TEXT NOT NULL, url_sha256 TEXT NOT NULL, host TEXT NOT NULL, channel TEXT NOT NULL, title TEXT, lead TEXT, language TEXT, published_at TEXT, date_source TEXT, story_id TEXT, score REAL, rank INTEGER, text_status TEXT, features_json TEXT NOT NULL DEFAULT '{}', flags_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(run_id, candidate_id) )

-- table embeddings on embeddings
CREATE TABLE embeddings ( provider TEXT NOT NULL, model TEXT NOT NULL, dims INTEGER NOT NULL, sha256 TEXT NOT NULL, vector BLOB NOT NULL, model_version TEXT, created_at TEXT NOT NULL, keep_until TEXT NOT NULL, PRIMARY KEY(provider, model, dims, sha256) )

-- table feed_cache on feed_cache
CREATE TABLE feed_cache ( url_sha256 TEXT PRIMARY KEY, etag TEXT, last_modified TEXT, body BLOB, body_sha256 TEXT, http_status INTEGER, entries INTEGER, fetched_at TEXT NOT NULL, changed_at TEXT )

-- table fetch_log on fetch_log
CREATE TABLE fetch_log ( id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, kind TEXT NOT NULL, account_id TEXT, run_id TEXT, url_sha256 TEXT NOT NULL, url TEXT, outcome TEXT NOT NULL, reason TEXT, http_status INTEGER, bytes INTEGER, elapsed_ms INTEGER, final_url TEXT, canonical TEXT )

-- table robots_cache on robots_cache
CREATE TABLE robots_cache ( origin TEXT PRIMARY KEY, http_status INTEGER, body TEXT, fetched_at TEXT NOT NULL, expires_at TEXT NOT NULL )

-- table stories on stories
CREATE TABLE stories ( run_id TEXT NOT NULL, story_id TEXT NOT NULL, head_candidate_id TEXT, size INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, PRIMARY KEY(run_id, story_id) )

-- table texts on texts
CREATE TABLE texts ( url_sha256 TEXT NOT NULL, fetched_on TEXT NOT NULL, body BLOB NOT NULL, chars INTEGER NOT NULL, text_sha256 TEXT NOT NULL, fetched_at TEXT NOT NULL, keep_until TEXT, PRIMARY KEY(url_sha256, fetched_on, text_sha256) )
