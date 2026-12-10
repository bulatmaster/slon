# TUI-панель только по запросу

Графический SLON скрывает TUI Tabby, включая отключение и переподключение
клиента. Подключение обычным tmux само по себе панель не включает.
Для SSH запускай `~/terminal-tabs.sh`: он явно разрешает TUI на время
подключения. После отключения панель снова блокируется.

Политика реализована в `gui/tui_policy.py`, поверх существующего
`gui/sidebar_mode.py`. SLON использует её для переключения режима и hooks
`client-attached[87]`, `client-detached[87]`. Режим телефона сохраняется.

Проверка: `cd agent-terminal/gui && python3 -m unittest -v test_tui_policy`.

## Проверка установленного Tabby

Если TUI появляется рядом с графической панелью при `@slon_native_sidebar=1`,
проверить установленный бинарник, а не только daemon: команда `new-window`
тоже должна учитывать этот флаг (`newwindow-native-sidebar.patch`).
6 декабря 2026 исправление применено к установленным исходникам, Tabby
пересобран и заменён без перезапуска агентов. Проверка до замены падала,
после замены проходит:

```sh
cd ~/Projects/_environment/slon/desktop/gui
python3 -m unittest test_sidebar_mode.SidebarModeTest.test_new_window_skips_tui_only_in_native_mode test_tui_policy
```
