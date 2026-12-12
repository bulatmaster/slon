# Окружение Linux-сборки

Цель: сборка существующего Flutter-приложения SLON под Linux x86_64.
Адаптация интерфейса и локального подключения описана в
[плане](../docs/flutter-desktop-plan.md).

## SDK

Используем Flutter **3.50.0 stable**, Dart **3.14.0**. Это версия,
которой создан текущий проект (`app/.metadata`), совместимая с `pubspec.lock`.
SDK находится вне репозитория: `~/.cache/slon/flutter`.
`app/tool/flutter` вызывает этот SDK; другой путь задаётся через
`SLON_FLUTTER_SDK`. Глобальный PATH менять не нужно.

Для установки SDK на новой машине:

```bash
mkdir -p "$HOME/.cache/slon/downloads"
curl -fL --retry 3 \
  https://storage.googleapis.com/flutter_infra_release/releases/stable/linux/flutter_linux_3.50.0-stable.tar.xz \
  -o "$HOME/.cache/slon/downloads/flutter_linux_3.50.0-stable.tar.xz"
cd "$HOME/.cache/slon/downloads"
echo '6ea2d806fd57269ae783e6788e2a81fc26eaad782f1e0d0ff38623bb765ff9f5  flutter_linux_3.50.0-stable.tar.xz' | sha256sum -c -
# Продолжить только после успешной проверки; каталог flutter должен отсутствовать.
tar -xf flutter_linux_3.50.0-stable.tar.xz -C "$HOME/.cache/slon"
```

Версия и SHA256 взяты из [официального каталога релизов](https://storage.googleapis.com/flutter_infra_release/releases/releases_linux.json).

## Системные зависимости

Arch Linux:

```bash
sudo pacman -S --needed clang cmake ninja pkgconf gtk3 gcc libsecret
```

`libsecret` нужен Linux-реализации защищённого хранилища. Во время запуска
также нужен доступный Secret Service, например GNOME Keyring.
Для локального терминала в следующих этапах нужны Python 3 и tmux.
Android SDK и Xcode для Linux-сборки не требуются.

Официальные инструкции:
[окружение Linux](https://docs.flutter.dev/platform-integration/linux/setup),
[состав Linux bundle](https://docs.flutter.dev/platform-integration/linux/building).

## Команды из корня репозитория

```bash
cd app
./tool/flutter config --enable-linux-desktop
./tool/flutter precache --linux
./tool/flutter doctor -v
./tool/flutter devices
./tool/flutter pub get --enforce-lockfile
./tool/flutter analyze --no-pub
./tool/flutter test --no-pub
./tool/flutter build linux --release --no-pub
```

Результат: `app/build/linux/x64/release/bundle/`. Для переноса нужен весь
каталог bundle, а не только исполняемый файл. Сборки и кэш не коммитятся.

Успешная компиляция не означает готовность компьютерного клиента:
текущий код требует адаптации подключения, диктовки и платформенных каналов.
До реализации изолированного режима проверки не подключать экспериментальное
приложение к рабочей tmux-сессии: мобильный протокол умеет перехватывать управление.

## Проверка на этой машине

Проверено 11.12.2026:

- Установлен Flutter 3.50.0 / Dart 3.14.0, SHA256 архива проверен.
- Включена Linux-платформа, загружены её артефакты, создан `app/linux/`.
  Application ID: `ru.bulat.slon`, исполняемый файл: `slon`.
- `pub get --enforce-lockfile` выполнен; `pubspec.lock` сохранён без изменений.
- `flutter analyze --no-pub`: замечаний нет.
- `flutter test --no-pub`: 41 тест прошёл.
- `flutter devices`: обнаружен Linux desktop x64.
- Установлены clang 23.1.5, CMake 4.5.1 и ninja 1.13.2.
  GTK, gcc, pkgconf и libsecret также доступны.
- `flutter doctor -v`: Flutter и Linux toolchain проходят проверку.
- `flutter build linux --release --no-pub`: успешно создан
  `app/build/linux/x64/release/bundle/slon`.
- `ldd` для исполняемого файла и библиотек bundle: все зависимости найдены.

Окружение Linux-сборки подготовлено и проверено реальной release-сборкой.
Функциональная адаптация компьютерного клиента выполняется по плану отдельно.

Отдельные замечания doctor: на этой машине не установлен Android SDK,
не обнаружен Chrome по ожидаемому имени и отсутствует `eglinfo`.
Android и web не входят в эту проверку. `eglinfo` нужен для диагностики
графического драйвера; графический запуск приложения ещё не проверялся.

## Отдельная установка

Из корня репозитория: `app/tool/install-linux`.
Приложение устанавливается в `~/.local/opt/slon-flutter`, ярлык называется
`SLON Flutter`, application ID: `ru.bulat.slon.flutter`.
Основной ярлык SLON не заменяется.

Добавлена передача сочетаний Ctrl+Tab, Ctrl+Shift+Tab, Ctrl+Alt+Tab,
Ctrl+Shift+T/W/P/B, F2, Alt+цифра и Ctrl+Alt+цифра через терминал.
Полная функциональная проверка этих сочетаний в подключённом Linux-клиенте
ещё не выполнена. Компьютерный клиент теперь использует локальный PTY без SSH-профиля.

## Проверка взаимодействия с Linux

Исправлены обработчик HTTP/HTTPS-ссылок (GTK открывает системный браузер),
выделение без передачи кликов консольной программе, копирование
Ctrl+Shift+C / Ctrl+Insert и контекстное меню. Ctrl+C остаётся терминальным.
Добавлен тест вставки текста, изображения и копирования выделения.
Все 43 Flutter-теста прошли.

В сервере восстановлена передача DBUS_SESSION_BUS_ADDRESS вместе с DISPLAY,
WAYLAND_DISPLAY и XDG_RUNTIME_DIR новым процессам. Уже запущенные shell/Codex
сохраняют старое окружение: автоматический запуск браузера проверять в новом
процессе. Открытие ссылок кликом выполняется самим приложением.
Полная ручная проверка взаимодействий с приложениями ОС остаётся отдельной проверкой.


## Локальный компьютерный режим

Linux использует `LocalConnection`: API вызывается локальным Python-процессом,
терминал подключается через `server/local_pty.py`. SSH на компьютере больше
не требуется. Режим выбирается автоматически; существующие сессии сохраняются.
При отсутствии сессии создаётся локальная сессия. Ярлык вызывает `launch`,
который указывает корень установленного исходного проекта через `SLON_REPO`.
Перемещение исходного проекта требует повторного запуска установщика.

Настройки на компьютере открывают параметры шрифта, боковой панели и справку
по клавишам. Параметры сохраняются в `~/.config/slon/desktop.json`.
Тест `tests/test_local_pty.py` проверяет ввод, resize и сохранение заданий
после выхода клиента на отдельном tmux-сокете.

## Возврат SSH (11.12.2026)

Телефон снова использует `SlonConnection` и существующие SSH-профили.
Компьютер сохраняет локальный PTY без SSH к самому себе.
Экспериментальная HTTPS/WSS-служба и её QR-экраны удалены.
QR поверх SSH остаётся отдельной задачей; подробности: [HOST.md](../server/HOST.md).
Исправления выделения, буфера, оконных кнопок и мобильной прокрутки сохранены.
