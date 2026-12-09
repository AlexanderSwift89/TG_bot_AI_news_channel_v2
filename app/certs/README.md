# Дополнительные корневые сертификаты образа

Сюда кладутся PEM-файлы `*.crt`, которых нет в системном хранилище `python:3.11-slim`.
`Dockerfile` копирует их в `/usr/local/share/ca-certificates/` и запускает
`update-ca-certificates`, после чего стандартный SSL-контекст Python им доверяет.

Нужен один файл — корневой сертификат **«Russian Trusted Root CA»** (НУЦ Минцифры):
им подписаны цепочки `platform-api2.max.ru` (MAX), `api.giga.chat` и прежнего
`gigachat.devices.sberbank.ru` (Сбер).
Скачайте его с портала Госуслуг (раздел «Сертификаты Минцифры», формат PEM/CRT) и положите
сюда как `russian_trusted_root_ca.crt`. Тест `tests/test_tls_policy.py` проверяет, что каждый
`*.crt` здесь парсится как сертификат, самоподписан и является CA.

Пока файла нет, MAX и GigaChat повторяют запрос без проверки сертификата
(`TLS_INSECURE_RETRY=true`, в production об этом предупреждает preflight). Когда файл
появился и образ пересобран — `TLS_INSECURE_RETRY=false`.

Для локального venv тот же PEM указывается через `TLS_CA_BUNDLE=app/certs/russian_trusted_root_ca.crt`.
