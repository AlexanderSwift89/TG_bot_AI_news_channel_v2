"""Три правила доступа, заданные заказчиком.

1. Роль администратора принадлежит одному адресу и никому больше.
2. Администратор входит только предъявив код, пришедший на этот адрес.
3. Зарегистрировавшийся пользователь остаётся функционально гостем, пока
   администратор не выдал ему права по заявке.
"""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_ADMIN, ROLE_GUEST, ROLE_MODERATOR
from app.moderation_api import build_app
from app.security_audit import (
    EVENT_ACCESS_GRANTED,
    EVENT_ACCESS_REQUESTED,
    EVENT_REGISTRATION_CONFIRMED,
)

NEW_USER = {
    "login": "new.person",
    "email": "new.person@example.com",
    "password": "a-password-of-their-own",
}


def _code(outbox) -> str:
    return re.search(r"\b(\d{6})\b", outbox.sent[-1].body).group(1)


@pytest.fixture()
def app(settings, service, email_outbox):
    return build_app(settings=settings, service=service)


@pytest.fixture()
def admin(app, settings, sign_in) -> TestClient:
    client = TestClient(app)
    sign_in(client, settings.moderator_login, settings.moderator_password)
    return client


def _register(app, email_outbox, **overrides) -> TestClient:
    """Пройти регистрацию до конца и вернуть вошедшего пользователя."""

    client = TestClient(app)
    payload = {**NEW_USER, **overrides}
    started = client.post("/api/auth/register", json=payload)
    assert started.status_code == 202, started.text
    confirmed = client.post(
        "/api/auth/register/verify",
        json={"challenge_id": started.json()["challenge_id"], "code": _code(email_outbox)},
    )
    assert confirmed.status_code == 200, confirmed.text
    return client


# --- 1. Роль администратора закреплена за одним адресом ----------------------


def test_the_bootstrap_admin_carries_the_configured_address(settings, service) -> None:
    account = service.db.list_accounts()[0]

    assert account["role"] == ROLE_ADMIN
    assert account["email"] == settings.admin_email
    # Адрес считается подтверждённым сразу, иначе обязательный код при входе
    # отправлять было бы некуда и администратор входил бы по одному паролю.
    assert account["email_verified_at"] is not None


def test_nobody_else_can_be_promoted_to_admin(admin, service) -> None:
    created = admin.post(
        "/api/admin/accounts",
        json={"login": "editor.one", "email": "editor@example.com", "role": ROLE_MODERATOR},
    ).json()
    account_id = created["account"]["account_id"]

    promoted = admin.post(f"/api/admin/accounts/{account_id}/role", json={"role": ROLE_ADMIN})

    assert promoted.status_code == 422
    assert service.db.find_account(account_id)["role"] == ROLE_MODERATOR
    assert [a["login"] for a in service.db.list_accounts() if a["role"] == ROLE_ADMIN] == [
        "moderator"
    ]


def test_the_reserved_address_cannot_be_registered(app, settings) -> None:
    client = TestClient(app)

    response = client.post("/api/auth/register", json={**NEW_USER, "email": settings.admin_email})

    # Занять адрес значило бы получить право на роль, которая за ним закреплена.
    assert response.status_code == 422


def test_the_reserved_address_cannot_be_claimed_after_registration(
    app, settings, email_outbox
) -> None:
    user = _register(app, email_outbox)

    response = user.post("/api/security/email/start", json={"email": settings.admin_email})

    assert response.status_code == 409
    assert response.json()["detail"] == "this address is reserved"


def test_the_admin_cannot_move_their_address(admin, settings) -> None:
    response = admin.post(
        "/api/security/email/start", json={"email": "somewhere.else@example.com"}
    )

    # Роль следует за адресом, поэтому увести её на другой ящик нельзя.
    assert response.status_code == 409


def test_the_admin_cannot_be_demoted_or_disabled(admin, service) -> None:
    admin_id = service.db.list_accounts()[0]["account_id"]

    demoted = admin.post(f"/api/admin/accounts/{admin_id}/role", json={"role": ROLE_MODERATOR})
    disabled = admin.post(f"/api/admin/accounts/{admin_id}/status", json={"active": False})

    assert (demoted.status_code, disabled.status_code) == (409, 409)


# --- 2. Администратор входит только по коду с почты --------------------------


def test_the_admin_password_alone_opens_nothing(app, settings, email_outbox) -> None:
    client = TestClient(app)

    response = client.post(
        "/api/auth/login",
        json={"login": settings.moderator_login, "password": settings.moderator_password},
    )

    assert response.status_code == 202
    assert response.json()["status"] == "2fa_required"
    assert "set-cookie" not in response.headers
    assert client.get("/api/auth/session").json()["authenticated"] is False
    # Код ушёл именно на закреплённый адрес.
    assert email_outbox.sent[-1].to == settings.admin_email


def test_the_admin_signs_in_after_the_emailed_code(app, settings, email_outbox) -> None:
    client = TestClient(app)
    challenge = client.post(
        "/api/auth/login",
        json={"login": settings.moderator_login, "password": settings.moderator_password},
    ).json()

    completed = client.post(
        "/api/auth/login/verify",
        json={"challenge_id": challenge["challenge_id"], "code": _code(email_outbox)},
    )

    assert completed.status_code == 200
    session = client.get("/api/auth/session").json()
    assert session["role"] == ROLE_ADMIN
    assert session["auth_method"] == "password_2fa"


def test_the_admin_cannot_switch_the_code_off(admin) -> None:
    response = admin.post("/api/security/2fa", json={"enabled": False})

    assert response.status_code == 409
    assert admin.get("/api/security/account").json()["two_factor_enabled"] is False
    # Флаг учётной записи не важен: для администратора код обязателен по роли.


def test_a_wrong_code_leaves_the_admin_out(app, settings) -> None:
    client = TestClient(app)
    challenge = client.post(
        "/api/auth/login",
        json={"login": settings.moderator_login, "password": settings.moderator_password},
    ).json()

    refused = client.post(
        "/api/auth/login/verify",
        json={"challenge_id": challenge["challenge_id"], "code": "000000"},
    )

    assert refused.status_code == 401
    assert client.get("/api/auth/session").json()["authenticated"] is False


# --- 3. Регистрация даёт учётную запись, но не права -------------------------


def test_registration_needs_the_emailed_code(app, service, email_outbox) -> None:
    client = TestClient(app)

    started = client.post("/api/auth/register", json=NEW_USER)

    assert started.status_code == 202
    account = service.db.find_account_by_login("new.person")
    assert account["status"] == "pending"
    assert account["role"] == ROLE_GUEST
    # До подтверждения адреса войти нельзя: публичный эндпойнт иначе позволял бы
    # занимать логины и рассылать письма от имени сервиса.
    assert client.post(
        "/api/auth/login", json={"login": "new.person", "password": NEW_USER["password"]}
    ).status_code == 401


def test_a_registered_user_is_functionally_a_guest(app, service, email_outbox) -> None:
    user = _register(app, email_outbox)

    session = user.get("/api/auth/session").json()
    assert session["authenticated"] is True
    assert session["role"] == ROLE_GUEST

    # Ни одна редакционная возможность ему не доступна.
    assert user.get("/api/moderation/pending").status_code == 403
    assert user.get("/api/moderation/dates").status_code == 403
    assert user.get("/api/moderation/digests").status_code == 403
    assert user.get("/api/admin/accounts").status_code == 403
    assert user.post("/ops/ingest").status_code == 403

    # Публичная лента — единственное, что он видит, ровно как незалогиненный.
    assert user.get("/api/public/posts/latest").status_code in (200, 404)

    rows, total = service.db.list_security_events(
        limit=5, event_type=EVENT_REGISTRATION_CONFIRMED
    )
    assert total == 1


def test_a_registered_user_still_owns_their_own_security_page(app, email_outbox) -> None:
    user = _register(app, email_outbox)

    # Свои сессии, свой журнал и свой пароль ему нужны и без выданных прав.
    assert user.get("/api/security/account").status_code == 200
    assert user.get("/api/security/sessions").status_code == 200
    assert user.get("/api/security/events").status_code == 200
    # Но общесервисная область журнала — нет.
    assert user.get("/api/security/events", params={"scope": "all"}).status_code == 403


def test_rights_arrive_only_after_the_administrator_grants_them(
    app, admin, service, email_outbox
) -> None:
    user = _register(app, email_outbox)
    account_id = service.db.find_account_by_login("new.person")["account_id"]

    requested = user.post("/api/security/access-request", json={"note": "веду рубрику"})
    assert requested.status_code == 200
    assert service.db.find_account(account_id)["access_requested_at"] is not None
    # Заявка сама по себе прав не даёт.
    assert user.get("/api/moderation/pending").status_code == 403

    listing = admin.get("/api/admin/accounts").json()["items"]
    pending = next(item for item in listing if item["login"] == "new.person")
    assert pending["access_requested_at"] is not None
    assert pending["access_request_note"] == "веду рубрику"

    granted = admin.post(
        f"/api/admin/accounts/{account_id}/role", json={"role": ROLE_MODERATOR}
    )
    assert granted.status_code == 200

    # Права действуют на уже открытой сессии, без повторного входа.
    assert user.get("/api/moderation/pending").status_code == 200
    assert user.get("/api/auth/session").json()["role"] == ROLE_MODERATOR
    # Заявка закрыта выдачей.
    assert service.db.find_account(account_id)["access_requested_at"] is None

    rows, total = service.db.list_security_events(limit=5, event_type=EVENT_ACCESS_GRANTED)
    assert total == 1
    assert rows[0]["target_account_id"] == account_id


def test_a_request_is_journalled_and_cannot_be_repeated(app, service, email_outbox) -> None:
    user = _register(app, email_outbox)

    first = user.post("/api/security/access-request", json={})
    second = user.post("/api/security/access-request", json={})

    assert first.status_code == 200
    assert second.status_code == 409
    rows, total = service.db.list_security_events(limit=5, event_type=EVENT_ACCESS_REQUESTED)
    assert total == 1


def test_an_administrator_can_decline_a_request(app, admin, service, email_outbox) -> None:
    user = _register(app, email_outbox)
    account_id = service.db.find_account_by_login("new.person")["account_id"]
    user.post("/api/security/access-request", json={})

    declined = admin.post(f"/api/admin/accounts/{account_id}/access-request/decline")

    assert declined.status_code == 200
    assert service.db.find_account(account_id)["access_requested_at"] is None
    assert service.db.find_account(account_id)["role"] == ROLE_GUEST
    assert user.get("/api/moderation/pending").status_code == 403
    # Отклонение не запирает человека: заявку можно подать заново.
    assert user.post("/api/security/access-request", json={}).status_code == 200


def test_a_moderator_has_nothing_to_request(app, admin, service, email_outbox) -> None:
    user = _register(app, email_outbox)
    account_id = service.db.find_account_by_login("new.person")["account_id"]
    admin.post(f"/api/admin/accounts/{account_id}/role", json={"role": ROLE_MODERATOR})

    response = user.post("/api/security/access-request", json={})

    assert response.status_code == 409


def test_a_duplicate_login_is_refused_at_registration(app, email_outbox, settings) -> None:
    client = TestClient(app)

    response = client.post(
        "/api/auth/register", json={**NEW_USER, "login": settings.moderator_login}
    )

    assert response.status_code == 409


def test_registration_is_rate_limited(app, settings) -> None:
    client = TestClient(app, client=("203.0.113.44", 1))

    for index in range(settings.login_attempt_limit):
        response = client.post(
            "/api/auth/register",
            json={**NEW_USER, "login": f"person{index}", "email": f"p{index}@example.com"},
        )
        assert response.status_code == 202

    # Публичный эндпойнт, создающий строки, нуждается в потолке.
    blocked = client.post(
        "/api/auth/register",
        json={**NEW_USER, "login": "person.last", "email": "last@example.com"},
    )
    assert blocked.status_code == 429


def test_a_weak_password_is_refused_at_registration(app) -> None:
    client = TestClient(app)

    response = client.post("/api/auth/register", json={**NEW_USER, "password": "short"})

    assert response.status_code == 422


# --- Смена закреплённого адреса: только через .env на сервере ----------------


def _restart(service, settings) -> None:
    """Перезапуск контейнера — это повторный вызов конструктора над той же базой."""

    from app.content_generation import ContentGenerator
    from app.service import AINewsService

    AINewsService(settings=settings, db=service.db, generator=ContentGenerator(settings=settings))


def test_editing_the_env_moves_the_admin_address(settings, service) -> None:
    """Единственный способ сменить адрес администратора — правка `.env`.

    Одного посева было мало: он срабатывает только на пустой таблице, поэтому
    без сверки при каждом старте изменение `ADMIN_EMAIL` не доходило бы до базы,
    и код при входе продолжал бы уходить на прежний ящик.
    """

    account_id = service.db.list_accounts()[0]["account_id"]
    assert service.db.find_account(account_id)["email"] == settings.admin_email

    settings.admin_email = "new.admin@yandex.ru"
    _restart(service, settings)

    account = service.db.find_account(account_id)
    assert account["email"] == "new.admin@yandex.ru"
    # Подтверждённым сразу: адрес задан конфигурацией, доказывать владение им
    # отдельным письмом не для кого.
    assert account["email_verified_at"] is not None


def test_moving_the_address_forces_a_fresh_sign_in(settings, service, app, sign_in) -> None:
    client = TestClient(app)
    sign_in(client, settings.moderator_login, settings.moderator_password)
    assert client.get("/api/auth/session").json()["authenticated"] is True

    settings.admin_email = "new.admin@yandex.ru"
    _restart(service, settings)

    # Открытая сессия не переживает смену: иначе подтверждение владения новым
    # ящиком можно было бы откладывать бесконечно.
    assert client.get("/api/auth/session").json()["authenticated"] is False


def test_the_fresh_sign_in_sends_its_code_to_the_new_address(
    settings, service, app, email_outbox
) -> None:
    settings.admin_email = "new.admin@yandex.ru"
    _restart(service, settings)
    client = TestClient(app)

    challenge = client.post(
        "/api/auth/login",
        json={"login": settings.moderator_login, "password": settings.moderator_password},
    )

    assert challenge.status_code == 202
    assert challenge.json()["destination_masked"] == "n***@yandex.ru"
    assert email_outbox.sent[-1].to == "new.admin@yandex.ru"
    # И код с нового ящика действительно открывает сессию.
    completed = client.post(
        "/api/auth/login/verify",
        json={"challenge_id": challenge.json()["challenge_id"], "code": _code(email_outbox)},
    )
    assert completed.status_code == 200


def test_the_move_is_journalled_without_the_addresses(settings, service) -> None:
    import json

    from app.security_audit import EVENT_ADMIN_EMAIL_CHANGED

    settings.admin_email = "new.admin@yandex.ru"
    _restart(service, settings)

    rows, total = service.db.list_security_events(limit=5, event_type=EVENT_ADMIN_EMAIL_CHANGED)
    assert total == 1
    assert rows[0]["outcome"] == "success"
    assert json.loads(rows[0]["payload_json"]) == {"revoked_sessions": 0}
    # Ни прежнего, ни нового адреса в журнале нет: полные адреса туда не пишутся.
    assert "yandex.ru" not in json.dumps(dict(rows[0]))


def test_an_unchanged_address_does_nothing(settings, service) -> None:
    from app.security_audit import EVENT_ADMIN_EMAIL_CHANGED

    _restart(service, settings)
    _restart(service, settings)

    _rows, total = service.db.list_security_events(limit=5, event_type=EVENT_ADMIN_EMAIL_CHANGED)
    assert total == 0


def test_a_malformed_address_leaves_the_working_one_alone(settings, service) -> None:
    from app.security_audit import EVENT_ADMIN_EMAIL_CHANGED

    account_id = service.db.list_accounts()[0]["account_id"]
    previous = service.db.find_account(account_id)["email"]

    settings.admin_email = "not-an-address"
    _restart(service, settings)

    # Опечатка в `.env` не должна обнулить рабочий ящик и не должна уронить старт.
    assert service.db.find_account(account_id)["email"] == previous
    rows, total = service.db.list_security_events(limit=5, event_type=EVENT_ADMIN_EMAIL_CHANGED)
    assert total == 1
    assert rows[0]["outcome"] == "failure"


def test_a_clash_with_another_account_is_refused(settings, service, app, email_outbox) -> None:
    from app.security_audit import EVENT_ADMIN_EMAIL_CHANGED

    # Состояние, недостижимое штатно (адрес зарезервирован), но возможное при
    # правке базы руками.
    user = _register(app, email_outbox)
    del user
    account_id = service.db.list_accounts()[0]["account_id"]
    previous = service.db.find_account(account_id)["email"]

    settings.admin_email = NEW_USER["email"]
    _restart(service, settings)

    # Отобрать подтверждённый ящик у другой учётной записи нельзя.
    assert service.db.find_account(account_id)["email"] == previous
    rows, total = service.db.list_security_events(limit=5, event_type=EVENT_ADMIN_EMAIL_CHANGED)
    assert total == 1
    assert rows[0]["outcome"] == "failure"


def test_the_console_is_still_not_a_way_to_change_it(admin, settings) -> None:
    # Правка `.env` — единственный путь; кабинет остаётся закрытым.
    assert admin.post(
        "/api/security/email/start", json={"email": "elsewhere@yandex.ru"}
    ).status_code == 409


def test_a_code_sent_to_the_old_address_dies_with_it(
    settings, service, app, email_outbox
) -> None:
    """Письмо, ушедшее за минуту до правки `.env`, не должно остаться рабочим.

    Иначе владелец прежнего ящика завершил бы им вход уже после смены, и
    подтверждение владения новым адресом можно было бы обойти.
    """

    client = TestClient(app)
    challenge = client.post(
        "/api/auth/login",
        json={"login": settings.moderator_login, "password": settings.moderator_password},
    )
    assert challenge.status_code == 202
    code_to_the_old_address = _code(email_outbox)

    settings.admin_email = "new.admin@yandex.ru"
    _restart(service, settings)

    spent = client.post(
        "/api/auth/login/verify",
        json={"challenge_id": challenge.json()["challenge_id"], "code": code_to_the_old_address},
    )

    assert spent.status_code == 401
    assert client.get("/api/auth/session").json()["authenticated"] is False


def test_the_new_address_can_be_used_immediately(settings, service, app, email_outbox) -> None:
    client = TestClient(app)
    client.post(
        "/api/auth/login",
        json={"login": settings.moderator_login, "password": settings.moderator_password},
    )

    settings.admin_email = "new.admin@yandex.ru"
    _restart(service, settings)

    # Погашенный код снимает и кулдаун повторной отправки: иначе администратор
    # ждал бы минуту, прежде чем получить письмо на новый ящик.
    fresh = client.post(
        "/api/auth/login",
        json={"login": settings.moderator_login, "password": settings.moderator_password},
    )
    assert fresh.status_code == 202
    assert email_outbox.sent[-1].to == "new.admin@yandex.ru"
