import 'dart:io';

import 'package:flutter/gestures.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:xterm/xterm.dart';

import 'connection.dart';
import 'dictation.dart';
import 'quick_keys.dart';
import 'recorded_dictation.dart';
import 'terminal_ime.dart';
import 'terminal_links.dart';

const green = Color(0xff8fbd89);
const background = Color(0xff191b1a);

void main() => runApp(const SlonApp());

class SlonApp extends StatelessWidget {
  const SlonApp({super.key});
  @override
  Widget build(BuildContext context) => MaterialApp(
    title: 'SLON',
    debugShowCheckedModeBanner: false,
    theme: ThemeData(
      brightness: Brightness.dark,
      scaffoldBackgroundColor: background,
      colorScheme: ColorScheme.fromSeed(
        seedColor: green,
        brightness: Brightness.dark,
        surface: background,
      ),
      appBarTheme: const AppBarTheme(
        backgroundColor: background,
        surfaceTintColor: Colors.transparent,
      ),
      inputDecorationTheme: InputDecorationTheme(
        filled: true,
        fillColor: const Color(0xff252826),
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(16),
          borderSide: BorderSide.none,
        ),
      ),
    ),
    home: const Workspace(),
  );
}

class Workspace extends StatefulWidget {
  const Workspace({super.key, this.connection});
  final SlonConnection? connection;
  @override
  State<Workspace> createState() => _WorkspaceState();
}

class _WorkspaceState extends State<Workspace> with WidgetsBindingObserver {
  late final connection = widget.connection ?? SlonConnection();
  final scaffold = GlobalKey<ScaffoldState>();
  final terminalView = GlobalKey<TerminalViewState>();
  final terminalFocus = FocusNode();
  final terminalScroll = ScrollController();
  PointerDownEvent? terminalTouch;
  TerminalIme? terminalIme;
  final composer = TextEditingController(), search = TextEditingController();
  late final Dictation voice;
  late final Future<void> draftRestored;
  Future<void> draftWrites = Future<void>.value();
  Future<void> lastDraftWrite = Future<void>.value();
  bool draftEdited = false;
  bool attaching = false;
  bool insertingDictation = false;
  bool _autoConnectAttempted = false;
  bool _keepConnectionInBackground = false;
  final composerScroll = ScrollController();

  void saveDraft() {
    draftEdited = true;
    if (voice.busy) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && composerScroll.hasClients) {
          composerScroll.animateTo(
            composerScroll.position.maxScrollExtent,
            duration: const Duration(milliseconds: 150),
            curve: Curves.easeOut,
          );
        }
      });
    }
    if (mounted) setState(() {});
    final value = composer.text;
    // Serialize writes so a slow earlier hypothesis cannot replace newer text.
    lastDraftWrite = draftWrites.then(
      (_) => SlonConnection.storage.write(key: 'composer-draft', value: value),
    );
    draftWrites = lastDraftWrite.catchError((Object _) {});
  }

  Future<void> restoreDraft() async {
    try {
      final saved = await SlonConnection.storage.read(key: 'composer-draft');
      if (mounted && !draftEdited && saved != null) {
        composer.value = TextEditingValue(
          text: saved,
          selection: TextSelection.collapsed(offset: saved.length),
        );
      }
    } catch (_) {
      // A storage failure must not prevent terminal access.
    }
  }

  final collapsed = <String>{};
  String query = '';
  double fontSize = 12;
  final quickModifiers = <QuickModifier>{};
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    if (Platform.isAndroid) {
      terminalIme = TerminalIme(
        terminal: connection.terminal,
        onComposing: (text) {
          terminalView.currentState?.renderTerminal.composingText = text;
        },
        scrollToBottom: () {
          if (terminalScroll.hasClients) {
            terminalScroll.jumpTo(terminalScroll.position.maxScrollExtent);
          }
        },
        isKeyboardVisible: () =>
            mounted && View.of(context).viewInsets.bottom > 0,
        onShortcutText: (text) => inputShortcutText(text),
        onShortcutKey: (key) {
          if (quickModifiers.isEmpty) return false;
          quickKey(key);
          return true;
        },
      );
      terminalFocus.addListener(terminalFocusChanged);
    }
    void showVoiceMessage(String message) {
      if (mounted) notice(message);
    }

    voice = Platform.isAndroid
        ? RecordedDictation(
            composer,
            transcribe: connection.transcribe,
            onComplete: insertDictation,
            onMessage: showVoiceMessage,
            persistDraft: () => lastDraftWrite,
          )
        : VoiceDictation(
            composer,
            onComplete: insertDictation,
            onMessage: showVoiceMessage,
          );
    voice.addListener(voiceChanged);
    composer.addListener(saveDraft);
    draftRestored = restoreDraft();
    connection.addListener(changed);
    connection
        .load()
        .then((_) {
          if (mounted &&
              WidgetsBinding.instance.lifecycleState !=
                  AppLifecycleState.paused) {
            connectOnOpen();
          }
        })
        .catchError((Object e) {
          connection.message = 'Не удалось прочитать настройки. Открой подключение и сохрани их снова.';
          changed();
        });
  }

  void connectOnOpen() {
    if (!_autoConnectAttempted &&
        !connection.connected &&
        !connection.busy &&
        connection.profile != null) {
      connectTerminal();
    }
  }

  Future<void> connectTerminal() {
    _autoConnectAttempted = true;
    return connection.connect();
  }

  void notice(String message) {
    final messenger = ScaffoldMessenger.of(context);
    messenger.hideCurrentMaterialBanner();
    messenger.showMaterialBanner(
      MaterialBanner(
        content: Text(message),
        actions: [
          TextButton(
            onPressed: messenger.hideCurrentMaterialBanner,
            child: const Text('OK'),
          ),
        ],
      ),
    );
  }

  void voiceChanged() {
    if (mounted) setState(() {});
  }

  void changed() {
    if (!connection.controlling && voice.busy) voice.cancel();
    if (!connection.controlling) {
      terminalIme?.close();
      quickModifiers.clear();
    }
    syncConnectionService();
    if (mounted) setState(() {});
  }

  Future<void> syncConnectionService() async {
    if (!Platform.isAndroid) return;
    final keepAlive =
        connection.controlling || connection.takingControl || connection.busy;
    if (keepAlive == _keepConnectionInBackground) return;
    _keepConnectionInBackground = keepAlive;
    try {
      await const MethodChannel('slon/platform')
          .invokeMethod<void>('keepConnectionInBackground', keepAlive);
    } on PlatformException catch (e) {
      debugPrint('SLON: $e');
      if (_keepConnectionInBackground == keepAlive) {
        _keepConnectionInBackground = !keepAlive;
      }
    }
  }

  void terminalFocusChanged() {
    if (terminalFocus.hasFocus) return;
    terminalIme?.flush();
    terminalIme?.close();
  }

  void openTerminalKeyboard() {
    if (!connection.controlling) return;
    final ime = terminalIme;
    if (ime == null) {
      terminalView.currentState?.requestKeyboard();
    } else {
      terminalFocus.requestFocus();
      ime.show();
    }
  }

  void closeTerminalKeyboard() {
    terminalIme?.flush();
    terminalIme?.close();
    terminalView.currentState?.closeKeyboard();
  }

  void terminalTapStart(PointerDownEvent event) {
    if (terminalTouch != null ||
        !connection.controlling ||
        event.buttons != kPrimaryButton ||
        (terminalScroll.hasClients &&
            terminalScroll.position.isScrollingNotifier.value)) {
      terminalTouch = null;
      return;
    }
    terminalTouch = event;
  }

  void terminalTapMove(PointerMoveEvent event) {
    final start = terminalTouch;
    if (start != null &&
        start.pointer == event.pointer &&
        (event.position - start.position).distance > kTouchSlop) {
      terminalTouch = null;
    }
  }

  Future<void> terminalTapEnd(PointerUpEvent event) async {
    final start = terminalTouch;
    terminalTouch = null;
    final render = terminalView.currentState?.renderTerminal;
    if (start == null ||
        start.pointer != event.pointer ||
        event.timeStamp - start.timeStamp >= kLongPressTimeout ||
        (event.position - start.position).distance > kTouchSlop ||
        !connection.controlling ||
        render == null) {
      return;
    }
    final cell = render.getCellOffset(render.globalToLocal(event.position));
    final url = terminalLinkAt(connection.terminal, cell);
    if (url == null) {
      openTerminalKeyboard();
      return;
    }
    closeTerminalKeyboard();
    try {
      await const MethodChannel('slon/platform')
          .invokeMethod<void>('openUrl', url.toString());
    } catch (_) {
      if (mounted) notice('Не удалось открыть ссылку');
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    terminalFocus.removeListener(terminalFocusChanged);
    terminalIme?.close();
    terminalFocus.dispose();
    terminalScroll.dispose();
    connection.removeListener(changed);
    connection.dispose();
    voice.removeListener(voiceChanged);
    voice.dispose();
    composer.removeListener(saveDraft);
    composer.dispose();
    composerScroll.dispose();
    search.dispose();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused) {
      voice.cancel();
    } else if (state == AppLifecycleState.detached) {
      connection.disconnect();
    } else if (state == AppLifecycleState.resumed) {
      connectOnOpen();
      syncConnectionService();
    }
  }

  Future<void> act(String action, {String? id, String? name}) async {
    terminalIme?.flush();
    if (action != 'rename') clearModifiers();
    if (voice.busy) voice.cancel();
    try {
      await connection.act(action, id: id, name: name);
    } catch (e) {
      if (mounted) {
        notice('$e');
      }
    }
  }

  Future<void> edit(Map<String, dynamic> row, String action) async {
    if (action == 'rename') {
      final input = TextEditingController(text: row['title']);
      final result = await showDialog<String>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('Название вкладки'),
          content: TextField(
            controller: input,
            autofocus: true,
            decoration: const InputDecoration(
              helperText: 'Пустое поле — название от приложения',
            ),
            onSubmitted: (v) => Navigator.pop(ctx, v),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx),
              child: const Text('Отмена'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(ctx, input.text),
              child: const Text('Сохранить'),
            ),
          ],
        ),
      );
      if (result != null) await act('rename', id: row['id'], name: result);
    } else if (action == 'close') {
      final yes = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('Закрыть вкладку?'),
          content: Text(
            '${row['title']}\n\nПроцесс в этой вкладке будет остановлен.',
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Отмена'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Закрыть'),
            ),
          ],
        ),
      );
      if (yes == true) await act('close', id: row['id']);
    }
  }

  Widget menu(Map<String, dynamic> row) => PopupMenuButton<String>(
    tooltip: 'Действия с вкладкой',
    onSelected: (v) => edit(row, v),
    itemBuilder: (_) => [
      PopupMenuItem(enabled: false, child: Text(row['title'], maxLines: 2)),
      const PopupMenuItem(value: 'rename', child: Text('Переименовать')),
      const PopupMenuItem(value: 'close', child: Text('Закрыть вкладку')),
    ],
  );

  Future<void> contextMenu(Map<String, dynamic> row) async {
    final action = await showModalBottomSheet<String>(
      context: context,
      builder: (ctx) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Padding(
              padding: const EdgeInsets.all(20),
              child: Text(
                row['title'],
                style: const TextStyle(fontWeight: FontWeight.w600),
              ),
            ),
            ListTile(
              leading: const Icon(Icons.edit_outlined),
              title: const Text('Переименовать'),
              onTap: () => Navigator.pop(ctx, 'rename'),
            ),
            ListTile(
              leading: const Icon(Icons.close),
              title: const Text('Закрыть вкладку'),
              onTap: () => Navigator.pop(ctx, 'close'),
            ),
          ],
        ),
      ),
    );
    if (action != null && mounted) await edit(row, action);
  }

  Widget drawerProject(
    String group,
    List<Map<String, dynamic>> rows,
    Map<String, List<Map<String, dynamic>>> groups,
  ) {
    final active = rows.any((row) => row['active'] == true);
    final expanded = !collapsed.contains(group);
    final path = '${rows.first['path']}';
    final depth = groups.entries
        .where(
          (entry) =>
              entry.key != group &&
              path.startsWith('${entry.value.first['path']}/'),
        )
        .length;
    final indent = depth.clamp(0, 5) * 10.0;
    final headerColor = active ? green : const Color(0xffdedfdc);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: EdgeInsetsDirectional.fromSTEB(8 + indent, 5, 8, 2),
          child: Material(
            color: active ? const Color(0xff303b31) : const Color(0xff2c302d),
            borderRadius: BorderRadius.circular(7),
            child: Semantics(
              header: true,
              expanded: expanded,
              child: ListTile(
                dense: true,
                minTileHeight: 34,
                minVerticalPadding: 1,
                minLeadingWidth: 19,
                horizontalTitleGap: 7,
                contentPadding: const EdgeInsets.symmetric(horizontal: 8),
                leading: Icon(
                  expanded ? Icons.folder_open_outlined : Icons.folder_outlined,
                  color: headerColor,
                  size: 17,
                ),
                title: Text(
                  group,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 13,
                    color: headerColor,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                trailing: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      '${rows.length}',
                      style: const TextStyle(
                        fontSize: 11,
                        color: Colors.white54,
                      ),
                    ),
                    const SizedBox(width: 7),
                    Icon(
                      expanded ? Icons.expand_more : Icons.chevron_right,
                      color: headerColor,
                      size: 16,
                    ),
                  ],
                ),
                onTap: () => setState(() {
                  if (!collapsed.remove(group)) collapsed.add(group);
                }),
              ),
            ),
          ),
        ),
        if (expanded || query.isNotEmpty)
          for (final row in rows)
            if ('${row['title']} $group'.toLowerCase().contains(query))
              drawerSession(row, indent),
      ],
    );
  }

  Widget drawerSession(Map<String, dynamic> row, double indent) => Padding(
    padding: EdgeInsetsDirectional.fromSTEB(48 + indent, 0, 8, 2),
    child: Material(
      color: row['active'] == true
          ? green.withValues(alpha: .18)
          : Colors.transparent,
      borderRadius: BorderRadius.circular(7),
      child: ListTile(
        dense: true,
        minTileHeight: 36,
        minVerticalPadding: 1,
        contentPadding: const EdgeInsets.symmetric(horizontal: 10),
        title: Text(
          row['title'],
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(
            fontSize: 14,
            color: row['active'] == true
                ? green
                : Colors.white.withValues(
                    alpha: row['sleeping'] == true ? .4 : .85,
                  ),
          ),
        ),
        trailing: row['bell'] == true
            ? const Icon(
                Icons.notifications_active,
                semanticLabel: 'Требует внимания',
                color: Color(0xffebc46b),
                size: 16,
              )
            : null,
        onLongPress: () => contextMenu(row),
        onTap: connection.connected
            ? () async {
                await act('select', id: row['id']);
                if (mounted) {
                  scaffold.currentState?.closeDrawer();
                  FocusScope.of(context).unfocus();
                }
              }
            : null,
      ),
    ),
  );

  Widget drawer() {
    final groups = <String, List<Map<String, dynamic>>>{};
    for (final row in connection.windows) {
      groups.putIfAbsent(row['group'], () => []).add(row);
    }
    final names = groups.keys.toList()
      ..sort(
        (a, b) => '${groups[a]!.first['path']}'.compareTo(
          '${groups[b]!.first['path']}',
        ),
      );
    return Drawer(
      width: 340,
      backgroundColor: const Color(0xff202321),
      child: SafeArea(
        child: Column(
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(14, 4, 8, 4),
              child: Row(
                children: [
                  const Text(
                    '>S_',
                    style: TextStyle(
                      fontFamily: 'monospace',
                      fontSize: 23,
                      fontWeight: FontWeight.bold,
                      color: green,
                    ),
                  ),
                  const SizedBox(width: 12),
                  const Text(
                    'SLON',
                    style: TextStyle(fontSize: 19, letterSpacing: 3),
                  ),
                  const Spacer(),
                  IconButton(
                    tooltip: 'Новая вкладка',
                    onPressed: connection.connected ? () => act('new') : null,
                    icon: const Icon(Icons.add),
                  ),
                ],
              ),
            ),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 14),
              child: TextField(
                controller: search,
                decoration: const InputDecoration(
                  hintText: 'Найти сессию',
                  prefixIcon: Icon(Icons.search, size: 19),
                  prefixIconConstraints: BoxConstraints(
                    minWidth: 40,
                    minHeight: 40,
                  ),
                  isDense: true,
                  contentPadding: EdgeInsets.symmetric(
                    horizontal: 10,
                    vertical: 8,
                  ),
                ),
                onChanged: (v) => setState(() => query = v.toLowerCase()),
              ),
            ),
            const SizedBox(height: 6),
            Expanded(
              child: ListView(
                children: [
                  for (final group in names)
                    if (groups[group]!.any(
                      (r) =>
                          '${r['title']} $group'.toLowerCase().contains(query),
                    ))
                      drawerProject(group, groups[group]!, groups),
                  if (groups.isEmpty)
                    const Padding(
                      padding: EdgeInsets.all(24),
                      child: Text(
                        'Подключись к ноутбуку, чтобы увидеть свои сессии.',
                        style: TextStyle(color: Colors.white54),
                      ),
                    ),
                ],
              ),
            ),
            const Divider(height: 1),
            ListTile(
              leading: const Icon(Icons.settings_outlined),
              title: const Text('Подключение'),
              onTap: settings,
            ),
            if (connection.connected)
              ListTile(
                leading: const Icon(Icons.link_off),
                title: const Text('Отключиться'),
                onTap: () {
                  connection.disconnect();
                  scaffold.currentState?.closeDrawer();
                },
              ),
          ],
        ),
      ),
    );
  }

  Future<void> settings() async {
    scaffold.currentState?.closeDrawer();
    final updated = await Navigator.of(context).push<Map<String, dynamic>>(
      MaterialPageRoute(
        builder: (_) => ConnectionSettings(initial: connection.profile),
      ),
    );
    if (updated != null) {
      connection.disconnect();
      await connection.saveProfile(updated);
    }
  }

  Future<void> attachImage({bool clipboard = false}) async {
    final id = connection.current?['id'] as String?;
    if (attaching || voice.busy || !connection.controlling || id == null) {
      return;
    }
    terminalIme?.flush();
    setState(() => attaching = true);
    try {
      final bytes = await const MethodChannel('slon/platform')
          .invokeMethod<Uint8List>(clipboard ? 'clipboardImage' : 'pickImage');
      if (bytes == null) {
        if (clipboard) {
          final text = await Clipboard.getData(Clipboard.kTextPlain);
          if (text?.text?.isNotEmpty == true &&
              connection.controlling &&
              connection.current?['id'] == id) {
            connection.terminal.paste(text!.text!);
          }
        }
        return;
      }
      await connection.attachImage(bytes, id);
      if (mounted) {
        notice('Картинка передана · агенту отправлен Ctrl+V');
      }
    } catch (e) {
      if (mounted) notice('Не удалось вставить картинку: $e');
    } finally {
      if (mounted) setState(() => attaching = false);
    }
  }

  Future<void> toggleDictation() async {
    await draftRestored;
    if (mounted && connection.controlling && !insertingDictation) {
      await voice.toggle();
    }
  }

  Future<void> insertDictation() async {
    final id = connection.current?['id'] as String?;
    final draft = composer.text;
    final text = draft.trimRight();
    if (text.isEmpty ||
        !connection.controlling ||
        voice.busy ||
        insertingDictation ||
        id == null) {
      return;
    }
    terminalIme?.flush();
    setState(() => insertingDictation = true);
    try {
      await connection.pasteDictation('$text ', id);
      if (mounted && composer.text == draft) composer.clear();
    } catch (_) {
      if (mounted) notice('Вставку не удалось подтвердить. Текст сохранён.');
    } finally {
      if (mounted) setState(() => insertingDictation = false);
    }
  }

  void clearModifiers() {
    if (quickModifiers.isNotEmpty) setState(quickModifiers.clear);
  }

  void toggleModifier(QuickModifier modifier) {
    terminalIme?.flush();
    setState(() {
      if (!quickModifiers.remove(modifier)) quickModifiers.add(modifier);
    });
  }

  void quickKey(TerminalKey key, {Set<QuickModifier> extra = const {}}) {
    if (!connection.controlling) return;
    terminalIme?.flush();
    final modifiers = {...quickModifiers, ...extra};
    clearModifiers();
    final sequence = modifiedKeySequence(key, modifiers);
    if (sequence != null) {
      connection.key(sequence);
    } else {
      connection.terminal.keyInput(
        key,
        ctrl: modifiers.contains(QuickModifier.ctrl),
        alt: modifiers.contains(QuickModifier.alt),
        shift: modifiers.contains(QuickModifier.shift),
      );
    }
  }

  bool inputShortcutText(String text, {Set<QuickModifier> extra = const {}}) {
    if (!connection.controlling ||
        text.runes.length != 1 ||
        (quickModifiers.isEmpty && extra.isEmpty)) {
      return false;
    }
    final modifiers = {...quickModifiers, ...extra};
    clearModifiers();
    if (modifiers.contains(QuickModifier.ctrl) &&
        !modifiers.contains(QuickModifier.alt) &&
        shortcutLetter(text) == 'v') {
      attachImage(clipboard: true);
    } else {
      connection.key(modifiedText(text, modifiers));
    }
    return true;
  }

  void quickText(String text, {bool control = false}) {
    terminalIme?.flush();
    if (control) clearModifiers();
    if (!inputShortcutText(text, extra: {if (control) QuickModifier.ctrl})) {
      connection.key(text);
    }
  }

  static final _hardwareKeys = {
    LogicalKeyboardKey.enter: TerminalKey.enter,
    LogicalKeyboardKey.tab: TerminalKey.tab,
    LogicalKeyboardKey.escape: TerminalKey.escape,
    LogicalKeyboardKey.backspace: TerminalKey.backspace,
    LogicalKeyboardKey.delete: TerminalKey.delete,
    LogicalKeyboardKey.arrowLeft: TerminalKey.arrowLeft,
    LogicalKeyboardKey.arrowUp: TerminalKey.arrowUp,
    LogicalKeyboardKey.arrowDown: TerminalKey.arrowDown,
    LogicalKeyboardKey.arrowRight: TerminalKey.arrowRight,
    LogicalKeyboardKey.home: TerminalKey.home,
    LogicalKeyboardKey.end: TerminalKey.end,
    LogicalKeyboardKey.pageUp: TerminalKey.pageUp,
    LogicalKeyboardKey.pageDown: TerminalKey.pageDown,
  };

  KeyEventResult terminalKeyEvent(FocusNode node, KeyEvent event) {
    if (terminalIme?.isComposing == true) {
      return KeyEventResult.skipRemainingHandlers;
    }
    if (event is! KeyDownEvent || !connection.controlling) {
      return KeyEventResult.ignored;
    }
    final keyboard = HardwareKeyboard.instance;
    if (keyboard.isControlPressed &&
        event.logicalKey == LogicalKeyboardKey.keyV) {
      clearModifiers();
      attachImage(clipboard: true);
      return KeyEventResult.handled;
    }
    if (quickModifiers.isEmpty) return KeyEventResult.ignored;
    final extra = {
      if (keyboard.isControlPressed) QuickModifier.ctrl,
      if (keyboard.isAltPressed) QuickModifier.alt,
      if (keyboard.isShiftPressed) QuickModifier.shift,
    };
    final key = _hardwareKeys[event.logicalKey];
    if (key != null) {
      quickKey(key, extra: extra);
      return KeyEventResult.handled;
    }
    return inputShortcutText(
          event.character ?? event.logicalKey.keyLabel,
          extra: extra,
        )
        ? KeyEventResult.handled
        : KeyEventResult.ignored;
  }

  Widget connectionAction() {
    final pending = connection.busy || connection.takingControl;
    return SingleChildScrollView(
      padding: const EdgeInsets.all(24),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (!pending &&
              !connection.connected &&
              connection.message.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(bottom: 16),
              child: Text(connection.message, textAlign: TextAlign.center),
            ),
          if (pending) ...[
            const CircularProgressIndicator(),
            const SizedBox(height: 16),
          ],
          FilledButton(
            onPressed: pending
                ? () => connection.disconnect()
                : connection.connected
                ? () async {
                    try {
                      await connection.takeControl();
                    } catch (e) {
                      if (mounted) notice('$e');
                    }
                  }
                : connection.profile == null
                ? settings
                : connectTerminal,
            child: Text(
              pending
                  ? 'Отменить'
                  : connection.connected
                  ? 'Открыть терминал'
                  : connection.profile == null
                  ? 'Настроить SSH'
                  : 'Подключиться',
            ),
          ),
        ],
      ),
    );
  }

  VoidCallback? get submitTerminal =>
      voice.busy || insertingDictation ? null : () => quickKey(TerminalKey.enter);

  Widget terminalControls(String? tabId) => Column(
    mainAxisSize: MainAxisSize.min,
    children: [
      QuickKeys(
        modifiers: quickModifiers,
        onModifier: toggleModifier,
        onKey: quickKey,
        onEnter: submitTerminal,
        onText: quickText,
        onControl: (text) => quickText(text, control: true),
        onCommand: (command) {
          if (!connection.controlling || connection.current?['id'] != tabId) {
            return;
          }
          terminalIme?.flush();
          clearModifiers();
          connection.terminal.paste(command);
        },
        onFontSize: (delta) =>
            setState(() => fontSize = (fontSize + delta).clamp(8, 22)),
        onPaste: attaching || voice.busy
            ? null
            : () => attachImage(clipboard: true),
        accent: green,
      ),
      if (voice.busy)
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 4),
          child: LinearProgressIndicator(
            color: voice.recognizing ? Colors.amber : green,
            backgroundColor: const Color(0xff303431),
            minHeight: 3,
          ),
        ),
      if (voice.busy || voice.hasPendingAudio || composer.text.isNotEmpty)
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12),
          child: Align(
            alignment: Alignment.centerLeft,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  voice.recognizing
                      ? 'Распознаю последние слова…'
                      : voice.busy
                      ? 'Слушаю…'
                      : voice.hasPendingAudio
                      ? 'Запись сохранена'
                      : 'Сохранённая диктовка',
                  style: const TextStyle(color: Colors.white60),
                ),
                if (composer.text.isNotEmpty)
                  ConstrainedBox(
                    constraints: const BoxConstraints(maxHeight: 85),
                    child: SingleChildScrollView(
                      controller: composerScroll,
                      child: Text(composer.text),
                    ),
                  ),
                if (!voice.busy && composer.text.isNotEmpty)
                  TextButton(
                    onPressed: insertingDictation ? null : insertDictation,
                    child: const Text('Вставить в терминал'),
                  ),
                if (!voice.busy && voice.hasPendingAudio)
                  TextButton(
                    onPressed: voice.discardAudio,
                    child: const Text('Удалить запись'),
                  ),
              ],
            ),
          ),
        ),
      Padding(
        padding: const EdgeInsets.fromLTRB(8, 4, 8, 6),
        child: Row(
          children: [
            IconButton(
              tooltip: 'Открыть клавиатуру',
              onPressed: openTerminalKeyboard,
              icon: const Icon(Icons.keyboard),
            ),
            IconButton(
              tooltip: 'Прикрепить изображение',
              onPressed: attaching || voice.busy ? null : () => attachImage(),
              icon: attaching
                  ? const SizedBox.square(
                      dimension: 18,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.add_photo_alternate_outlined),
            ),
            const Spacer(),
            IconButton.filledTonal(
              style: IconButton.styleFrom(
                minimumSize: const Size(56, 56),
                maximumSize: const Size(56, 56),
                backgroundColor: voice.busy ? green : const Color(0xff303431),
                foregroundColor: voice.busy ? background : Colors.white70,
              ),
              iconSize: 32,
              tooltip: voice.listening
                  ? 'Остановить диктовку'
                  : voice.hasPendingAudio && !voice.busy
                  ? 'Повторить распознавание'
                  : 'Диктовка на русском',
              onPressed:
                  insertingDictation || (voice.recognizing && !voice.recording)
                  ? null
                  : toggleDictation,
              icon: voice.starting || voice.recognizing
                  ? const SizedBox(
                      width: 20,
                      height: 20,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : Icon(
                      voice.recording
                          ? Icons.stop_rounded
                          : voice.hasPendingAudio
                          ? Icons.refresh
                          : Icons.mic_none,
                    ),
            ),
            const SizedBox(width: 8),
            IconButton.filled(
              tooltip: 'Отправить',
              onPressed: submitTerminal,
              icon: const Icon(Icons.arrow_upward),
            ),
          ],
        ),
      ),
    ],
  );

  @override
  Widget build(BuildContext context) {
    final active = connection.current;
    if (terminalIme?.isComposing == true) {
      // TerminalView resets its composition overlay when it rebuilds.
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) {
          terminalView.currentState?.renderTerminal.composingText =
              terminalIme?.composingText;
        }
      });
    }
    return Scaffold(
      key: scaffold,
      drawer: drawer(),
      resizeToAvoidBottomInset: true,
      appBar: AppBar(
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              active?['title'] ?? 'SLON',
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600),
            ),
            if (connection.connected)
              Text(
                active?['group'] ?? 'Сессии',
                style: const TextStyle(fontSize: 11, color: Colors.white54),
              ),
          ],
        ),
        actions: [
          if (connection.connected)
            IconButton(
              tooltip: 'Новая вкладка',
              onPressed: () => act('new'),
              icon: const Icon(Icons.add),
            ),
          if (connection.connected && active != null) menu(active),
          if (!connection.connected)
            IconButton(
              tooltip: 'Настройки',
              onPressed: settings,
              icon: const Icon(Icons.settings_outlined),
            ),
        ],
      ),
      body: SafeArea(
        top: false,
        child: LayoutBuilder(
          builder: (_, space) => Column(
            children: [
              Expanded(
                child: Stack(
                  children: [
                    Positioned.fill(
                      child: Opacity(
                        opacity: connection.controlling
                            ? (active?['sleeping'] == true ? .4 : 1)
                            : .18,
                        // xterm 4.0.0 does not forward its public onTapUp.
                        child: Listener(
                          onPointerDown: terminalTapStart,
                          onPointerMove: terminalTapMove,
                          onPointerCancel: (_) => terminalTouch = null,
                          onPointerUp: terminalTapEnd,
                          child: TerminalView(
                            connection.terminal,
                            key: terminalView,
                            focusNode: terminalFocus,
                            scrollController: terminalScroll,
                            keyboardType: TextInputType.text,
                            onKeyEvent: terminalKeyEvent,
                            hardwareKeyboardOnly: terminalIme != null,
                            readOnly: !connection.controlling,
                            textStyle: TerminalStyle(
                              fontSize: fontSize,
                              fontFamily: 'monospace',
                            ),
                            padding: const EdgeInsets.symmetric(
                              horizontal: 8,
                              vertical: 6,
                            ),
                            theme: TerminalThemes.defaultTheme,
                          ),
                        ),
                      ),
                    ),
                    if (!connection.controlling)
                      Center(child: connectionAction()),
                  ],
                ),
              ),
              if (connection.controlling)
                ConstrainedBox(
                  constraints: BoxConstraints(
                    maxHeight: (space.maxHeight - 40).clamp(0, space.maxHeight),
                  ),
                  child: SingleChildScrollView(
                    child: terminalControls(active?['id'] as String?),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class ConnectionSettings extends StatefulWidget {
  const ConnectionSettings({super.key, this.initial});
  final Map<String, dynamic>? initial;
  @override
  State<ConnectionSettings> createState() => _ConnectionSettingsState();
}

class _ConnectionSettingsState extends State<ConnectionSettings> {
  final fields = <String, TextEditingController>{};
  final labels = const {
    'localHost': 'Локальный адрес ноутбука (пусто — только сервер)',
    'localPort': 'Локальный порт SLON',
    'host': 'Адрес ноутбука (из сервера-посредника)',
    'port': 'Порт ноутбука',
    'user': 'Пользователь ноутбука',
    'hostFingerprint': 'Отпечаток ноутбука SHA256:…',
    'jumpHost': 'Сервер-посредник (пусто — напрямую)',
    'jumpPort': 'Порт сервера',
    'jumpUser': 'Пользователь сервера',
    'jumpFingerprint': 'Отпечаток сервера SHA256:…',
    'privateKey': 'Закрытый SSH-ключ',
  };
  @override
  void initState() {
    super.initState();
    for (final key in labels.keys) {
      fields[key] = TextEditingController(
        text:
            '${widget.initial?[key] ?? (key == 'localHost'
                    ? '192.168.0.100'
                    : key == 'localPort'
                    ? 2222
                    : key == 'port' || key == 'jumpPort'
                    ? 22
                    : '')}',
      );
    }
  }

  @override
  void dispose() {
    for (final field in fields.values) {
      field.dispose();
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Подключение')),
    body: ListView(
      padding: const EdgeInsets.all(20),
      children: [
        const Text(
          'Ключ хранится в защищённом хранилище телефона. Отпечатки проверяются при каждом подключении.',
          style: TextStyle(color: Colors.white60),
        ),
        const SizedBox(height: 20),
        for (final key in labels.keys)
          Padding(
            padding: const EdgeInsets.only(bottom: 16),
            child: TextField(
              controller: fields[key],
              obscureText: key == 'privateKey',
              autocorrect: false,
              enableSuggestions: false,
              decoration: InputDecoration(
                labelText: labels[key],
                suffixIcon: key == 'privateKey'
                    ? IconButton(
                        tooltip: 'Вставить SSH-ключ',
                        icon: const Icon(Icons.content_paste),
                        onPressed: () async {
                          final data = await Clipboard.getData(
                            Clipboard.kTextPlain,
                          );
                          if (mounted && data?.text != null) {
                            fields[key]!.text = data!.text!;
                          }
                        },
                      )
                    : null,
              ),
              keyboardType: key.endsWith('ort')
                  ? TextInputType.number
                  : TextInputType.text,
            ),
          ),
        FilledButton(
          onPressed: () {
            final p = {
              for (final entry in fields.entries)
                entry.key: entry.value.text.trim(),
            };
            final jump = p['jumpHost']!.isNotEmpty;
            if (p['host']!.isEmpty ||
                p['user']!.isEmpty ||
                int.tryParse(p['port']!) == null ||
                !p['hostFingerprint']!.startsWith('SHA256:') ||
                !p['privateKey']!.contains('PRIVATE KEY') ||
                (jump &&
                    (p['jumpUser']!.isEmpty ||
                        int.tryParse(p['jumpPort']!) == null ||
                        !p['jumpFingerprint']!.startsWith('SHA256:')))) {
              ScaffoldMessenger.of(context).showSnackBar(
                const SnackBar(
                  content: Text(
                    'Проверь адреса, порты, ключ и отпечатки серверов.',
                  ),
                ),
              );
              return;
            }
            Navigator.pop(context, p);
          },
          child: const Text('Сохранить'),
        ),
      ],
    ),
  );
}
