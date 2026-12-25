# SLON для Linux

Flutter SDK с поддержкой Linux, компилятор C++, CMake, Ninja, GTK 3, VTE для GTK 3 (pkg-config `vte-2.91 >= 0.76`), заголовки PCRE2 и libsecret нужны для сборки. Скрипт `tool/flutter` использует SDK в `~/.cache/slon/flutter`; путь можно изменить переменной `SLON_FLUTTER_SDK`.

Терминал VTE встроен в то же окно, что и Flutter. Локальный адаптер PTY передаёт поток байтов между VTE и tmux. Обычный клик передаётся терминалу. Для открытия ссылки или локального файла удерживайте Ctrl при клике. Выделение с Shift выполняет VTE, Ctrl+Shift+C копирует выделенный текст. Для вставки используйте Ctrl+Shift+V. При перетаскивании файла его путь вставляется в кавычках без автоматического выполнения команды.

Для подготовки iOS на этом Linux-ноутбуке `app/tool/xcross flutter doctor` запускает диагностику с установленными в `~/.cache/slon` Flutter, Swift и инструментами устройства, не меняя глобальный PATH. `app/tool/xcross flutter precache --mode all` заранее загружает доступные Flutter-артефакты. Сборка и подпись дополнительно требуют официальный Darwin SDK из Xcode и проверенный доступ Apple Developer; сама загрузка Flutter-артефактов не создаёт подписанное приложение. Общая инструкция настройки аккаунта находится в `~/.codex/apple-developer.md`. Подключённый iPhone также потребуется для проверки на устройстве.

Android release требует `~/keys/slon-signing.properties` с параметрами существующего ключа подписи. Без этого файла сборка release APK или AAB завершится с ошибкой; debug-сборка доступна с отладочной подписью. Не помещайте файл настроек и ключ в репозиторий. Проверить поведение без настоящего ключа можно командой `python3 app/tool/test-android-signing.py` из корня проекта.

Из корня репозитория запустите `app/tool/install-linux`. Установщик собирает release, копирует приложение, Python backend и конфигурацию tmux в `~/.local/opt/slon-flutter` и создаёт ярлык **SLON**. Для работы должны быть установлены Python 3, tmux и Tabby в `~/.local/share/agent-terminal/tabby`. Настройки Tabby копируются при первой установке; при обновлении установленный конфиг сохраняется. Данные Tabby остаются в `~/.local/state/agent-terminal`.

При запуске приложение использует уже работающую сессию `agent-terminal/projects`; если её нет, создаёт её с установленной конфигурацией tmux и Tabby. Установка не завершает работающие процессы. Подключение телефона использует SSH: см. [server/HOST.md](../server/HOST.md).

Проверки: `./tool/flutter analyze` и `./tool/flutter test` из каталога `app`; серверные тесты запускаются из корня командой `python3 -m unittest discover -s tests`. Внесённые в xterm исправления находятся в `third_party/xterm` и описаны в `SLON_PATCHES.md` внутри этого каталога.

На GNOME Wayland установщик включает расширение сохранения положения окна. Если GNOME ещё не обнаружил новое расширение, оно начнёт работать после следующего входа в сеанс. Изолированная проверка установленного приложения на виртуальном дисплее: `python3 app/tool/test-gnome-window-state.py --mode snap-right`; также доступны режимы `snap-left`, `drag`, `drag-sidebar`, `right`, `left`, `max`, `full`, `fast` и `offscreen` (восстановление после пропажи монитора). Проверка создаёт отдельную сессию GNOME и отдельный сокет tmux.

Проверка горячих клавиш в таком же изолированном GNOME: `python3 app/tool/test-gnome-shortcuts.py --mode picker`. Режимы `picker-terminal`, `picker-ru`, `close`, `order` и `preview` проверяют фокус терминала, русскую раскладку, подтверждение закрытия, порядок вкладок и отмену предварительного просмотра.

Открытие файлов можно проверить в изолированном GNOME: `--mode open-real-file` и `--mode open-real-command` запускают системный просмотрщик PNG командами `xdg-open` и `open`, а `--mode open-file-link` и `--mode open-file-osc` проверяют нажатие на путь и ссылку на файл с пробелами через тестовый обработчик. Режим `--mode open-file-html` проверяет Ctrl+клик по ссылке Codex вида `file://имя-компьютера/путь` и передачу локального пути тестовому браузеру. Для проверки настоящего просмотрщика нужен GNOME Loupe.

Режимы `interrupt` и `terminal-controls` проверяют, что Ctrl+C прерывает терминальную команду, а Ctrl+C и Ctrl+D передаются работающей в сыром режиме терминала программе.

Режимы `context` и `context-inactive` проверяют правый клик по активной и фоновой вкладке, закрытие меню клавишей Escape и сохранение активной вкладки.

Режимы `paste`, `paste-image`, `copy`, `copy-multiline`, `open-program`, `open-link` и `open-link-long` проверяют системный буфер обмена, выделение и открытие ссылок. Для проверки первой строки перенесённой ссылки добавьте `SLON_TEST_FIRST_LINE=1`.

Android можно проверить без телефона: `python3 app/tool/test-android-emulator.py` проверяет установку и обновление с подключением к временному SSH-серверу, `SLON_ANDROID_STRESS_FAST=1` добавляет быстрые перезапуски. `python3 app/tool/test-android-qr.py` проверяет сканирование QR камерой эмулятора и подключение; `SLON_ANDROID_DENY_CAMERA=1` дополнительно проверяет отказ и повторный запрос разрешения. Нужны Android Emulator, образ `system-images;android-35;google_apis;x86_64`, KVM, `qrencode`, `ffmpeg` и собранные APK. Оба инструмента используют временные AVD и tmux-сокеты, не затрагивая рабочую сессию.

`SLON_ANDROID_RELAY_FALLBACK=1 python3 app/tool/test-android-emulator.py` проверяет подключение через предыдущий relay при недоступности текущего на временных SSH-серверах.

`SLON_ANDROID_TAKEOVER=1 python3 app/tool/test-android-emulator.py` проверяет передачу управления между локальным PTY-адаптером и Android, закрытие открытого сайдбара, возврат управления и сохранность содержимого терминала.

`SLON_ANDROID_FULL_DESKTOP=1 python3 app/tool/test-android-emulator.py` дополнительно запускает установленный Linux Flutter в отдельной сессии GNOME и проверяет передачу управления между его окном и Android-эмулятором в обе стороны, включая плашку и кнопку возврата.

`SLON_ANDROID_ADDRESS_RECOVERY=1 python3 app/tool/test-android-emulator.py` проверяет подтверждение ключа телефона и восстановление SSH на временном сервере. Из-за NAT эмулятора тест моделирует соответствие адресов и не проверяет реальный сетевой экран или смену адреса физического телефона.

`SLON_ANDROID_HOST_IDENTITY=1 python3 app/tool/test-android-emulator.py` дополнительно проверяет обнаружение нового адреса и подпись компьютера, когда его SSH недоступен до восстановления телефона. `SLON_ANDROID_HOST_IDENTITY_REJECT=1` проверяет отказ при чужом ключе. Имена в этих сценариях задаются во временном эмуляторе через hosts, поэтому реальное mDNS они не проверяют.

`python3 app/tool/check-host-mdns.py ИНТЕРФЕЙС` отправляет один mDNS-запрос с указанного интерфейса и проверяет, отвечает ли компьютер своим IPv4-адресом. Проверка не меняет сетевые настройки; для неё на интерфейсе должен быть один глобальный IPv4-адрес. Она не заменяет проверку обнаружения с телефона.

`python3 app/tool/test-gnome-shortcuts.py --mode open-codex-real-file` проверяет одиночный клик по подписи ссылки Codex и открытие тестового PDF в GNOME Papers. Нужны GNOME, Papers и `ps2pdf`. Тест использует отдельные сеанс, tmux и синтетические базы Codex; пользовательские чаты не читает.

`SLON_ANDROID_RECOVERY_UPGRADE=1 python3 app/tool/test-android-emulator.py` сначала подключает предыдущий APK, затем обновляет его и проверяет восстановление SSH с сохранённым ключом, когда прямое подключение недоступно.

`SLON_ANDROID_RECOVERY_RELAY_FALLBACK=1 python3 app/tool/test-android-emulator.py` проверяет, что после отказа локального восстановления телефон использует сохранённый резервный relay. Оба SSH-сервера и проверка отказа временные, реальная сеть при этом не меняется.

`SLON_ANDROID_COLD_START=1 python3 app/tool/test-android-emulator.py` подключает Android к пустой тестовой среде с копией установленного runtime. Он проверяет создание tmux без рабочего окна, запуск Tabby, отсутствие старой терминальной панели, создание вкладки, ввод без повторного нажатия на терминал и переподключение. Это не проверка фактической перезагрузки компьютера.

`SLON_ANDROID_REVOKE_FIXTURE=1 python3 app/tool/test-android-qr.py` проверяет QR-привязку и отзыв работающего Android-клиента на отдельном SSH-сервере: после удаления его тестового ключа он теряет управление и не подключается после перезапуска, а второй тестовый SSH-клиент и сессия tmux продолжают работать. Системные SSH-ключи и реальные устройства не изменяются.

Для управляемой регистрации используйте `SLON_ANDROID_MANAGED_FIXTURE=1 python3 app/tool/test-android-qr.py`. Временный стенд запускает код менеджера и helper с отдельными файлами, заменяя системный polkit, firewall и reload SSH. Вместе с ним можно включить `SLON_ANDROID_CANCEL_FIXTURE=1` для проверки отмены или `SLON_ANDROID_LOST_ACK_FIXTURE=1` для проверки повторного подтверждения.

`SLON_ANDROID_MANAGED_FIXTURE=1 SLON_ANDROID_FORGET_FIXTURE=1 python3 app/tool/test-android-qr.py` проверяет возврат к сканированию после потерянного подтверждения и явного удаления ожидающего ключа с телефона.

`SLON_ANDROID_MANAGED_FIXTURE=1 SLON_ANDROID_CANCEL_FAIL_FIXTURE=1 python3 app/tool/test-android-qr.py` проверяет, что ошибка системного отката не подтверждается телефону как успешная отмена.
