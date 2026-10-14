"""Три правила доступа, заданные заказчиком.

1. Роль администратора принадлежит одному адресу и никому больше.
2. Администратор входит только предъявив код, пришедший на этот адрес.
3. Зарегистрировавшийся пользователь остаётся функционально гостем, пока
   администратор не выдал ему права по заявке.
"""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.auth_accounts import ROLE_ADMIN, ROLE_GUEST, ROLE_MODERATOR
from app.moderation_api import build_app
from app.security_audit import (
    EVENT_ACCESS_GRANTED,
    EVENT_ACCESS_REQUESTED,
    EVENT_ACCOUNT_ENABLED,
    EVENT_ACCOUNT_ROLE_CHANGED,
    EVENT_REGISTRATION_CONFIRMED,
)
from app.time_utils import utc_now_naive

NEW_USER = {
    "login": "new.person",
    "email": "new.person@example.com",
    "password": "a-password-of-their-own",
    # The consent of the privacy policy (`registration-consent-v1`).
    "consent": True,
    "consent_version": "2026-10-01",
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


def _start_registration(app) -> tuple[TestClient, str]:
    """Отправить форму регистрации и не вводить код: адрес остаётся неподтверждённым."""

    client = TestClient(app)
    started = client.post("/api/auth/register", json=NEW_USER)
    assert started.status_code == 202, started.text
    return client, started.json()["challenge_id"]


def _role_events(service) -> int:
    _rows, changed = service.db.list_security_events(limit=5, event_type=EVENT_ACCOUNT_ROLE_CHANGED)
    _rows, granted = service.db.list_security_events(limit=5, event_type=EVENT_ACCESS_GRANTED)
    return changed + granted


def test_an_unconfirmed_address_is_not_granted_rights(app, admin, service, email_outbox) -> None:
    """Права модератора ждут подтверждённого адреса.

    Иначе права переживали бы подтверждение: `auth_register_verify` сохраняет
    роль, а до подтверждения человек не доказал, что ящик его, — и второй
    фактор ему не применяется.
    """

    client, challenge_id = _start_registration(app)
    account_id = service.db.find_account_by_login("new.person")["account_id"]

    refused = admin.post(f"/api/admin/accounts/{account_id}/role", json={"role": ROLE_MODERATOR})

    assert refused.status_code == 409
    assert refused.json()["code"] == "email_unverified"
    account = service.db.find_account(account_id)
    assert (account["role"], account["status"]) == (ROLE_GUEST, "pending")
    assert _role_events(service) == 0

    # После ввода кода та же выдача проходит.
    confirmed = client.post(
        "/api/auth/register/verify",
        json={"challenge_id": challenge_id, "code": _code(email_outbox)},
    )
    assert confirmed.status_code == 200
    granted = admin.post(f"/api/admin/accounts/{account_id}/role", json={"role": ROLE_MODERATOR})
    assert granted.status_code == 200
    assert service.db.find_account(account_id)["role"] == ROLE_MODERATOR


def test_disabling_first_does_not_open_a_way_around(app, admin, service, email_outbox) -> None:
    """Отказ держится на происхождении и подтверждении, а не на статусе.

    Статус меняет сам администратор: «отключить → выдать права → включить»
    иначе дало бы активного модератора, чей адрес не подтверждал никто.
    Выдача по-прежнему отказывает, а «Включить» такую запись не делает
    `active`: она возвращается в `pending` и ждёт кода.
    """

    _start_registration(app)
    account_id = service.db.find_account_by_login("new.person")["account_id"]

    # Прямое включение `pending` тоже не подтверждает адрес: запись ждёт кода.
    enabled_directly = admin.post(f"/api/admin/accounts/{account_id}/status", json={"active": True})
    assert enabled_directly.status_code == 200
    assert enabled_directly.json()["account"]["status"] == "pending"
    assert service.db.find_account(account_id)["status"] == "pending"

    disabled = admin.post(f"/api/admin/accounts/{account_id}/status", json={"active": False})
    assert disabled.status_code == 200

    granted = admin.post(f"/api/admin/accounts/{account_id}/role", json={"role": ROLE_MODERATOR})
    enabled = admin.post(f"/api/admin/accounts/{account_id}/status", json={"active": True})

    assert granted.status_code == 409
    assert granted.json()["code"] == "email_unverified"
    assert enabled.status_code == 200
    account = service.db.find_account(account_id)
    assert (account["role"], account["status"]) == (ROLE_GUEST, "pending")
    assert account["email_verified_at"] is None
    assert _role_events(service) == 0
    # `pending` не входит: адрес по-прежнему подтверждает только код.
    assert TestClient(app).post(
        "/api/auth/login", json={"login": NEW_USER["login"], "password": NEW_USER["password"]}
    ).status_code == 401


def test_enabling_a_disabled_unconfirmed_registration_lets_the_person_finish_it(
    app, admin, service, email_outbox
) -> None:
    """Отключённая до подтверждения регистрация застревала навсегда: код,
    повторная регистрация и вход требуют `pending` или `active`, а «Включить»
    отвечало `409`. Теперь «Включить» возвращает её в `pending`, и человек
    подтверждает адрес: регистрируется заново с тем же логином, адресом и
    паролем и вводит новый код."""

    _start_registration(app)
    account_id = service.db.find_account_by_login("new.person")["account_id"]
    assert admin.post(f"/api/admin/accounts/{account_id}/status", json={"active": False}).status_code == 200
    _age_codes(service)
    # Пока запись отключена, регистрацию не продолжить.
    assert TestClient(app).post("/api/auth/register", json=NEW_USER).status_code == 409

    enabled = admin.post(f"/api/admin/accounts/{account_id}/status", json={"active": True})

    assert enabled.status_code == 200
    assert enabled.json()["account"]["status"] == "pending"
    assert enabled.json()["account"]["self_registered_unverified"] is True
    client = TestClient(app)
    again = client.post("/api/auth/register", json=NEW_USER)
    assert again.status_code == 202, again.text
    confirmed = client.post(
        "/api/auth/register/verify",
        json={"challenge_id": again.json()["challenge_id"], "code": _code(email_outbox)},
    )
    assert confirmed.status_code == 200
    account = service.db.find_account(account_id)
    assert account["status"] == "active" and account["email_verified_at"] is not None
    # После подтверждения выдача проходит.
    granted = admin.post(f"/api/admin/accounts/{account_id}/role", json={"role": ROLE_MODERATOR})
    assert granted.status_code == 200


def test_the_code_sent_before_the_disabling_confirms_after_enabling(
    app, admin, service, email_outbox
) -> None:
    client, challenge_id = _start_registration(app)
    code = _code(email_outbox)
    account_id = service.db.find_account_by_login("new.person")["account_id"]
    admin.post(f"/api/admin/accounts/{account_id}/status", json={"active": False})
    admin.post(f"/api/admin/accounts/{account_id}/status", json={"active": True})

    confirmed = client.post("/api/auth/register/verify", json={"challenge_id": challenge_id, "code": code})

    assert confirmed.status_code == 200
    assert service.db.find_account(account_id)["status"] == "active"


def test_enabling_an_unconfirmed_registration_is_journalled_as_a_return_to_pending(
    app, admin, service, email_outbox
) -> None:
    import json

    _start_registration(app)
    account_id = service.db.find_account_by_login("new.person")["account_id"]
    admin.post(f"/api/admin/accounts/{account_id}/status", json={"active": False})

    admin.post(f"/api/admin/accounts/{account_id}/status", json={"active": True})

    rows, total = service.db.list_security_events(limit=5, event_type=EVENT_ACCOUNT_ENABLED)
    assert total == 1
    assert rows[0]["target_account_id"] == account_id
    assert rows[0]["reason"] == "email_unverified"
    assert json.loads(rows[0]["payload_json"]) == {"revoked_sessions": 0, "status": "pending"}


def test_an_active_unconfirmed_registration_goes_back_to_pending_and_its_sessions_end(
    app, admin, service, email_outbox
) -> None:
    """Before R1 «Включить» made a `pending` registration `active` without a
    code, so such rows may exist. «Включить» on one returns it to `pending` as
    well, and its sessions end: left alone, they would come back to life the
    moment the code makes the account `active` again."""

    _start_registration(app)
    account_id = service.db.find_account_by_login("new.person")["account_id"]
    service.db.update_account(account_id, status="active")
    user = TestClient(app)
    signed_in = user.post("/api/auth/login", json={"login": NEW_USER["login"], "password": NEW_USER["password"]})
    assert signed_in.status_code == 200, signed_in.text

    enabled = admin.post(f"/api/admin/accounts/{account_id}/status", json={"active": True})

    assert enabled.status_code == 200
    assert enabled.json()["account"]["status"] == "pending"
    assert enabled.json()["revoked_sessions"] == 1
    assert user.get("/api/auth/session").json()["authenticated"] is False


def test_enabling_a_confirmed_account_still_makes_it_active(app, admin, service, email_outbox) -> None:
    import json

    _register(app, email_outbox)
    account_id = service.db.find_account_by_login("new.person")["account_id"]
    admin.post(f"/api/admin/accounts/{account_id}/status", json={"active": False})

    enabled = admin.post(f"/api/admin/accounts/{account_id}/status", json={"active": True})

    assert enabled.status_code == 200
    assert enabled.json()["account"]["status"] == "active"
    rows, _total = service.db.list_security_events(limit=5, event_type=EVENT_ACCOUNT_ENABLED)
    assert rows[0]["reason"] is None
    assert json.loads(rows[0]["payload_json"]) == {"revoked_sessions": 0}


def test_an_invited_account_is_not_affected(admin, service) -> None:
    """Приглашённого правило не касается: его адрес подтверждает код приглашения,
    поэтому отключённого до принятия приглашения по-прежнему можно повысить."""

    created = admin.post(
        "/api/admin/accounts",
        json={"login": "invited.one", "email": "invited@example.com", "role": ROLE_GUEST},
    )
    assert created.status_code == 201
    account_id = created.json()["account"]["account_id"]
    assert admin.post(f"/api/admin/accounts/{account_id}/status", json={"active": False}).status_code == 200

    granted = admin.post(f"/api/admin/accounts/{account_id}/role", json={"role": ROLE_MODERATOR})

    assert granted.status_code == 200
    assert service.db.find_account(account_id)["role"] == ROLE_MODERATOR


def test_a_grant_without_a_request_is_journalled_as_a_role_change(
    app, admin, service, email_outbox
) -> None:
    import json

    _register(app, email_outbox)
    account_id = service.db.find_account_by_login("new.person")["account_id"]

    granted = admin.post(f"/api/admin/accounts/{account_id}/role", json={"role": ROLE_MODERATOR})

    assert granted.status_code == 200
    rows, changed = service.db.list_security_events(limit=5, event_type=EVENT_ACCOUNT_ROLE_CHANGED)
    assert changed == 1
    assert rows[0]["target_account_id"] == account_id
    assert json.loads(rows[0]["payload_json"]) == {"from": ROLE_GUEST, "to": ROLE_MODERATOR}
    _rows, access_granted = service.db.list_security_events(limit=5, event_type=EVENT_ACCESS_GRANTED)
    assert access_granted == 0


def test_the_admin_list_flags_an_unconfirmed_self_registration(
    app, admin, service, email_outbox
) -> None:
    """Кабинет прячет выдачу прав и «Включить» по этому признаку; `email_verified`
    один не годится — он ложен и у приглашённого, не принявшего приглашение."""

    _start_registration(app)
    _register(app, email_outbox, login="confirmed.person", email="confirmed@example.com")
    admin.post(
        "/api/admin/accounts",
        json={"login": "invited.one", "email": "invited@example.com", "role": ROLE_GUEST},
    )

    items = {item["login"]: item for item in admin.get("/api/admin/accounts").json()["items"]}

    assert items["new.person"]["self_registered_unverified"] is True
    assert items["confirmed.person"]["self_registered_unverified"] is False
    assert items["invited.one"]["self_registered_unverified"] is False
    assert items["invited.one"]["email_verified"] is False
    assert items["moderator"]["self_registered_unverified"] is False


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


# --- An unfinished registration can be started again (`moderator-password-recovery-v1`)
#
# A registration whose code expired used to be stuck for good: the login was
# taken, signing in was refused, and the password reset does not serve pending
# accounts. The same login, the same address and the password it was
# registered with now start it again. Anything less answers like a taken
# login: a restart that took only the login and the address confirmed the
# pair to a stranger, retired the owner's live code and handed the stranger
# fresh six-digit codes to guess.


def _age_codes(service) -> None:
    service.db.conn.execute(
        "UPDATE auth_challenges SET last_sent_at = '2020-01-01T00:00:00', created_at = '2020-01-01T00:00:00'"
    )
    service.db.conn.commit()


def test_an_unfinished_registration_can_be_started_again(app, service, email_outbox) -> None:
    client = TestClient(app)
    first = client.post("/api/auth/register", json=NEW_USER)
    first_code = _code(email_outbox)
    _age_codes(service)

    again = client.post("/api/auth/register", json={**NEW_USER, "email": NEW_USER["email"].upper()})

    assert again.status_code == 202
    assert set(again.json()) == set(first.json()), "the same answer as a first registration"
    assert service.db.find_account_by_login("new.person")["status"] == "pending"
    stale = client.post(
        "/api/auth/register/verify",
        json={"challenge_id": first.json()["challenge_id"], "code": first_code},
    )
    assert stale.status_code == 401, "the first code is retired"

    confirmed = client.post(
        "/api/auth/register/verify",
        json={"challenge_id": again.json()["challenge_id"], "code": _code(email_outbox)},
    )
    assert confirmed.status_code == 200
    assert TestClient(app).post(
        "/api/auth/login", json={"login": "new.person", "password": NEW_USER["password"]}
    ).status_code == 200


def test_a_restart_with_another_password_answers_like_a_taken_login(app, service, email_outbox) -> None:
    from app.auth_passwords import verify_password

    client = TestClient(app)
    first = client.post("/api/auth/register", json=NEW_USER)
    first_code = _code(email_outbox)
    _age_codes(service)
    taken = client.post("/api/auth/register", json={**NEW_USER, "email": "someone.else@example.com"})

    stranger = client.post("/api/auth/register", json={**NEW_USER, "password": "a-stranger-guessing-here"})

    assert stranger.status_code == 409
    assert stranger.content == taken.content, "no answer tells the address of a pending account"
    assert len(email_outbox.sent) == 1, "no code goes out"
    account = service.db.find_account_by_login("new.person")
    assert verify_password(NEW_USER["password"], account["password_hash"])
    confirmed = client.post(
        "/api/auth/register/verify",
        json={"challenge_id": first.json()["challenge_id"], "code": first_code},
    )
    assert confirmed.status_code == 200, "the owner's live code is not retired"


def test_a_restart_past_the_daily_ceiling_is_refused(app, service, email_outbox) -> None:
    from app.auth_challenges import EMAIL_VERIFY_MAX_SENDS_PER_DAY

    client = TestClient(app)
    client.post("/api/auth/register", json=NEW_USER)
    account_id = service.db.find_account_by_login("new.person")["account_id"]
    for index in range(EMAIL_VERIFY_MAX_SENDS_PER_DAY - 1):
        service.db.insert_challenge(
            f"earlier-{index}", "email_verify", account_id, NEW_USER["email"], "code-hash", "2020-01-01T00:00:00", 5
        )
    # Every code of the day was sent more than an hour ago: only the daily
    # ceiling is left to refuse the next one.
    earlier = (utc_now_naive() - timedelta(hours=2)).isoformat()
    service.db.conn.execute("UPDATE auth_challenges SET created_at = ?, last_sent_at = ?", (earlier, earlier))
    service.db.conn.commit()

    again = client.post("/api/auth/register", json=NEW_USER)

    assert again.status_code == 429
    assert len(email_outbox.sent) == 1


def test_a_restart_needs_the_same_address(app, service) -> None:
    client = TestClient(app)
    client.post("/api/auth/register", json=NEW_USER)
    _age_codes(service)

    response = client.post("/api/auth/register", json={**NEW_USER, "email": "someone.else@example.com"})

    assert response.status_code == 409


def test_a_restart_counts_toward_the_registration_ceiling(app, service) -> None:
    from app.security_audit import EVENT_ACCOUNT_REGISTERED

    client = TestClient(app, client=("203.0.113.45", 1))
    client.post("/api/auth/register", json=NEW_USER)
    _age_codes(service)
    client.post("/api/auth/register", json=NEW_USER)

    rows, total = service.db.list_security_events(limit=10, event_type=EVENT_ACCOUNT_REGISTERED)
    assert total == 2
    assert {row["ip"] for row in rows} == {"203.0.113.45"}
    assert sorted(str(row["reason"]) for row in rows) == ["None", "restarted"]


def _count_password_comparisons(monkeypatch) -> list[str]:
    """Record every PBKDF2 the registration spends, real or burned."""

    import app.api.accounts as accounts_module

    calls: list[str] = []
    real_verify = accounts_module.verify_password
    real_burn = accounts_module.burn_password_comparison

    def verify(password, stored):
        calls.append("verify")
        return real_verify(password, stored)

    def burn():
        calls.append("burn")
        real_burn()

    monkeypatch.setattr(accounts_module, "verify_password", verify)
    monkeypatch.setattr(accounts_module, "burn_password_comparison", burn)
    return calls


def test_wrong_password_restarts_run_into_the_registration_ceiling(
    app, service, settings, email_outbox, monkeypatch
) -> None:
    """A refused restart used to write nothing, so the ceiling never saw it.

    Thirty wrong guesses from one address got thirty `409`s and the right
    password then got `202`: a password oracle for anyone who knows a pending
    registration's login and address, at one PBKDF2 per request.
    """

    client = TestClient(app, client=("203.0.113.77", 1))
    assert client.post("/api/auth/register", json=NEW_USER).status_code == 202
    _age_codes(service)
    comparisons = _count_password_comparisons(monkeypatch)

    statuses = [
        client.post(
            "/api/auth/register", json={**NEW_USER, "password": f"wrong-guess-number-{index:04d}"}
        ).status_code
        for index in range(30)
    ]
    right = client.post("/api/auth/register", json=NEW_USER)

    limit = settings.login_attempt_limit
    # The first registration spent one attempt of the window.
    assert statuses[: limit - 1] == [409] * (limit - 1)
    assert set(statuses[limit - 1 :]) == {429}
    assert right.status_code == 429, "the right password is never tried"
    assert len(email_outbox.sent) == 1, "no new code goes out"
    assert len(comparisons) == limit - 1, "a refused request past the ceiling costs no PBKDF2"


def test_restarts_from_many_addresses_run_into_the_per_login_ceiling(
    app, service, settings, email_outbox
) -> None:
    TestClient(app, client=("203.0.113.80", 1)).post("/api/auth/register", json=NEW_USER)
    _age_codes(service)

    statuses = []
    for index in range(settings.login_attempt_limit + 2):
        guesser = TestClient(app, client=(f"198.51.100.{index + 1}", 1))
        statuses.append(
            guesser.post(
                "/api/auth/register", json={**NEW_USER, "password": f"wrong-guess-number-{index:04d}"}
            ).status_code
        )
    right = TestClient(app, client=("192.0.2.200", 1)).post("/api/auth/register", json=NEW_USER)

    limit = settings.login_attempt_limit
    assert statuses[: limit - 1] == [409] * (limit - 1)
    assert set(statuses[limit - 1 :]) == {429}
    assert right.status_code == 429, "a fresh address does not buy fresh guesses at one login"
    other = TestClient(app, client=("198.51.100.1", 1)).post(
        "/api/auth/register",
        json={**NEW_USER, "login": "another.person", "email": "another.person@example.com"},
    )
    assert other.status_code == 202, "the ceiling is per login, not a lock on the address"


def test_a_wrong_password_restart_and_a_taken_login_look_the_same(
    app, service, email_outbox, monkeypatch
) -> None:
    from app.security_audit import EVENT_ACCOUNT_REGISTERED

    _register(app, email_outbox, login="active.person", email="active.person@example.com")
    client = TestClient(app, client=("203.0.113.91", 1))
    client.post("/api/auth/register", json=NEW_USER)
    _age_codes(service)
    comparisons = _count_password_comparisons(monkeypatch)

    wrong = client.post("/api/auth/register", json={**NEW_USER, "password": "a-stranger-guessing-here"})
    wrong_cost = list(comparisons)
    comparisons.clear()
    taken = client.post(
        "/api/auth/register",
        json={**NEW_USER, "login": "active.person", "password": "a-stranger-guessing-here"},
    )

    assert wrong.status_code == taken.status_code == 409
    assert wrong.content == taken.content
    assert len(wrong_cost) == len(comparisons) == 1, "one password comparison either way"
    rows, _ = service.db.list_security_events(limit=20, event_type=EVENT_ACCOUNT_REGISTERED)
    refused = [dict(row) for row in rows if row["outcome"] == "denied"]
    assert sorted(row["login_attempted"] for row in refused) == ["active.person", "new.person"]
    varying = {"id", "event_id", "created_at", "login_attempted"}
    shapes = [{key: value for key, value in row.items() if key not in varying} for row in refused]
    assert shapes[0] == shapes[1], "the journal does not tell a pending pair from a taken login"
    assert shapes[0]["reason"] == "login_taken"
    assert shapes[0]["account_id"] is None


def test_a_restart_within_the_resend_pause_is_refused(app, email_outbox) -> None:
    client = TestClient(app)
    client.post("/api/auth/register", json=NEW_USER)

    again = client.post("/api/auth/register", json=NEW_USER)

    assert again.status_code == 429
    assert len(email_outbox.sent) == 1


def test_a_weak_password_is_refused_at_registration(app) -> None:
    client = TestClient(app)

    response = client.post("/api/auth/register", json={**NEW_USER, "password": "short"})

    assert response.status_code == 422
    assert response.json()["code"] == "password_too_short"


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
