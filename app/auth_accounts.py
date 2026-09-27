"""Moderator accounts and the role rules that gate the console.

Stage 1 had exactly one anonymous moderator whose credentials lived in `.env`,
so `moderation_events.actor` could only ever say "some moderator". An account row
exists so the audit trail can name a person, so credentials can be changed
without SSH, and so access can be granted and withdrawn.

The seeding rule differs from the one `runtime_settings` uses for editorial
settings. There, `.env` is a value the console may reset back to. Here `.env`
only *seeds* the first account: once the row exists the database is
authoritative, and editing `.env` no longer changes the password. A credential
must not have a "restore from configuration" button, because that button would
be a way back in for anyone who can write the file.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

from app.auth_passwords import hash_password
from app.config import Settings
from app.db import Database
from app.time_utils import utc_now_naive
from app.usage_pricing import format_micros

ROLE_ADMIN = "admin"
ROLE_MODERATOR = "moderator"
# `guest` — это роль зарегистрированной учётной записи, а не отсутствие входа.
# Такой пользователь вошёл в систему, но прав на редакционную работу у него нет,
# пока администратор их не выдал: функционально он равен посетителю публичной
# ленты и видит только свою вкладку безопасности.
ROLE_GUEST = "guest"
ROLES: tuple[str, ...] = (ROLE_ADMIN, ROLE_MODERATOR, ROLE_GUEST)
# Роли, которые администратор может назначить через управление доступом.
# `admin` в этот набор не входит: её держит ровно один адрес (см. `ADMIN_EMAIL`).
ASSIGNABLE_ROLES: tuple[str, ...] = (ROLE_MODERATOR, ROLE_GUEST)

STATUS_ACTIVE = "active"
STATUS_DISABLED = "disabled"
STATUS_INVITED = "invited"
# Зарегистрировался сам, но адрес ещё не подтверждён: войти нельзя, логин занят.
STATUS_PENDING = "pending"
STATUSES: tuple[str, ...] = (STATUS_ACTIVE, STATUS_DISABLED, STATUS_INVITED, STATUS_PENDING)

# An admin can do everything a moderator can, plus grant access. The alternative
# -- strict separation of duties -- would force a one-person editorial team to
# keep two accounts and sign in twice to do a day's work. This mapping is the
# single place that trade-off is expressed; narrowing it is a one-line change.
_ROLE_GRANTS: dict[str, frozenset[str]] = {
    ROLE_ADMIN: frozenset({ROLE_ADMIN, ROLE_MODERATOR}),
    ROLE_MODERATOR: frozenset({ROLE_MODERATOR}),
    # Пустой набор — не упущение. Зарегистрированный пользователь без выданных
    # прав должен вести себя ровно как гость, и единственный способ это
    # гарантировать — не давать ему ни одного разрешения.
    ROLE_GUEST: frozenset(),
}

LOGIN_PATTERN = re.compile(r"^[a-z0-9._-]{3,64}$")
# Deliberately permissive: this rejects obvious typos without pretending to
# decide which addresses a mail server will accept. The address is proven by
# delivering a code to it, not by matching a pattern.
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$")

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 256


class AccountError(ValueError):
    """A rejected account operation, surfaced to the caller as a 4xx."""


@dataclass(slots=True)
class BootstrapResult:
    created: bool
    account_id: str | None
    login: str | None
    reason: str


@dataclass(slots=True)
class AdminEmailReconciliation:
    """Итог сверки адреса администратора с конфигурацией при старте."""

    changed: bool
    account_id: str | None
    previous_email: str | None
    email: str | None
    revoked_sessions: int
    reason: str


def has_permission(role: str, required_role: str) -> bool:
    return required_role in _ROLE_GRANTS.get(role, frozenset())


def is_admin_email(email: str | None, settings: Settings) -> bool:
    """Совпадает ли адрес с единственным, которому разрешена роль администратора.

    Сравнение регистронезависимое и с обрезкой пробелов, потому что адрес
    приходит и из `.env`, и из формы, и из профиля Yandex ID.
    """

    configured = (settings.admin_email or "").strip().lower()
    if not configured:
        return False
    return (email or "").strip().lower() == configured


def assert_email_not_reserved(email: str, settings: Settings, account_role: str) -> None:
    """Чужая учётная запись не может занять адрес администратора.

    Иначе появился бы второй владелец адреса, и любое правило, опирающееся на
    «этот адрес = администратор», перестало бы что-либо значить.
    """

    if account_role != ROLE_ADMIN and is_admin_email(email, settings):
        raise AccountError("this address is reserved")


def normalize_login(login: str) -> str:
    """Fold a login to its stored form, or reject it.

    Logins are lower-cased ASCII so that "Editor" and "editor" cannot become two
    accounts. The column is `COLLATE NOCASE` as a second line of defence, but
    that collation only folds ASCII -- which is exactly what the pattern allows.
    """

    candidate = (login or "").strip().lower()
    if not LOGIN_PATTERN.match(candidate):
        raise AccountError(
            "login must be 3-64 characters using latin letters, digits, dot, underscore or hyphen"
        )
    return candidate


def normalize_email(email: str) -> str:
    candidate = (email or "").strip()
    if not EMAIL_PATTERN.match(candidate):
        raise AccountError("email address is not valid")
    return candidate


def validate_new_password(password: str, *, identity: Iterable[str | None] = ()) -> str:
    """Policy for a password a human chooses: the console, a reset, the operator CLI.

    Length and edges first, then the list of common passwords and the
    predictable patterns, then the account's own login and mailbox name
    (`identity`) -- the order a caller that knows the account only after a
    secret is proven relies on (`openspec/changes/moderator-password-policy-v1`).
    No composition rules ("an upper-case letter, a digit, a symbol"): NIST SP
    800-63B finds they add nothing and push people to `Password1!`.

    It does not apply to stored passwords or to the bootstrap seed: that value
    arrives already hashed from `.env`, and rejecting it at startup would strand
    an existing installation rather than protect it. The texts are the keys of
    `app/api/errors.py`, which turns each into a stable code for the console.
    """

    # `len` counts code points, as the console does with `[...value].length`.
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise AccountError(f"password must contain at least {MIN_PASSWORD_LENGTH} characters")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise AccountError(f"password must not exceed {MAX_PASSWORD_LENGTH} characters")
    if password.strip() != password:
        raise AccountError("password must not start or end with whitespace")
    folded = password.casefold()
    if folded in _common_passwords() or _is_predictable(folded):
        raise AccountError("password is too common or predictable")
    if _contains_identity(folded, _identity_tokens(identity)):
        raise AccountError("password must not contain the login or the email address")
    return password


@lru_cache(maxsize=1)
def _common_passwords() -> frozenset[str]:
    """The bundled list, read once: `app/password_blocklist.txt`, package data.

    Hand-curated, entries of 12 characters or more only -- anything shorter is
    already refused by length. Loading a public breach list instead is a
    download the owner has to agree to; until then the predictable-pattern
    rules below carry what a short list cannot.
    """

    text = resources.files("app").joinpath("password_blocklist.txt").read_text(encoding="utf-8")
    return frozenset(
        line.strip().casefold()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )


# Sequences a person types without thinking. The keyboard rows are written one
# after another, so `qwertyuiopas` -- running off the end of the top row onto
# the next -- is one run too. Each is checked doubled (a run may wrap past the
# end) and in both directions.
_RUN_SOURCES: tuple[str, ...] = (
    "abcdefghijklmnopqrstuvwxyz",
    "0123456789",
    "1234567890",
    "qwertyuiopasdfghjklzxcvbnm",
    "йцукенгшщзхъфывапролджэячсмитьбю",
    "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
    "абвгдежзийклмнопрстуфхцчшщъыьэюя",
)
_RUNS: tuple[str, ...] = tuple(
    run for source in _RUN_SOURCES for run in (source * 2, source[::-1] * 2)
)
_MIN_RUN_SEGMENT = 3
# A password that is one short unit said again (`abc123abc123`) holds no more
# secret than the unit, and six characters is half the minimum.
_MAX_REPEATED_UNIT = 6
_MIN_DISTINCT_CHARACTERS = 4


def _is_run(segment: str) -> bool:
    return len(set(segment)) == 1 or any(segment in run for run in _RUNS)


def _is_predictable(folded: str) -> bool:
    if len(set(folded)) < _MIN_DISTINCT_CHARACTERS:
        return True
    for size in range(1, _MAX_REPEATED_UNIT + 1):
        if len(folded) % size == 0 and folded == folded[:size] * (len(folded) // size):
            return True
    # Covered end to end by runs of at least three characters (`qwerty123456`).
    # Greedy, longest segment first: it can miss an unusual cover, which only
    # means accepting a password, never refusing one it should not.
    position = 0
    while position < len(folded):
        end = position + _MIN_RUN_SEGMENT
        if end > len(folded) or not _is_run(folded[position:end]):
            return False
        while end < len(folded) and _is_run(folded[position : end + 1]):
            end += 1
        position = end
    return True


_IDENTITY_SEPARATORS = re.compile(r"[._+\-]+")
# Parts shorter than this are ignored; parts up to `_SHORT_IDENTITY_TOKEN`
# refuse a password only when little else is left of it, so a login such as
# `news` does not forbid "the good news of today".
_MIN_IDENTITY_TOKEN = 3
_SHORT_IDENTITY_TOKEN = 4


def _identity_tokens(identity: Iterable[str | None]) -> set[str]:
    """The login and the mailbox name, whole and split at `.`, `_`, `-`, `+`."""

    tokens: set[str] = set()
    for raw in identity:
        value = (raw or "").strip().casefold()
        if "@" in value:
            value = value.partition("@")[0]
        if not value:
            continue
        tokens.add(value)
        tokens.update(part for part in _IDENTITY_SEPARATORS.split(value) if part)
    return {token for token in tokens if len(token) >= _MIN_IDENTITY_TOKEN}


def _contains_identity(folded: str, tokens: set[str]) -> bool:
    for token in tokens:
        if token not in folded:
            continue
        if len(token) > _SHORT_IDENTITY_TOKEN:
            return True
        if len(folded.replace(token, "")) < MIN_PASSWORD_LENGTH:
            return True
    return False


def mask_email(email: str | None) -> str:
    """Render an address as `a***@ya.ru` for display.

    The console has to tell the moderator which mailbox a code went to without
    publishing the address into a page, a toast, or a screenshot.
    """

    if not email or "@" not in email:
        return ""
    local, _, domain = email.partition("@")
    if len(local) <= 1:
        return f"{local}***@{domain}"
    return f"{local[0]}***@{domain}"


# `created_by` of an account the open registration form made (`auth_register`
# in `app/api/accounts.py` writes this value).
SELF_REGISTRATION = "self-registration"


def is_unverified_self_registration(row) -> bool:
    """An account from the open registration whose address nobody confirmed.

    Such a person has proven nothing yet, and the second factor does not apply
    to them either (`_two_factor_applies` needs a confirmed address), so they
    get neither moderator rights nor an enabled status until they enter the
    code (`admin-rights-owner-overview-v1`).

    Keyed on the origin and the confirmation, never on `status`: the status is
    the administrator's to change, and disable -> grant -> enable would
    otherwise turn a `pending` registration into an active moderator. The
    origin is immutable, and only a code sets `email_verified_at`. An invited
    account is not one of these: its invitation code confirms the address.
    """

    return row["created_by"] == SELF_REGISTRATION and row["email_verified_at"] is None


def serialize_account(row, include_admin_fields: bool = False) -> dict[str, object]:  # noqa: C901
    """Public shape of an account. Never carries `password_hash`."""

    payload: dict[str, object] = {
        "account_id": row["account_id"],
        "login": row["login"],
        "role": row["role"],
        "status": row["status"],
        "display_name": row["display_name"],
        "email_masked": mask_email(row["email"]),
        "email_verified": row["email_verified_at"] is not None,
        "two_factor_enabled": bool(row["login_2fa_enabled"]),
        "last_login_at": row["last_login_at"],
    }
    # Заявка на права — часть карточки: её видит и сам человек (чтобы понимать,
    # что запрос отправлен), и администратор в списке пользователей.
    try:
        payload["access_requested_at"] = row["access_requested_at"]
        payload["access_request_note"] = row["access_request_note"]
    except (IndexError, KeyError):
        payload["access_requested_at"] = None
        payload["access_request_note"] = None
    if include_admin_fields:
        payload["created_at"] = row["created_at"]
        payload["updated_at"] = row["updated_at"]
        payload["has_password"] = bool(row["password_hash"])
        # Месячный лимит расходов в рублях, строкой с фиксированной точкой:
        # деньгами распоряжается администратор, и он же видит их в списке. `None`
        # — предела нет (`app/budget.py`).
        try:
            payload["monthly_budget_rub"] = format_micros(row["monthly_budget_rub_micros"])
        except (IndexError, KeyError):
            payload["monthly_budget_rub"] = None
        # The console offers such a row neither the grant nor «Включить».
        # `email_verified` alone would also hide an invitee who has not
        # accepted yet, whose rights may be granted in advance.
        try:
            payload["self_registered_unverified"] = is_unverified_self_registration(row)
        except (IndexError, KeyError):
            payload["self_registered_unverified"] = False
    return payload


def new_account_id() -> str:
    return uuid.uuid4().hex


def bootstrap_account(db: Database, settings: Settings) -> BootstrapResult:
    """Create the first account from `.env` when there is none.

    Runs on every startup and does nothing once a row exists, so a restart cannot
    resurrect a password the moderator has since changed. `MODERATOR_PASSWORD` is
    hashed here only when no `MODERATOR_PASSWORD_HASH` was supplied, which is the
    development path; production refuses to start without the hash.

    The first account is an admin: somebody has to be able to grant access to the
    second one.
    """

    if db.count_accounts() > 0:
        return BootstrapResult(False, None, None, "accounts already exist")

    try:
        login = normalize_login(settings.moderator_login)
    except AccountError:
        # A malformed MODERATOR_LOGIN must not stop the service: the scheduler and
        # the public feed do not depend on anyone being able to sign in, and the
        # operator can repair the value or use the CLI.
        return BootstrapResult(False, None, None, "MODERATOR_LOGIN is not a valid login")

    password_hash = settings.moderator_password_hash or hash_password(settings.moderator_password)

    # Адрес администратора берётся не из `MODERATOR_EMAIL`, а из `ADMIN_EMAIL`:
    # роль закреплена именно за ним. Он сразу считается подтверждённым, иначе
    # обязательный код при входе не смог бы сработать — и администратор входил
    # бы по одному паролю, чего требование как раз не допускает.
    try:
        email = normalize_email(settings.admin_email)
    except AccountError:
        return BootstrapResult(False, None, None, "ADMIN_EMAIL is not a valid address")

    now = utc_now_naive().isoformat()
    account_id = new_account_id()
    db.insert_account(
        account_id=account_id,
        login=login,
        role=ROLE_ADMIN,
        password_hash=password_hash,
        email=email,
        email_verified_at=now,
        display_name=None,
        status=STATUS_ACTIVE,
        created_by="bootstrap",
    )
    db.update_account(account_id, password_changed_at=now)
    return BootstrapResult(True, account_id, login, "created from environment")


def find_admin_account(db: Database):
    """Учётная запись с ролью администратора, если она есть."""

    for row in db.list_accounts():
        if row["role"] == ROLE_ADMIN:
            return row
    return None


def reconcile_admin_email(db: Database, settings: Settings) -> AdminEmailReconciliation:
    """Привести адрес администратора в соответствие с `ADMIN_EMAIL`.

    Правка `.env` на сервере — единственный способ сменить этот адрес: в кабинете
    он закрыт, потому что за ним закреплена роль. Но одного посева было мало:
    посев срабатывает лишь на пустой таблице, поэтому изменение `ADMIN_EMAIL`
    после первого запуска не доходило до базы, и код при входе продолжал уходить
    на прежний ящик — то есть смена адреса ничего не меняла.

    Сверка выполняется на каждом старте. Когда адрес действительно изменился,
    все сессии администратора отзываются: он обязан войти заново и получить код
    уже на новый ящик. Иначе открытая сессия пережила бы смену, и подтверждение
    владения новым адресом можно было бы отложить бесконечно.

    Вместе с сессиями гасятся невостребованные коды: письмо, ушедшее на прежний
    ящик за минуту до правки, иначе осталось бы рабочим до конца своего срока.
    """

    account = find_admin_account(db)
    if account is None:
        return AdminEmailReconciliation(False, None, None, None, 0, "no administrator account")

    account_id = str(account["account_id"])
    previous = str(account["email"] or "")

    try:
        configured = normalize_email(settings.admin_email)
    except AccountError:
        # Испорченный адрес не должен останавливать сервис и не должен молча
        # обнулять рабочий: оставляем как есть и сообщаем причину.
        return AdminEmailReconciliation(
            False, account_id, previous, previous, 0, "ADMIN_EMAIL is not a valid address"
        )

    if previous.strip().lower() == configured.strip().lower():
        # Адрес совпадает, но подтверждение могло быть снято правкой базы;
        # без него обязательный код отправлять было бы некуда.
        if account["email_verified_at"] is None:
            db.update_account(account_id, email_verified_at=utc_now_naive().isoformat())
        return AdminEmailReconciliation(
            False, account_id, previous, configured, 0, "already in sync"
        )

    clash = db.find_account_by_email(configured)
    if clash is not None and str(clash["account_id"]) != account_id:
        # В норме недостижимо: адрес зарезервирован. Но перенести его силой
        # значило бы отобрать подтверждённый ящик у другой учётной записи.
        return AdminEmailReconciliation(
            False, account_id, previous, previous, 0, "the configured address belongs to another account"
        )

    now = utc_now_naive().isoformat()
    db.update_account(account_id, email=configured, email_verified_at=now)
    revoked = db.revoke_account_sessions(account_id, "bootstrap", "admin_email_changed")
    # Код, уже отправленный на прежний ящик, иначе остался бы действительным до
    # конца своего срока: владелец старого адреса завершил бы им вход, и смена
    # адреса не потребовала бы подтверждения нового.
    db.supersede_account_challenges(account_id, "admin_email_changed")
    return AdminEmailReconciliation(
        True, account_id, previous or None, configured, revoked, "updated from environment"
    )


def reset_account_from_env(db: Database, settings: Settings) -> BootstrapResult:
    """Re-seed the bootstrap account's credentials from `.env`.

    The escape hatch for an operator who can restart the container but cannot run
    a shell inside it. Production configuration rejects the flag that reaches
    this, so using it is a deliberate two-step.
    """

    try:
        login = normalize_login(settings.moderator_login)
    except AccountError as exc:
        return BootstrapResult(False, None, None, str(exc))

    existing = db.find_account_by_login(login)
    if existing is None:
        return bootstrap_account(db, settings)

    password_hash = settings.moderator_password_hash or hash_password(settings.moderator_password)
    account_id = str(existing["account_id"])
    now = utc_now_naive().isoformat()
    updates: dict[str, object] = {
        "password_hash": password_hash,
        "role": ROLE_ADMIN,
        "status": STATUS_ACTIVE,
        "password_changed_at": now,
    }
    # Аварийное восстановление возвращает и закреплённый адрес: без него
    # обязательный код при входе администратора отправлять было бы некуда.
    try:
        updates["email"] = normalize_email(settings.admin_email)
        updates["email_verified_at"] = now
    except AccountError:
        pass
    db.update_account(account_id, **updates)
    db.revoke_account_sessions(account_id, "bootstrap", "credentials_reset")
    return BootstrapResult(False, account_id, login, "credentials reset from environment")
