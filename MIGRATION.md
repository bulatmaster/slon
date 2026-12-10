# Объединение SLON, 10.12.2026

`agent-terminal/` перенесён в `slon/desktop/`. Мобильное приложение и сервер
сохранили пути `slon/app/` и `slon/server/`. Все актуальные локальные исходники
включены в новый приватный репозиторий https://github.com/bulatmaster/slon.
История выделена из environment: 64 коммита до объединения, авторы и даты сохранены.
Кэши, сборки, APK и outputs остаются локально и не входят в Git.

В environment SLON подключён как submodule; `agent-terminal -> slon/desktop`
оставлен для существующих ярлыков, служб и открытых терминалов. Рабочие сессии
tmux не перезапускались. Ссылки и импорты внутри исходников переведены на новую структуру.

Проверки:
- Все исходные файлы доступны после переноса.
- 19 проверок desktop: 15 прошли, 4 интеграционные проверки памяти пропущены
  из-за требований к pageout/cgroup тестового окружения.
- 8 проверок native_model, native_daemon, sidebar_mode прошли.
- Сервер: 19 из 21 прошли. Две ошибки воспроизводятся также на исходниках
  с восстановленными путями до переноса: передача управления desktop/mobile
  (`test_persistent_desktop_and_independent_watch_survive_handoffs`) и история
  переходов (`test_visit_history_is_shared_with_desktop_switches`).
  Они не исправлялись в задаче изменения структуры репозитория.
- Мобильные приложения при переносе не пересобирались.

Работа с репозиториями:

```bash
# Получить всё после клонирования environment:
git submodule update --init slon

# Сохранить изменения SLON:
cd slon
git add <изменённые-файлы>
git commit -m "Описание изменения"
git push origin main

# Зафиксировать версию SLON в environment:
cd ..
git add slon
git commit -m "Update SLON"
git push origin main
```
