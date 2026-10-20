from __future__ import annotations

import base64
import os
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.auth_passwords import describe_hash_problem
from app.calendar_logic import normalize_publish_time
from app.generation_profile import MODEL_ID_PATTERN
from app.surface_secrets import KEY_BYTES as SURFACE_KEY_BYTES


def _same_file(first: str, second: str) -> bool:
    """Whether two paths name one file: resolved -- `..` folded, links followed -- and, when both are there, by inode."""

    try:
        one, two = Path(first).resolve(), Path(second).resolve()
    except (OSError, RuntimeError):
        # A path that cannot be resolved is no proof of two files.
        return True
    if os.path.normcase(one) == os.path.normcase(two):
        return True
    try:
        return os.path.samefile(one, two)
    except OSError:
        # One of them is not there yet: the resolved names above decided.
        return False


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    cors_allow_origins: list[str] = Field(default_factory=list)
    public_api_base_url: str = ""
    session_secret: str = "local-development-session-secret-change-me"
    session_cookie_secure: bool = False
    session_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    session_cookie_domain: str | None = None

    publish_time: str = Field(default="09:00")
    timezone: str = Field(default="Europe/Moscow")
    items_per_post: int = Field(default=10, ge=1, le=30)
    moderation_required: bool = True
    moderation_sla_minutes: int = Field(default=30, ge=1, le=360)
    moderation_reminders_minutes: list[int] = Field(default_factory=lambda: [60, 30])
    on_moderation_timeout: Literal["skip"] = "skip"
    draft_lead_time_hours: int = Field(default=3, ge=1, le=24)
    max_regenerate_attempts: int = Field(
        default=0,
        ge=0,
        le=100,
        description="0 = unlimited moderator regenerations",
    )
    ru_ratio: float = Field(default=0.7, gt=0.0, lt=1.0)
    en_ratio: float = Field(default=0.3, gt=0.0, lt=1.0)
    default_style: str = "brief"
    humor_topic_style: str = "light"
    post_body_min_chars: int = Field(default=900, ge=100, le=5000)
    post_body_max_chars: int = Field(default=1400, ge=100, le=8000)
    post_without_image_allowed: bool = False
    image_required: bool = True
    # Mirror of `image_required` for the English translation: when true, a daily
    # draft or a digest without `body_en` is neither stored nor published.
    translation_required: bool = True
    # Multi-agent editorial review of a generated body. The author model writes,
    # an editor model scores it against `app.editorial_review.QUALITY_CRITERIA`,
    # and the author revises. `0` rounds disables the loop entirely and restores
    # the single-shot behaviour; the ceiling of 3 is the agreed round budget.
    editorial_review_enabled: bool = True
    editorial_review_max_rounds: int = Field(default=2, ge=0, le=3)
    editorial_review_min_score: int = Field(default=4, ge=1, le=5)
    # `same` reviews with the model that wrote the post. Naming a different
    # provider is the stronger setup -- two models miss different defects -- but
    # it needs that provider's credentials, so it stays opt-in.
    editorial_review_provider: Literal["same", "deepseek", "gigachat"] = "same"
    editorial_fact_check_enabled: bool = True
    # The knowledge sheet before the author (Generated Knowledge Prompting,
    # `app/knowledge.py`): one structured call per post. `false` writes from the
    # sources alone, as before -- the switch for an operational rollback.
    editorial_knowledge_enabled: bool = True
    # Ask the provider for JSON where a parser reads the answer -- the editor,
    # the fact-checker, the knowledge sheet, topic selection, source titles
    # (`structured-answers-v1`): DeepSeek's `json_object`, GigaChat's
    # `json_schema` with `strict`. A provider that refuses the format is asked
    # again without it. `false` sends the requests as before.
    llm_structured_output: bool = True
    # Unattended editorial budget for a Telegram/MAX adaptation. Independent of
    # the site post's `editorial_review_max_rounds`: a channel version is shorter
    # and needs a dedicated round count. `0` restores the single-shot rewrite.
    messenger_editorial_review_max_rounds: int = Field(default=3, ge=0, le=3)
    daily_topics: list[str] = Field(
        default_factory=lambda: [
            "llm_and_agents",
            "ai_in_business",
            "ai_in_development",
            "robotics_and_hardware",
            "ai_regulation_and_security",
        ]
    )
    # A keyword is found as a whole word, a Latin one with its plural; `*` at the
    # end of a word finds every word that begins with it
    # (`ContentGenerator.topic_relevance`). A stem whose family is one word goes
    # with the star (`нейросет*`); one that runs on into another family is
    # spelled out in forms: `агенты`, not `агент*` (`агентство`), `разработчик*`,
    # not `разработк*` (`разработка месторождения`), `этика`, not `этик*`
    # (`этикетка`). `tests/test_source_relevance.py` holds each rubric to both.
    topic_keywords: dict[str, list[str]] = Field(
        default_factory=lambda: {
            "llm_and_agents": [
                "llm", "agent", "copilot", "gpt", "claude", "prompt",
                "агент", "агенты", "агентов", "ии-агент*", "ai-агент*", "агентн*",
                "промпт*", "нейросет*", "языков* модел*",
            ],
            "ai_in_business": [
                "startup", "funding", "enterprise", "productivity",
                "рынок", "рынк*", "бизнес", "бизнеса", "бизнесу", "бизнесе",
                "стартап*", "внедрен*", "корпоративн*",
            ],
            "ai_in_development": [
                "open source", "open-source", "framework", "model release", "api", "benchmark", "sdk",
                "фреймворк*", "релиз*", "открытый код", "открытым кодом", "открытого кода", "разработчик*",
            ],
            "robotics_and_hardware": [
                "robot*", "drone", "chip", "npu", "gpu", "edge ai",
                "робот*", "дрон", "дроны", "дронов", "чип", "чипы", "чипов", "железо", "нейроморф*",
            ],
            "ai_regulation_and_security": [
                "safety", "regulation", "compliance", "ethics", "privacy", "risk",
                "регулирован*", "этика", "этики", "этике", "безопасност*", "конфиденциальн*", "риск*",
            ],
        }
    )
    topic_selection_min_items: int = Field(default=3, ge=1, le=20)

    rss_urls: list[str] = Field(default_factory=list)
    gnews_api_key: str = ""
    gnews_language: str = "en"
    gnews_query: str = "artificial intelligence"
    gnews_max_items: int = Field(default=20, ge=1, le=100)
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com/v1/chat/completions"
    deepseek_model: str = "deepseek-v4-flash"
    # Catalogue endpoint, kept as its own setting rather than derived from the
    # chat URL: the two providers put `/models` under different prefixes (`/v1`
    # vs `/api/v1`), so any string surgery on the URL above is wrong for one of
    # them the day it is written.
    deepseek_models_url: str = "https://api.deepseek.com/v1/models"
    # Budget for an authoring call that reasons (DeepSeek V4 with thinking on,
    # or left at its default). It used to borrow the cover provider's timeout,
    # so raising the cover budget silently raised this one too -- and this one
    # is held under `db.lock` whenever the scheduler tick generates.
    llm_thinking_timeout_seconds: int = Field(default=120, ge=10, le=600)
    # The DeepSeek model of the Discovery v2 tasks (topic brief, query plan,
    # grading, policy vote), apart from `deepseek_model`, which writes the
    # posts: the two move separately (decision R-D36 of
    # docs/discovery/stage2/plan.md). The default is the id production pins.
    # Since 2026-09-10 DeepSeek routes it "temporarily" to V4.1-Flash, whose own
    # id is `deepseek-flash` (docs/discovery/06-llm.md L9.4); the switch waits
    # until `raw_usage.model` on a backup copy shows what serves the old id.
    discovery_llm_model: str = "deepseek-v4-flash"
    # The synchronisation of the topic policy's registers by the `discovery`
    # job (step DS-1.3b of docs/discovery/stage2/plan.md, §2.4): the lists of
    # the Ministry of Justice and the Bank of Russia's warning list, daily.
    # Off in code, on with wave 1 after the counters act of schema S1. Off --
    # or a mandatory register without a successful synchronisation for 72
    # hours -- keeps the policy closed (I-D11): no search of v2, no GNews query
    # in `enforce`, no topic verdict "allowed".
    policy_sync_enabled: bool = False
    # The switches of Discovery v2 (docs/discovery/stage2/plan.md §2.4), off in
    # code. `discovery_enabled` lets v2 work at all: the brief, the votes of the
    # topic policy, and later the catalogue and the runs. `discovery_live_enabled`
    # lets a stored `live` of anybody but the administrator act as `live`; until
    # then it acts as `shadow` (decision R-D27: not before the lawyer answers).
    # The administrator's switch of new paid steps lives in the database, not
    # here: it is flipped without a deploy (`app/discovery/modes.py`).
    discovery_enabled: bool = False
    discovery_live_enabled: bool = False
    # Alice AI LLM Flash, the second voice of the topic policy (level T, step
    # DS-1.5): Yandex AI Studio, OpenAI-compatible chat completions. The address
    # is the one the provider's own SDK (yandex-ai-studio-sdk) sends them to; the
    # key is the service account's the owner issues for Discovery (decision
    # R-D37), with its folder. The model id could not be read in any documentation
    # this service reaches -- the pages answer a robot with a captcha -- so it is a
    # setting, and a wrong id is an edit of `.env`; the ledger prices it by the
    # bare id (`require_billing` refuses an id without a rate before the network).
    discovery_yandex_api_key: str = ""
    discovery_yandex_folder_id: str = ""
    discovery_alice_url: str = "https://llm.api.cloud.yandex.net/v1/chat/completions"
    discovery_alice_model: str = "aliceai-llm-flash"
    # Yandex Search API for Discovery v2 (step DS-2.6, `app/discovery/search_client.py`):
    # web search, deferred and synchronous, and Wordstat, under the same key and
    # folder of `signal-desk-discovery` -- one account with the role
    # `search-api.webSearch.user` beside the AI one, one key with the scope
    # `yc.search-api.execute` beside the AI ones (R-D37, plan §6). The hosts are
    # the ones Yandex Cloud's registry of endpoints names for the services
    # `searchapi` and `operation`; the paths are the proto's and live in the
    # client. Without the key or the folder nothing is sent (`not_configured`).
    discovery_search_url: str = "https://searchapi.api.cloud.yandex.net"
    discovery_operation_url: str = "https://operation.api.cloud.yandex.net"
    gigachat_api_key: str = ""
    # Since 2026-07-17 Sber's target address for every client is api.giga.chat;
    # the old gigachat.devices.sberbank.ru keeps serving earlier connections
    # and is to be retired, and structured output is documented for the new
    # one only. The token is still issued by ngw.devices.sberbank.ru. Both
    # hosts chain to the Russian Trusted Root CA of app/certs/ (step DS-0.10
    # of docs/discovery/stage2/plan.md; developers.sber.ru, GigaChat API,
    # "URL для подключения", checked 2026-10-11). An `.env` that names the old
    # address overrides these defaults until it is edited.
    gigachat_base_url: str = "https://api.giga.chat/v1/chat/completions"
    gigachat_oauth_url: str = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
    gigachat_models_url: str = "https://api.giga.chat/v1/models"
    gigachat_scope: str = "GIGACHAT_API_PERS"
    gigachat_model: str = "GigaChat-2-Max"
    # Price sources for the spend ledger. DeepSeek publishes a server-rendered
    # price table that can be parsed; the other two have no machine-readable
    # source, so an owner may point the service at a JSON feed of their own
    # (`{"rates": [{"model", "unit", "window", "currency", "price",
    # "effective_from"}]}`). A feed, when set, replaces the built-in page parser.
    # Empty everywhere means "no source": the tab asks for the price by hand.
    usage_price_source_deepseek: str = "https://api-docs.deepseek.com/quick_start/pricing"
    usage_price_feed_deepseek: str = ""
    usage_price_feed_gigachat: str = ""
    usage_price_feed_yandexart: str = ""
    usage_price_fetch_timeout_seconds: int = Field(default=20, ge=5, le=120)
    # How often the scheduler re-checks, and after how long without a
    # successful check a source-backed price list is reported as stale.
    usage_rates_sync_hours: int = Field(default=24, ge=1, le=168)
    usage_rates_stale_hours: int = Field(default=36, ge=1, le=720)
    yandex_art_api_key: str = ""
    yandex_art_folder_id: str = ""
    # Yandex AI Studio switched off the asynchronous image API and the
    # yandex-art model on 2026-09-07. Only the synchronous OpenAI-compatible
    # Images API remains, so there is no mode to select any more. A stale
    # YANDEX_ART_API_MODE left in a deployed .env is ignored: `extra="ignore"`.
    yandex_art_images_url: str = "https://ai.api.cloud.yandex.net/v1/images/generations"
    yandex_art_model: str = "aliceai-image-art-3.0"
    # Empty means "send no size at all" and let the model pick its own default.
    yandex_art_image_size: str = "1024x1024"
    # The API answers synchronously, so one request waits out the whole
    # generation. Held while the caller owns `db.lock`, so the budget is also a
    # ceiling on how long a publication can stall every other request.
    yandex_art_request_timeout_seconds: int = Field(default=120, ge=10, le=600)
    yandex_art_prompt_max_chars: int = Field(default=500, ge=100, le=500)
    yandex_art_style: str = "digital illustration"

    content_provider: Literal["auto", "local", "deepseek", "gigachat"] = "auto"
    image_provider: Literal["auto", "local", "yandexart"] = "auto"
    source_provider: Literal["auto", "local", "real"] = "auto"
    scheduler_enabled: bool = False
    scheduler_interval_seconds: int = Field(default=30, ge=5, le=300)
    scheduler_auto_publish_approved: bool = True

    moderator_login: str = Field(default="moderator", min_length=3)
    moderator_password: str = Field(default="stage1-demo", min_length=6)
    moderator_password_hash: str = ""
    session_cookie_name: str = Field(default="ai_news_session", min_length=3)
    session_ttl_minutes: int = Field(default=480, ge=30, le=1440)
    moderator_token: str = Field(default="change-me-token", min_length=8)
    # Seeds the bootstrap account's address. Only a seed: once the account row
    # exists the database is authoritative and this value is ignored.
    # Единственный адрес, которому разрешена роль администратора. Проверяется на
    # каждом пути, ведущем к этой роли: посев, приглашение, смена роли, смена
    # адреса. Значение вынесено в настройку, а не зашито в код, чтобы личный
    # адрес не попадал в историю репозитория и в опубликованный образ; сменить
    # его может только тот, кто и так владеет сервером.
    # The default is a placeholder on purpose: production refuses it below.
    admin_email: str = "admin@example.com"
    # Re-seeds the bootstrap account's credentials from this file at startup.
    # The escape hatch for an operator who can restart the container but cannot
    # get a shell inside it; production configuration refuses it.
    moderator_bootstrap_reset: bool = False
    # How stale a session's `last_seen_at` may get before a request refreshes it.
    # Writing on every request would put a SQLite write under the shared
    # connection lock on the hot path of every authenticated route.
    session_touch_interval_seconds: int = Field(default=60, ge=0, le=3600)
    # Addresses and user agents in the security journal are personal data, and an
    # unauthenticated endpoint writes a row per failed attempt, so the journal
    # cannot grow forever.
    security_audit_retention_days: int = Field(default=180, ge=7, le=3650)
    # How long the session history stays browsable. A separate window from the
    # journal's because it answers a different question -- who was signed in,
    # from where, and how the session ended -- but the same default, because the
    # rows carry the same personal data and the two horizons should not drift
    # apart unless an operator means them to.
    session_history_retention_days: int = Field(default=180, ge=7, le=3650)
    # Reverse proxies whose `X-Forwarded-For` may be believed. Empty means the
    # socket peer is the client, which is correct for a direct local run and
    # wrong behind Caddy -- hence the production rule below.
    trusted_proxy_ips: list[str] = Field(default_factory=list)
    login_attempt_limit: int = Field(default=5, ge=1, le=50)
    login_attempt_window_minutes: int = Field(default=15, ge=1, le=1440)

    # Applications from the landing page (`presale-landing-leads-v1`). What a
    # visitor sees is the administrator's switch of the page in the console
    # (`app/landing.py`, off by default): the form accepts while the page is on.
    # `leads_enabled` is the operator's hard off on top of it -- `false` closes
    # `POST /api/public/leads` (404) whatever the page; the administrator's
    # routes for collected leads stay open regardless. The notification goes to
    # `leads_notify_email` -- the operator's box by default (owner, 2026-09-25)
    # -- or to `admin_email` when it is set empty. Retention is the contact's
    # own window; the address stored with the row follows
    # `security_audit_retention_days`.
    leads_enabled: bool = True
    leads_notify_email: str = "ainewsdesk4u@gmail.com"
    leads_retention_days: int = Field(default=365, ge=30, le=3650)

    # Verification codes. A six-digit code is only as strong as these limits, so
    # they are the security control -- not the code length.
    auth_challenge_ttl_minutes: int = Field(default=10, ge=1, le=60)
    auth_challenge_max_attempts: int = Field(default=5, ge=1, le=20)
    auth_challenge_resend_seconds: int = Field(default=60, ge=15, le=900)
    auth_challenge_max_sends_per_hour: int = Field(default=5, ge=1, le=50)
    # A password-reset link (`moderator-password-recovery-v1`) carries a 256-bit
    # secret rather than six digits, so its lifetime is not what protects it;
    # it is longer than a sign-in code's because a mail is read later than a
    # code is typed. The other limits above apply to it as they are.
    password_reset_ttl_minutes: int = Field(default=30, ge=10, le=60)
    # Self-service password reset by emailed link. Off by default, so a release
    # behaves as the one before it until the owner turns it on after checking
    # the stand: off, `POST /api/auth/password/forgot` and `/reset` answer 404
    # and `GET /api/auth/session` reports `password_reset: false`. It needs
    # outgoing mail and an https FRONTEND_BASE_URL, which production already
    # requires below.
    password_reset_enabled: bool = False
    # Forces the second factor on for every account that has a verified address,
    # overriding the per-account switch. Off by default so a broken mail provider
    # can never lock the editorial team out of the console.
    login_2fa_required: bool = False

    # Outgoing mail. The default host is Yandex Cloud Postbox; the same code
    # talks to Yandex 360 or any other provider by changing these values.
    email_provider: Literal["auto", "smtp", "local"] = "auto"
    smtp_host: str = ""
    smtp_port: int = Field(default=465, ge=1, le=65535)
    smtp_use_ssl: bool = True
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_from_name: str = "AI News Desk"
    smtp_timeout_seconds: int = Field(default=15, ge=3, le=120)

    # Yandex ID. An additional way in, never the only one: the password path is
    # always kept, so an outage at oauth.yandex.ru cannot close the console.
    yandex_oauth_enabled: bool = False
    yandex_oauth_client_id: str = ""
    yandex_oauth_client_secret: str = ""
    # Must be registered verbatim in the Yandex OAuth application.
    yandex_oauth_redirect_uri: str = ""
    yandex_oauth_authorize_url: str = "https://oauth.yandex.ru/authorize"
    yandex_oauth_token_url: str = "https://oauth.yandex.ru/token"
    yandex_oauth_userinfo_url: str = "https://login.yandex.ru/info?format=json"
    yandex_oauth_scope: str = "login:info login:email"
    yandex_oauth_state_ttl_minutes: int = Field(default=10, ge=1, le=60)
    # Where the console lives, for the redirect back after the handshake. The
    # frontend is a separate static host, so this is not the API's own origin.
    frontend_base_url: str = ""
    sqlite_path: str = "data/service.sqlite3"
    # The search file of Discovery v2 (ADR-D03, `app/discovery/store.py`): the
    # candidates, texts, vectors and caches of the runs, in a second SQLite
    # file outside the backup. Made only while `discovery_enabled` is on,
    # opened whenever it exists; `:memory:` in the tests.
    discovery_sqlite_path: str = "data/discovery.sqlite3"

    # Publication surfaces -- Telegram, Dzen and MAX. Off by default: an
    # installation that has not configured a surface must behave exactly as it
    # did before they existed, and the scheduler must not spend a pass looking
    # for work that cannot exist.
    surfaces_enabled: bool = False
    # Base64 of 32 random bytes; seals surface credentials in SQLite. Kept apart
    # from `session_secret` because the two have opposite rotation costs:
    # rotating a session secret signs everyone out and is routine, rotating this
    # one destroys every stored credential.
    surface_secret_key: str = ""
    # How long a dispatch may hold a claim before it is treated as interrupted.
    # Generous on purpose: the cost of waiting is a late post, and the cost of
    # deciding too early is a second copy of a post in a public channel.
    surface_claim_lease_seconds: int = Field(default=300, ge=30, le=3600)
    surface_max_attempts: int = Field(default=3, ge=1, le=10)
    surface_retry_base_seconds: int = Field(default=60, ge=10, le=3600)
    # Outbound wait for Telegram and MAX. Dzen is pull: there is no publisher
    # round-trip at dispatch time, so this setting does not apply to it.
    surface_request_timeout_seconds: int = Field(default=30, ge=5, le=120)
    # Adapt every new daily post and digest for the surfaces as soon as it is
    # written, on a worker thread, so the moderator opens a material whose
    # Telegram and Dzen versions already exist. Off means the versions are
    # written only when a moderator presses "Adapt".
    surface_auto_adapt: bool = True
    # Reaching Telegram from a network that blocks it. Both are empty by default
    # and change nothing; either one on its own is enough, and they are scoped to
    # Telegram on purpose.
    #
    # Setting `HTTPS_PROXY` in the environment would appear to do the same job
    # and would be a mistake: `app/http_client.py` is shared by every outbound
    # call in the service, so it would also route the DeepSeek, GigaChat, Yandex
    # ART and Yandex OAuth traffic -- credentials included -- through a foreign
    # hop, to reach services that were never blocked.
    #
    # `telegram_api_base_url` points at a host that forwards to the Bot API: a
    # reverse proxy of your own, or a self-hosted `telegram-bot-api`. TLS
    # terminates there, so it has to be a host you control, and production
    # requires https.
    telegram_api_base_url: str = "https://api.telegram.org"
    # An HTTP proxy used only for Telegram calls. `http://` here is not a
    # downgrade: urllib issues a CONNECT and the TLS session is negotiated end to
    # end with Telegram, so the bot token is never exposed to the proxy.
    telegram_proxy_url: str = ""
    # Host of the MAX Bot API. Default is the documented production origin.
    # TLS terminates there, so production requires https -- the bot token is
    # sent to it in the Authorization header. There is no MAX proxy setting:
    # unlike Telegram, MAX is reachable from the networks this service runs on,
    # and a shared HTTPS_PROXY would still be the wrong tool.
    max_api_base_url: str = "https://platform-api2.max.ru"
    # An additional CA file (PEM) loaded next to the system store: the root of
    # Минцифры's НУЦ, which `platform-api2.max.ru` and Sber's endpoints chain to
    # and `python:3.11-slim` does not ship. In the image the same root goes into
    # the system store from `app/certs/` (see Dockerfile), so this is for a venv.
    tls_ca_bundle: str = ""
    # While the root is absent the MAX and GigaChat adapters retry a failed
    # certificate check without verification -- every production call to MAX
    # ran that way (review finding N-11). Off once the root is in place; on is
    # reported as a production warning so it cannot go unnoticed.
    tls_insecure_retry: bool = True
    # Dzen reads the whole feed on every poll and gives up after 10 seconds and
    # 10 MB, so the window is bounded by item count rather than by history.
    dzen_feed_max_items: int = Field(default=50, ge=1, le=500)
    # Where a reader's copy of a publication lives. Dzen requires one article per
    # resolvable URL on the domain whose ownership was verified with it, so this
    # is the reader site.
    #
    # Empty is a supported answer, not an omission: `public_base_url` below then
    # uses the API origin, which is the setup where the operator verifies the API
    # domain with Dzen instead. `deploy/Caddyfile` exempts `/feeds/*` and
    # `/news/*` from that domain's `noindex` so a crawler can read them.
    public_site_base_url: str = ""
    # The form a channel showcase's address is written in (channel-showcase-v1,
    # design D2), on the reader's site (`FRONTEND_BASE_URL`). `fragment` --
    # `/c/#<slug>/<token>` -- asks nothing of the static host; `path` --
    # `/c/<slug>/<token>` -- needs it to run `c/.htaccess`, which the REG.RU
    # check P-2 has to prove first. The page reads both forms forever: a link
    # already sent to MAX cannot be edited, whichever way this is switched.
    channel_showcase_addressing: Literal["fragment", "path"] = "fragment"

    @property
    def public_base_url(self) -> str:
        """The origin a reader's copy of a publication is addressed on.

        One definition rather than three: the surface service, the Dzen feed and
        the production warning each had their own copy of this `or` chain, and a
        rule that disagreed with the fallback it was describing is what refused a
        deployment of a working configuration.

        The reader site wins when it is set; otherwise the API origin serves the
        publication pages itself.
        """

        return (self.public_site_base_url or self.public_api_base_url or "").rstrip("/")

    @field_validator("publish_time")
    @classmethod
    def validate_publish_time(cls, value: str) -> str:
        # `PUBLISH_TIME` seeds a value the moderator can later change in the console,
        # so both paths validate through the same rule.
        return normalize_publish_time(value)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except Exception as exc:  # pragma: no cover - defensive
            raise ValueError(f"unsupported timezone: {value}") from exc
        return value

    @field_validator("daily_topics")
    @classmethod
    def validate_daily_topics(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value if item and item.strip()]
        if len(cleaned) < 5:
            raise ValueError("daily_topics must contain at least 5 non-empty topics")
        return cleaned

    @field_validator("topic_keywords")
    @classmethod
    def validate_topic_keywords(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        cleaned: dict[str, list[str]] = {}
        for topic, keywords in value.items():
            topic_key = topic.strip()
            if not topic_key:
                continue
            normalized_keywords = [word.strip() for word in keywords if word and word.strip()]
            cleaned[topic_key] = normalized_keywords
        return cleaned

    @field_validator("discovery_llm_model")
    @classmethod
    def validate_discovery_llm_model(cls, value: str) -> str:
        # The shape a preset's model id is held to, read from the same pattern so
        # the two cannot drift. Shape only: whether the id can be paid for is the
        # ledger's answer (`require_billing`), and a list of ids would go stale.
        # Empty is refused rather than defaulted -- leaving the variable out is
        # what gives the default.
        model = value.strip()
        if not MODEL_ID_PATTERN.match(model):
            raise ValueError(
                "discovery_llm_model must be a model id: Latin letters, digits, '.', '_', ':' "
                "or '-', 1 to 64 characters"
            )
        return model

    @field_validator("discovery_alice_model")
    @classmethod
    def validate_discovery_alice_model(cls, value: str) -> str:
        # The model of a URI `gpt://<folder>/<model>[/<branch>]`: the same shape
        # as any model id, and AI Studio's branch (`latest`, `rc`) when one is
        # named. The folder is not written here -- it is the folder setting's.
        model, _, branch = value.strip().partition("/")
        if not MODEL_ID_PATTERN.match(model) or (branch and not branch.isalnum()) or len(branch) > 16:
            raise ValueError(
                "discovery_alice_model must be a model id, optionally with a branch: "
                "'aliceai-llm-flash' or 'aliceai-llm-flash/latest'"
            )
        return value.strip()

    @field_validator("moderator_password_hash")
    @classmethod
    def validate_moderator_password_hash(cls, value: str) -> str:
        # The rule for what a stored credential looks like lives with the verifier
        # that enforces it at login; a second copy here would eventually drift and
        # accept a hash the login path rejects.
        if not value:
            return value
        problem = describe_hash_problem(value)
        if problem is not None:
            raise ValueError(f"moderator_password_hash is invalid: {problem}")
        return value

    @model_validator(mode="after")
    def validate_content_rules(self) -> "Settings":
        """Ratios, lengths and topics -- the rules that shape a post."""

        if round(self.ru_ratio + self.en_ratio, 6) != 1.0:
            raise ValueError("ru_ratio + en_ratio must equal 1.0")
        if self.post_body_min_chars > self.post_body_max_chars:
            raise ValueError("post_body_min_chars cannot exceed post_body_max_chars")
        if self.image_required and self.post_without_image_allowed:
            raise ValueError("post_without_image_allowed cannot be true when image_required is true")
        for topic in self.daily_topics:
            if topic not in self.topic_keywords:
                raise ValueError(f"topic_keywords must contain config for topic: {topic}")
        return self

    @model_validator(mode="after")
    def validate_discovery_sqlite_path(self) -> "Settings":
        # The search file is a second file with a connection, a lock and a
        # version of its own, and it is made again whenever its version is not
        # its code's (ADR-D03): pointed at the main database it would delete
        # the service's data on the first start. Compared as files, not as
        # spellings: `data/../data/service.sqlite3`, a link to the directory, a
        # hard link or another case on a disk that ignores it name the same
        # file (G-S2, finding A-5; the store refuses a file without its mark too).
        memory = ":memory:"
        if (
            self.discovery_sqlite_path != memory
            and self.sqlite_path != memory
            and _same_file(self.discovery_sqlite_path, self.sqlite_path)
        ):
            raise ValueError("discovery_sqlite_path must name another file than sqlite_path")
        return self

    @model_validator(mode="after")
    def validate_session_cookie(self) -> "Settings":
        if self.session_cookie_samesite == "none" and not self.session_cookie_secure:
            raise ValueError("session_cookie_secure must be true when session_cookie_samesite is 'none'")
        return self

    @model_validator(mode="after")
    def validate_email_transport(self) -> "Settings":
        # Port and transport have to agree. A mismatch fails inside `smtplib` in a
        # way that is very hard to read back from the traceback.
        if self.smtp_port == 465 and not self.smtp_use_ssl:
            raise ValueError("smtp_use_ssl must be true on port 465 (implicit TLS)")
        if self.smtp_port == 587 and self.smtp_use_ssl:
            raise ValueError("smtp_use_ssl must be false on port 587 (STARTTLS)")
        if self.email_provider == "smtp" and not (self.smtp_host and self.smtp_from):
            raise ValueError("smtp_host and smtp_from are required when email_provider is 'smtp'")
        return self

    @model_validator(mode="after")
    def validate_yandex_oauth(self) -> "Settings":
        if self.yandex_oauth_enabled and not (
            self.yandex_oauth_client_id
            and self.yandex_oauth_client_secret
            and self.yandex_oauth_redirect_uri
        ):
            raise ValueError(
                "yandex_oauth_client_id, yandex_oauth_client_secret and "
                "yandex_oauth_redirect_uri are required when yandex_oauth_enabled is true"
            )
        return self

    @model_validator(mode="after")
    def validate_production_hardening(self) -> "Settings":
        """Refuse to start a production process on development defaults.

        These used to live at the bottom of a validator named after the ratio
        check above, which is where a reader looking for "why is `*` rejected in
        CORS" would never think to look. Pydantic runs `mode="after"` validators
        in declaration order, so splitting them changes nothing about which
        message a bad `.env` produces first.
        """

        if self.app_env == "production":
            if not self.moderator_password_hash:
                raise ValueError("moderator_password_hash must be configured in production")
            if self.moderator_token == "change-me-token":
                raise ValueError("moderator_token must be changed in production")
            # The hash is what the service verifies against, but the plaintext
            # default is still the seed a fresh installation would bootstrap from,
            # and it is a literal published in this repository.
            if self.moderator_password == "stage1-demo":
                raise ValueError("moderator_password must be changed in production")
            if self.moderator_bootstrap_reset:
                raise ValueError("moderator_bootstrap_reset must be false in production")
            # The address pins the only administrator role; the placeholder is
            # published in this repository, so pinning it would pin nobody.
            if self.admin_email.strip().lower() == "admin@example.com":
                raise ValueError("admin_email must be set to the administrator's address in production")
            # Behind a reverse proxy the socket peer is always the proxy. Without
            # this list every caller shares one throttle bucket, so a single
            # attacker could lock out the whole editorial team.
            if not self.trusted_proxy_ips:
                raise ValueError("trusted_proxy_ips must list the reverse proxy in production")
            # Without a real transport there is no way to change a password and no
            # second factor -- both would fail at the moment they are needed.
            if self.email_provider == "local" or not (self.smtp_host and self.smtp_from):
                raise ValueError("an SMTP transport must be configured in production")
            if not self.frontend_base_url.startswith("https://"):
                raise ValueError("frontend_base_url must be an https origin in production")
            # The redirect target is registered with Yandex and receives the
            # authorization code, so it has to be the real API over TLS.
            if self.yandex_oauth_enabled and not self.yandex_oauth_redirect_uri.startswith("https://"):
                raise ValueError("yandex_oauth_redirect_uri must use HTTPS in production")
            if self.session_secret == "local-development-session-secret-change-me":
                raise ValueError("session_secret must be changed in production")
            if len(self.session_secret) < 32:
                raise ValueError("session_secret must contain at least 32 characters in production")
            if not self.session_cookie_secure:
                raise ValueError("session_cookie_secure must be true in production")
            if not self.cors_allow_origins:
                raise ValueError("cors_allow_origins must contain the production frontend origin")
            if "*" in self.cors_allow_origins:
                raise ValueError("cors_allow_origins cannot contain '*' in production")
            if any(not origin.startswith("https://") for origin in self.cors_allow_origins):
                raise ValueError("production CORS origins must use HTTPS")
            if self.surfaces_enabled:
                # Without a key the credentials cannot be sealed, and the only
                # alternatives are storing a bot token in cleartext or failing at
                # the moment a moderator saves the form. Refusing here is the one
                # option that fails before anything is written down.
                if not self.surface_secret_key:
                    raise ValueError(
                        "surface_secret_key is required when surfaces_enabled is true"
                    )
                try:
                    key_length = len(base64.b64decode(self.surface_secret_key, validate=True))
                except Exception:  # noqa: BLE001 - the reason is the message below
                    raise ValueError("surface_secret_key must be valid base64") from None
                if key_length != SURFACE_KEY_BYTES:
                    raise ValueError(
                        f"surface_secret_key must decode to {SURFACE_KEY_BYTES} bytes"
                    )
                # Telegram and MAX fetch a cover by URL and Dzen requires an
                # absolute `link`; all three are unreachable without a public origin.
                if not self.public_api_base_url.startswith("https://"):
                    raise ValueError(
                        "public_api_base_url must be an https origin when surfaces_enabled is true"
                    )
                # TLS terminates at whatever this points to, so a plaintext value
                # would put the bot token on the wire in clear. The proxy setting
                # is deliberately not held to this: there the TLS session runs
                # end to end with Telegram through a CONNECT tunnel.
                if not self.telegram_api_base_url.startswith("https://"):
                    raise ValueError(
                        "telegram_api_base_url must be an https origin: the bot token "
                        "is sent to it"
                    )
                if not self.max_api_base_url.startswith("https://"):
                    raise ValueError(
                        "max_api_base_url must be an https origin: the bot token "
                        "is sent to it"
                    )
            # The key of `signal-desk-discovery` travels to these in a header,
            # so a plaintext address would put it on the wire in clear. Checked
            # whatever the switches of Discovery v2 say: the polls of what was
            # paid for go out with them off (plan §2.4).
            for name in ("discovery_search_url", "discovery_operation_url", "discovery_alice_url"):
                if not str(getattr(self, name)).startswith("https://"):
                    raise ValueError(f"{name} must use https in production: the discovery key is sent to it")
        return self

    def tls_notice(self) -> str | None:
        """The one TLS compromise still in force, for the start-up log.

        Not a `production_warnings` item on purpose: `app.preflight` refuses a
        release on those, and every release today runs with the unverified
        fallback because the Минцифры root is not in the image yet. Refusing
        would block deployments without making anything safer; logging keeps
        the fact visible on every start until the root lands.
        """

        if not self.tls_insecure_retry:
            return None
        return (
            "tls_insecure_retry is on: MAX and GigaChat calls fall back to an unverified "
            "TLS connection when the Минцифры root is missing -- put the root into "
            "app/certs/ (or TLS_CA_BUNDLE) and set TLS_INSECURE_RETRY=false"
        )

    def production_warnings(self) -> list[str]:
        """Production settings that are wrong but must not stop the process.

        Every rule in `validate_production_hardening` refuses an *unsafe* start.
        This list is the other kind: configuration that makes the service less
        useful without making it dangerous. The distinction is operational, not
        stylistic -- a refusal here costs an outage.

        That is not hypothetical. `scheduler_enabled` was briefly enforced as a
        refusal, and the deployment of that release never started: the container
        stayed up, `/healthz` never answered, and the whole thing surfaced as
        `container signal-desk-api-1 is unhealthy` with no message anywhere.
        Turning a service that was merely idle into a service that is entirely
        gone is a bad trade, so the condition is reported instead:
        `app.preflight` fails the deployment on it *before* the running
        container is replaced, and `app.main` logs it on every start.
        """

        problems: list[str] = []
        if self.app_env == "production" and not self.scheduler_enabled:
            # The scheduler is the service: with it off there are no drafts and
            # no publications, and nothing else reports the difference -- the
            # process is healthy, the site simply stops being updated. It also
            # drives `purge_if_due`, so an instance with the flag off quietly
            # stops honouring the retention window it promises for the personal
            # data in `security_events`.
            problems.append(
                "scheduler_enabled is false in production: no drafts, no publications "
                "and no retention purge will run"
            )
        if self.app_env == "production" and self.surfaces_enabled and not self.public_base_url:
            # Only when there is no public origin at all. An empty
            # `public_site_base_url` on its own is not a fault: `public_base_url`
            # falls back to the API origin, which is a documented and supported
            # setup -- the operator verifies the API domain with Dzen instead of
            # the reader domain, and `deploy/Caddyfile` exempts `/feeds/*` and
            # `/news/*` from the domain's `noindex` for exactly that.
            #
            # This condition used to be `not self.public_site_base_url`, with a
            # message claiming the Dzen feed could not be built. Both halves were
            # wrong, and since `production_warnings()` is what `app/preflight.py`
            # refuses a deployment on, that mistake blocked releases of a
            # perfectly good configuration and sent the operator chasing a
            # problem that did not exist.
            problems.append(
                "no public origin is configured while surfaces are enabled: set "
                "public_site_base_url to the reader domain, or public_api_base_url "
                "to the API domain, so publications can carry a resolvable link"
            )
        if self.app_env == "production" and self.discovery_enabled:
            # Discovery v2 switched on (deployment guide §13) without what it
            # works with. Nothing here is unsafe -- v2 refuses every step it
            # cannot pay for or may not take -- but a release that switches it
            # on so does none of what it was switched on for, and says so only
            # in the log of each step.
            if not (self.discovery_yandex_api_key and self.discovery_yandex_folder_id):
                problems.append(
                    "discovery_enabled is true but discovery_yandex_api_key and discovery_yandex_folder_id "
                    "are not both set: no search, no embedding and no second vote of the topic policy can go out"
                )
            if not self.policy_sync_enabled:
                # I-D11: a mandatory register never synchronised is stale, and
                # a stale register stops every search, fetch and feed poll of v2.
                problems.append(
                    "discovery_enabled is true but policy_sync_enabled is false: the policy registers are "
                    "never synchronised, so v2 neither searches nor fetches anything (I-D11)"
                )
            if self.discovery_sqlite_path == ":memory:":
                problems.append(
                    "discovery_enabled is true with discovery_sqlite_path ':memory:': every restart loses the "
                    "day's pools and texts; put the search file on the data volume"
                )
        return problems


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
