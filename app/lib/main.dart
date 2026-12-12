import 'dart:async';
import 'dart:io';
import 'dart:convert';

import 'package:flutter/gestures.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/rendering.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:xterm/xterm.dart';

import 'connection.dart';
import 'local_connection.dart';
import 'dictation.dart';
import 'quick_keys.dart';
import 'recorded_dictation.dart';
import 'terminal_ime.dart';
import 'terminal_links.dart';
import 'session_groups.dart';
import 'session_picker.dart';

const green = Color(0xff8fbd89);
const background = Color(0xff191b1a);
const tagColors = <String, (String, Color)>{
  'red': ('Красный', Color(0xffff453a)),
  'orange': ('Оранжевый', Color(0xffff9f0a)),
  'yellow': ('Жёлтый', Color(0xffffd60a)),
  'green': ('Зелёный', Color(0xff32d74b)),
  'blue': ('Синий', Color(0xff0a84ff)),
  'purple': ('Фиолетовый', Color(0xffbf5af2)),
  'gray': ('Серый', Color(0xff98989d)),
};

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
  late final connection = widget.connection ?? (defaultTargetPlatform == TargetPlatform.linux ? LocalConnection() : SlonConnection());
  final scaffold = GlobalKey<ScaffoldState>();
  final terminalView = GlobalKey<TerminalViewState>();
  final terminalFocus = FocusNode();
  final desktopTerminalController = TerminalController(suspendPointerInput: true);
  final terminalScroll = ScrollController();
  final activeDrawerRow = GlobalKey();
  String? lastSidebarActiveId;
  bool historyNavigating = false;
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
  double fontSize = defaultTargetPlatform == TargetPlatform.linux ? 15 : 12;
  bool desktopSidebar = true;
  bool groupByActivity = false;
  bool groupingEdited = false;
  Future<void> groupingWrites = Future<void>.value();
  bool pickerOpen = false;
  final quickModifiers = <QuickModifier>{};
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    HardwareKeyboard.instance.addHandler(globalShortcut);
    if (Platform.isAndroid || Platform.isIOS) {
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

    voice = (Platform.isAndroid || Platform.isIOS)
        ? RecordedDictation(
            composer,
            transcribe: connection.transcribe,
            onComplete: insertDictation,
            onMessage: showVoiceMessage,
            persistDraft: () => lastDraftWrite,
            canTranscribe: () => connection.controlling,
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
    lastSidebarActiveId = connection.current?['id'] as String?;
    revealActiveInSidebar();
    SlonConnection.storage.read(key: 'sidebar-grouping').then((value) {
      if (mounted && !groupingEdited) {
        setState(() => groupByActivity = value == 'activity');
        revealActiveInSidebar();
      }
    }).catchError((Object _) {});
    if (connection is LocalConnection) {
      desktopPreferences.readAsString().then((text) {
        final data = jsonDecode(text);
        if (mounted) { setState(() {
          fontSize = ((data['fontSize'] as num?)?.toDouble() ?? 15).clamp(8, 28);
          desktopSidebar = data['sidebar'] != false;
        }); }
        if (mounted && desktopSidebar) revealActiveInSidebar();
      }).catchError((Object _) {});
    }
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
    if (!connection.controlling) {
      terminalIme?.close();
      quickModifiers.clear();
    }
    syncConnectionService();
    final activeId = connection.connected ? (connection.current?['id'] as String?) : null;
    final activeChanged = activeId != lastSidebarActiveId;
    lastSidebarActiveId = activeId;
    if (mounted) {
      setState(() {});
      if (activeChanged && activeId != null) revealActiveInSidebar();
    }
  }

  Future<void> navigateHistory(int direction) async {
    if (!connection.canNavigateHistory(direction) || historyNavigating) return;
    setState(() => historyNavigating = true);
    terminalIme?.flush();
    clearModifiers();
    if (voice.busy) voice.cancel();
    try {
      await connection.act(direction < 0 ? 'history-back' : 'history-forward');
    } catch (error) {
      if (mounted) notice('$error');
    } finally {
      historyNavigating = false;
      if (mounted) setState(() {});
    }
  }

  void drawerChanged(bool opened) {
    if (!opened) return;
    revealActiveInSidebar();
  }

  void revealActiveInSidebar() {
    if (!mounted || !connection.connected) return;
    final desktop = defaultTargetPlatform == TargetPlatform.linux;
    if (desktop ? !desktopSidebar : scaffold.currentState?.isDrawerOpen != true) return;
    final active = connection.current;
    final id = active?['id'] as String?;
    if (id == null) return;
    final group = active?['group'] as String?;
    if (!groupByActivity && group != null && collapsed.remove(group)) {
      setState(() {});
    }
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !connection.connected || connection.current?['id'] != id) return;
      final rowContext = activeDrawerRow.currentContext;
      if (rowContext == null) return; // A search may hide this row.
      final object = rowContext.findRenderObject();
      final scrollable = Scrollable.maybeOf(rowContext);
      if (object == null || !object.attached || scrollable == null) return;
      final viewport = RenderAbstractViewport.maybeOf(object);
      if (viewport == null) return;
      final position = scrollable.position;
      if (!position.hasContentDimensions) return;
      final top = viewport.getOffsetToReveal(object, 0).offset;
      final bottom = viewport.getOffsetToReveal(object, 1).offset;
      final target = top < position.pixels ? top : bottom > position.pixels ? bottom : position.pixels;
      final offset = target.clamp(position.minScrollExtent, position.maxScrollExtent);
      if (offset != position.pixels) {
        position.animateTo(offset, duration: const Duration(milliseconds: 150), curve: Curves.easeOut);
      }
    });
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

  void openTerminalKeyboard({bool preferEnglish = false}) {
    if (!connection.controlling) return;
    final ime = terminalIme;
    if (ime == null) {
      terminalView.currentState?.requestKeyboard();
    } else {
      terminalFocus.requestFocus();
      ime.show(preferEnglish: preferEnglish);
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
      if (defaultTargetPlatform == TargetPlatform.linux) { terminalFocus.requestFocus(); return; }
      openTerminalKeyboard();
      return;
    }
    if (defaultTargetPlatform != TargetPlatform.linux) closeTerminalKeyboard();
    try {
      await MethodChannel(defaultTargetPlatform == TargetPlatform.linux ? 'slon/desktop' : 'slon/platform')
          .invokeMethod<void>('openUrl', url.toString());
    } catch (_) {
      if (mounted) notice('Не удалось открыть ссылку');
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    HardwareKeyboard.instance.removeHandler(globalShortcut);
    terminalFocus.removeListener(terminalFocusChanged);
    terminalIme?.close();
    terminalFocus.dispose();
    desktopTerminalController.dispose();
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
      // Allow one new attempt when returning to the app after a lost connection.
      _autoConnectAttempted = false;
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
    final previous = connection.current?['id'] as String?;
    if (action == 'select' && id != null) connection.showActiveWindow(id);
    try {
      await connection.act(action, id: id, name: name);
    } catch (e) {
      if (action == 'select' && id != null && previous != null && connection.current?['id'] == id) {
        connection.showActiveWindow(previous);
      }
      if (mounted) {
        notice('$e');
      }
    }
  }

  bool globalShortcut(KeyEvent event) {
    final keyboard = HardwareKeyboard.instance;
    if (defaultTargetPlatform != TargetPlatform.linux || !connection.connected ||
        pickerOpen || ModalRoute.of(context)?.isCurrent != true ||
        (event is! KeyDownEvent && event is! KeyRepeatEvent) || keyboard.isMetaPressed) {
      return false;
    }
    final ctrl = keyboard.isControlPressed, shift = keyboard.isShiftPressed;
    final alt = keyboard.isAltPressed, physical = event.physicalKey;
    final down = event is KeyDownEvent;
    if (ctrl && shift && !alt) {
      if (physical == PhysicalKeyboardKey.keyP) {
        if (down) unawaited(openSessionPicker());
        return true;
      }
      if (physical == PhysicalKeyboardKey.keyT) {
        if (down) unawaited(act('new'));
        return true;
      }
      if (physical == PhysicalKeyboardKey.keyW) {
        final row = connection.current;
        if (down && row != null) unawaited(edit(row, 'close', focusConfirm: true));
        return true;
      }
      if (physical == PhysicalKeyboardKey.keyB) {
        if (down) toggleDesktopSidebar();
        return true;
      }
    }
    final key = event.logicalKey;
    final zoomIn = key == LogicalKeyboardKey.equal || key == LogicalKeyboardKey.add || key == LogicalKeyboardKey.numpadAdd;
    final zoomOut = key == LogicalKeyboardKey.minus || key == LogicalKeyboardKey.numpadSubtract;
    final zoomReset = key == LogicalKeyboardKey.digit0 || key == LogicalKeyboardKey.numpad0;
    if (ctrl && !alt && (zoomIn || zoomOut || zoomReset)) {
      setState(() => fontSize = zoomReset ? 15 : (fontSize + (zoomOut ? -1 : 1)).clamp(8, 28));
      return true;
    }
    if (alt && !ctrl && !shift &&
        (event.logicalKey == LogicalKeyboardKey.arrowLeft || event.logicalKey == LogicalKeyboardKey.arrowRight)) {
      if (down) unawaited(navigateHistory(event.logicalKey == LogicalKeyboardKey.arrowLeft ? -1 : 1));
      return true;
    }
    if (!connection.controlling) return false;
    String? sequence;
    if (ctrl && event.logicalKey == LogicalKeyboardKey.tab) {
      sequence = alt ? (shift ? '\x1b[18;5~' : '\x1b[19;5~')
          : (shift ? '\x1b[1;5Q' : '\x1b[1;5P');
    } else if (!ctrl && !alt && !shift && event.logicalKey == LogicalKeyboardKey.f2) {
      sequence = '\x1b[15;5~';
    } else if (alt && !shift) {
      const digits = [PhysicalKeyboardKey.digit1, PhysicalKeyboardKey.digit2,
        PhysicalKeyboardKey.digit3, PhysicalKeyboardKey.digit4, PhysicalKeyboardKey.digit5,
        PhysicalKeyboardKey.digit6, PhysicalKeyboardKey.digit7, PhysicalKeyboardKey.digit8,
        PhysicalKeyboardKey.digit9, PhysicalKeyboardKey.digit0];
      final index = digits.indexOf(physical);
      if (index >= 0) {
        const suffixes = ['P', 'Q', 'R', 'S', '15~', '17~', '18~', '19~', '20~', '21~'];
        final suffix = suffixes[index], modifier = ctrl ? 7 : 4;
        sequence = suffix.length == 1 ? '\x1b[1;$modifier$suffix'
            : '\x1b[${suffix.substring(0, suffix.length - 1)};$modifier~';
      }
    }
    if (sequence == null) return false;
    connection.key(sequence);
    return true;
  }

  Future<void> openSessionPicker() async {
    pickerOpen = true;
    var started = false;
    final original = connection.current?['id'] as String?;
    Future<void>? worker;
    String? pending;
    Object? previewError;
    Future<void> runPreviews() async {
      while (pending != null && connection.connected) {
        final id = pending!;
        pending = null;
        try {
          await connection.command('preview-select', id: id);
        } catch (error) {
          previewError = error;
        }
      }
    }
    void preview(String id) {
      connection.previewTarget = id;
      connection.showActiveWindow(id);
      pending = id;
      worker ??= runPreviews().whenComplete(() => worker = null);
    }
    try {
      await connection.command('preview-start');
      started = true;
      connection.previewTarget = original;
      if (!mounted || !connection.connected) return;
      final selected = await showDialog<String>(context: context,
        builder: (_) => SessionPicker(windows: connection.windows, recent: connection.recentWindows,
          onPreview: preview));
      final finalId = selected ?? original;
      if (finalId != null) {
        connection.previewTarget = finalId;
        connection.showActiveWindow(finalId);
      }
      while (worker != null) {
        await worker;
      }
      if (connection.connected) {
        await connection.command('preview-end', id: selected, name: selected == null ? 'cancel' : 'commit');
        started = false;
        connection.previewTarget = null;
        await connection.refresh();
        if (previewError != null && mounted) notice('Не удалось показать вкладку: $previewError');
      }
    } catch (error) {
      if (mounted) notice('Не удалось открыть поиск вкладок: $error');
    } finally {
      if (started && connection.connected) {
        try {
          await connection.command('preview-end', name: 'cancel');
          connection.previewTarget = null;
          await connection.refresh();
        } catch (_) {}
      }
      connection.previewTarget = null;
      pickerOpen = false;
      if (mounted && connection.controlling) terminalFocus.requestFocus();
    }
  }

  void setGrouping(bool activity) {
    setState(() { groupingEdited = true; groupByActivity = activity; });
    revealActiveInSidebar();
    groupingWrites = groupingWrites.then((_) => SlonConnection.storage.write(
      key: 'sidebar-grouping', value: activity ? 'activity' : 'projects',
    )).catchError((Object _) { if (mounted) notice('Не удалось сохранить режим списка'); });
  }

  void toggleDesktopSidebar() {
    setState(() => desktopSidebar = !desktopSidebar);
    if (desktopSidebar) revealActiveInSidebar();
  }

  Future<void> edit(Map<String, dynamic> row, String action, {bool focusConfirm = false}) async {
    if (action == 'memory') {
      try {
        await connection.setSleeping(row['id'], row['sleeping'] != true);
      } catch (error) {
        if (mounted) notice('Не удалось изменить состояние вкладки. $error');
      }
    } else if (action == 'tag') {
      await chooseTag(
        row['title'],
        row['chatTag'] as String? ?? '',
        (tag) => connection.setChatTag(row['id'], tag),
      );
    } else if (action == 'rename') {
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
              autofocus: focusConfirm,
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
      PopupMenuItem(
        value: 'memory',
        child: Text(
          row['sleeping'] == true ? 'Вернуть в память' : 'Выгрузить из памяти',
        ),
      ),
      const PopupMenuItem(value: 'tag', child: Text('Цвет метки')),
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
              leading: const Icon(Icons.memory),
              title: Text(
                row['sleeping'] == true
                    ? 'Вернуть в память'
                    : 'Выгрузить из памяти',
              ),
              enabled: connection.connected,
              onTap: () => Navigator.pop(ctx, 'memory'),
            ),
            ListTile(
              leading: const Icon(Icons.circle_outlined),
              title: const Text('Цвет метки'),
              enabled: connection.connected,
              onTap: () => Navigator.pop(ctx, 'tag'),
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

  Future<void> desktopTabMenu(Map<String, dynamic> row, Offset position) async {
    final overlay = Overlay.of(context).context.findRenderObject() as RenderBox;
    final action = await showMenu<String>(context: context,
      position: RelativeRect.fromRect(position & const Size(1, 1), Offset.zero & overlay.size),
      items: [
        PopupMenuItem(enabled: false, child: Text('${row['title']}', maxLines: 1, overflow: TextOverflow.ellipsis)),
        PopupMenuItem(value: 'memory', child: Text(row['sleeping'] == true ? 'Вернуть в память' : 'Выгрузить из памяти')),
        const PopupMenuItem(value: 'tag', child: Text('Цвет метки')),
        const PopupMenuItem(value: 'rename', child: Text('Переименовать')),
        const PopupMenuItem(value: 'close', child: Text('Закрыть вкладку')),
      ]);
    if (action != null && mounted) await edit(row, action);
  }

  Future<void> chooseTag(
    String title,
    String currentTag,
    Future<void> Function(String) setTag,
  ) async {
    final selected = await showDialog<String>(
      context: context,
      builder: (context) => SimpleDialog(
        title: Text(title, maxLines: 2, overflow: TextOverflow.ellipsis),
        children: [
          for (final id in [...tagColors.keys, ''])
            ListTile(
              dense: true,
              minTileHeight: 40,
              leading: Icon(
                id.isEmpty ? Icons.circle_outlined : Icons.circle,
                color: tagColors[id]?.$2,
                size: 12,
              ),
              title: Text(tagColors[id]?.$1 ?? 'Без метки'),
              trailing: id == currentTag ? const Icon(Icons.check) : null,
              onTap: () => Navigator.pop(context, id),
            ),
        ],
      ),
    );
    if (!mounted || selected == null || selected == currentTag) return;
    try {
      await setTag(selected);
    } catch (error) {
      if (mounted) notice('Не удалось изменить метку. $error');
    }
  }

  Widget drawerProject(
    String group,
    List<Map<String, dynamic>> rows,
    Map<String, List<Map<String, dynamic>>> groups,
  ) {
    final active = rows.any((row) => row['active'] == true);
    final expanded = !collapsed.contains(group);
    final path = '${rows.first['path']}';
    final tagId = rows.first['tag'] as String? ?? '';
    final tag = tagColors[tagId];
    final canTag = connection.connected && rows.first['canTag'] == true;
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
                title: Row(
                  children: [
                    if (tag != null) ...[
                      Icon(
                        Icons.circle,
                        color: tag.$2,
                        size: 9,
                        semanticLabel: tag.$1,
                      ),
                      const SizedBox(width: 6),
                    ],
                    Flexible(
                      child: Text(
                        group,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 13,
                          color: headerColor,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                  ],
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
                onLongPress: canTag
                    ? () => chooseTag(
                        group,
                        tagId,
                        (tag) => connection.setProjectTag(group, tag),
                      )
                    : null,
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

  Widget drawerSession(Map<String, dynamic> row, double indent, {bool showProject = false}) {
    final tag = tagColors[row['chatTag']];
    return Padding(
      key: row['active'] == true ? activeDrawerRow : null,
      padding: EdgeInsetsDirectional.fromSTEB(48 + indent, 0, 8, 2),
      child: GestureDetector(
        onSecondaryTapDown: defaultTargetPlatform == TargetPlatform.linux
            ? (details) => desktopTabMenu(row, details.globalPosition) : null,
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
          minLeadingWidth: 9,
          horizontalTitleGap: 6,
          leading: tag == null
              ? null
              : Icon(
                  Icons.circle,
                  color: tag.$2,
                  size: 9,
                  semanticLabel: tag.$1,
                ),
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
          subtitle: showProject ? Text(
            '${row['group']}', maxLines: 1, overflow: TextOverflow.ellipsis,
            style: const TextStyle(fontSize: 11, color: Colors.white54),
          ) : null,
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
      ),
    );
  }

  Widget drawer() {
    final chronological = activityGroups(connection.windows.where(
      (row) => '${row['title']} ${row['group']}'.toLowerCase().contains(query),
    ).toList());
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
                  const SizedBox(width: 4),
                  const Text(
                    'SLON',
                    style: TextStyle(fontSize: 19, letterSpacing: 3),
                  ),
                  const Spacer(),
                  ToggleButtons(
                    isSelected: [!groupByActivity, groupByActivity],
                    onPressed: (index) => setGrouping(index == 1),
                    constraints: const BoxConstraints(minWidth: 34, minHeight: 32),
                    borderRadius: BorderRadius.circular(8),
                    borderColor: Colors.white24,
                    selectedBorderColor: Colors.white24,
                    fillColor: green.withValues(alpha: .18),
                    color: Colors.white54,
                    selectedColor: green,
                    children: [
                      Tooltip(message: 'По проектам', child: Icon(groupByActivity ? Icons.folder_outlined : Icons.folder, size: 19)),
                      Tooltip(message: 'По активности', child: Icon(groupByActivity ? Icons.access_time_filled : Icons.access_time, size: 19)),
                    ],
                  ),
                  const SizedBox(width: 4),
                  IconButton(
                    visualDensity: VisualDensity.compact,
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
              child: SingleChildScrollView(
                child: Column(
                  children: [
                    if (groupByActivity)
                      for (final entry in chronological.entries) ...[
                        Padding(
                          padding: const EdgeInsets.fromLTRB(18, 14, 18, 6),
                          child: Align(alignment: Alignment.centerLeft,
                            child: Semantics(header: true, child: Text(entry.key,
                              style: const TextStyle(fontWeight: FontWeight.w700))),
                          ),
                        ),
                        for (final row in entry.value)
                          drawerSession(row, -32, showProject: true),
                      ],
                    if (!groupByActivity) for (final group in names)
                      if (groups[group]!.any(
                        (r) => '${r['title']} $group'.toLowerCase().contains(
                          query,
                        ),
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
            ),
            const Divider(height: 1),
            ListTile(
              leading: const Icon(Icons.settings_outlined),
              title: Text(connection is LocalConnection ? 'Настройки' : 'Подключить компьютер'),
              onTap: settings,
            ),
          ],
        ),
      ),
    );
  }

  File get desktopPreferences => File('${Platform.environment['HOME']}/.config/slon/desktop.json');
  Future<void> saveDesktopPreferences() async {
    await desktopPreferences.parent.create(recursive: true);
    await desktopPreferences.writeAsString(jsonEncode({'fontSize': fontSize, 'sidebar': desktopSidebar}));
  }
  Future<void> desktopSettings() async {
    await showDialog<void>(context: context, builder: (context) => StatefulBuilder(
      builder: (context, update) => AlertDialog(
        title: const Text('Настройки SLON'),
        content: SizedBox(width: 520, child: SingleChildScrollView(child: Column(
          mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text('Этот компьютер', style: TextStyle(fontWeight: FontWeight.bold)),
            const SizedBox(height: 8),
            Text('Локальные сессии · ${connection.connected ? "работают" : "недоступны"}'),
            const SizedBox(height: 16),
            const SizedBox(height: 24),
            Text('Размер шрифта: ${fontSize.round()}'),
            Slider(value: fontSize.clamp(8, 28), min: 8, max: 28, divisions: 20,
              onChanged: (value) { setState(() => fontSize = value); update(() {}); }),
            SwitchListTile(contentPadding: EdgeInsets.zero, title: const Text('Боковая панель'),
              value: desktopSidebar, onChanged: (value) { setState(() => desktopSidebar = value); if (value) revealActiveInSidebar(); update(() {}); }),
            const Divider(),
            const Text('Горячие клавиши', style: TextStyle(fontWeight: FontWeight.bold)),
            const SizedBox(height: 8),
            const Text('Ctrl+Shift+C / Ctrl+Insert - копирование\n'
              'Ctrl+V / Ctrl+Shift+V / Shift+Insert - вставка\n'
              'Ctrl+Tab / Ctrl+Shift+Tab - вкладки\n'
              'Ctrl+Shift+T - новая вкладка\nCtrl+Shift+W - закрыть вкладку\n'
              'Ctrl+Shift+B - боковая панель\nAlt+← / → - история\n'
              'Ctrl+плюс / минус - размер шрифта\nCtrl+0 - сброс размера'),
          ],
        ))),
        actions: [TextButton(onPressed: () async {
          await saveDesktopPreferences();
          if (context.mounted) Navigator.pop(context);
        }, child: const Text('Готово'))],
      ),
    ));
  }

  Future<void> settings() async {
    if (connection is LocalConnection) { await desktopSettings(); return; }
    scaffold.currentState?.closeDrawer();
    final updated = await Navigator.of(context).push<Map<String, dynamic>>(
      MaterialPageRoute(
        builder: (_) => ConnectionSettings(initial: connection.profile),
      ),
    );
    if (updated != null) {
      connection.disconnect();
      await connection.saveProfile(updated);
      if (mounted) await connectTerminal();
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
    if (mounted &&
        (connection.controlling || voice.recording) &&
        !insertingDictation) {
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
    final modifiers = {...quickModifiers, ...extra};
    final direction = historyKeyDirection(key, modifiers);
    if (direction != null) {
      clearModifiers();
      unawaited(navigateHistory(direction));
      return;
    }
    if (!connection.controlling) return;
    terminalIme?.flush();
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

  int? historyKeyDirection(TerminalKey? key, Set<QuickModifier> modifiers) {
    if (modifiers.length != 1 || !modifiers.contains(QuickModifier.alt)) {
      return null;
    }
    return switch (key) {
      TerminalKey.arrowLeft => -1,
      TerminalKey.arrowRight => 1,
      _ => null,
    };
  }

  Future<void> copyDesktop() async {
    final selection = desktopTerminalController.selection;
    if (selection != null) {
      await Clipboard.setData(ClipboardData(text: connection.terminal.buffer.getText(selection)));
    }
  }

  Future<void> desktopContextMenu(Offset position) async {
    final action = await showMenu<String>(context: context,
      position: RelativeRect.fromRect(position & Size.zero, Offset.zero & MediaQuery.sizeOf(context)),
      items: [
        PopupMenuItem(value: 'copy', enabled: desktopTerminalController.selection != null,
          child: const Text('Копировать    Ctrl+Shift+C')),
        const PopupMenuItem(value: 'paste', child: Text('Вставить    Ctrl+Shift+V')),
      ]);
    if (action == 'copy') await copyDesktop();
    if (action == 'paste') await pasteDesktop();
    terminalFocus.requestFocus();
  }

  static const desktopChannel = MethodChannel('slon/desktop');
  bool pastingDesktop = false;
  Future<void> pasteDesktop() async {
    if (pastingDesktop || !connection.controlling) return;
    pastingDesktop = true;
    final target = connection.current?['id'];
    try {
      final image = await desktopChannel.invokeMethod<bool>('clipboardHasImage') ?? false;
      if (!connection.controlling || connection.current?['id'] != target) return;
      if (image) {
        // The local terminal program reads the original desktop clipboard.
        connection.key('\x16');
      } else {
        final text = await Clipboard.getData(Clipboard.kTextPlain);
        if (connection.controlling && connection.current?['id'] == target && text?.text != null) {
          connection.terminal.paste(text!.text!);
        }
      }
    } catch (error) {
      if (mounted) notice('Не удалось вставить из буфера: $error');
    } finally {
      pastingDesktop = false;
    }
  }

  KeyEventResult terminalKeyEvent(FocusNode node, KeyEvent event) {
    if (terminalIme?.isComposing == true) {
      return KeyEventResult.skipRemainingHandlers;
    }
    if (event is! KeyDownEvent && event is! KeyRepeatEvent) {
      return KeyEventResult.ignored;
    }
    final keyboard = HardwareKeyboard.instance;
    if (Platform.isLinux && connection.controlling) {
      final ctrl = keyboard.isControlPressed;
      final shift = keyboard.isShiftPressed;
      final alt = keyboard.isAltPressed;
      final physical = event.physicalKey;
      if ((ctrl && shift && physical == PhysicalKeyboardKey.keyC) ||
          (ctrl && event.logicalKey == LogicalKeyboardKey.insert)) {
        if (event is KeyDownEvent) unawaited(copyDesktop());
        return KeyEventResult.handled;
      }
      if (!alt && ((ctrl && physical == PhysicalKeyboardKey.keyV) ||
          (shift && event.logicalKey == LogicalKeyboardKey.insert))) {
        if (event is KeyDownEvent) unawaited(pasteDesktop());
        return KeyEventResult.handled;
      }
    }
    final extra = {
      if (keyboard.isControlPressed) QuickModifier.ctrl,
      if (keyboard.isAltPressed) QuickModifier.alt,
      if (keyboard.isShiftPressed) QuickModifier.shift,
    };
    final key = _hardwareKeys[event.logicalKey];
    if (!keyboard.isMetaPressed &&
        historyKeyDirection(key, {...quickModifiers, ...extra}) != null) {
      if (event is KeyDownEvent) quickKey(key!, extra: extra);
      return KeyEventResult.handled;
    }
    if (event is! KeyDownEvent || !connection.controlling) {
      return KeyEventResult.ignored;
    }
    if (keyboard.isControlPressed &&
        event.logicalKey == LogicalKeyboardKey.keyV) {
      clearModifiers();
      attachImage(clipboard: true);
      return KeyEventResult.handled;
    }
    if (quickModifiers.isEmpty) return KeyEventResult.ignored;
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

  VoidCallback? get submitTerminal => voice.busy || insertingDictation
      ? null
      : () => quickKey(TerminalKey.enter);

  Widget terminalControls(String? tabId) => Column(
    mainAxisSize: MainAxisSize.min,
    children: [
      QuickKeys(
        modifiers: quickModifiers,
        onModifier: toggleModifier,
        onKey: quickKey,
        onEnter: submitTerminal,
        onText: (text) {
          final preferEnglish = quickModifiers.isEmpty;
          quickText(text);
          if (text == '/') openTerminalKeyboard(preferEnglish: preferEnglish);
        },
        onControl: (text) => quickText(text, control: true),
        onCommand: (command) {
          if (!connection.controlling || connection.current?['id'] != tabId) {
            return;
          }
          terminalIme?.flush();
          clearModifiers();
          connection.terminal.paste(command);
          openTerminalKeyboard();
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
                if (!voice.recognizing)
                  Text(
                    voice.busy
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
              onPressed: MediaQuery.viewInsetsOf(context).bottom > 0
                  ? closeTerminalKeyboard
                  : openTerminalKeyboard,
              icon: Icon(
                MediaQuery.viewInsetsOf(context).bottom > 0
                    ? Icons.keyboard_hide
                    : Icons.keyboard,
              ),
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
    final desktop = defaultTargetPlatform == TargetPlatform.linux;
    final keyboardVisible = MediaQuery.viewInsetsOf(context).bottom > 0;
    if (terminalIme?.isComposing == true) {
      // TerminalView resets its composition overlay when it rebuilds.
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) {
          terminalView.currentState?.renderTerminal.composingText =
              terminalIme?.composingText;
        }
      });
    }
    final workspace = Scaffold(
      key: scaffold,
      drawer: desktop || !connection.connected ? null : drawer(),
      onDrawerChanged: drawerChanged,
      resizeToAvoidBottomInset: true,
      appBar: AppBar(
        toolbarHeight: desktop ? 44 : null,
        leading: desktop ? IconButton(
          tooltip: 'Боковая панель',
          icon: const Icon(Icons.menu),
          onPressed: connection.connected
              ? toggleDesktopSidebar
              : null,
        ) : null,
        title: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onPanStart: desktop ? (_) => desktopChannel.invokeMethod<void>('drag') : null,
          onDoubleTap: desktop ? () => desktopChannel.invokeMethod<void>('maximize') : null,
          child: Column(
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
        ),
        actions: [
          if (connection.connected) ...[
            IconButton(
              tooltip: 'Назад по сессиям',
              onPressed: !historyNavigating && connection.canNavigateHistory(-1)
                  ? () => navigateHistory(-1)
                  : null,
              icon: const Icon(Icons.arrow_back),
            ),
            IconButton(
              tooltip: 'Вперёд по сессиям',
              onPressed: !historyNavigating && connection.canNavigateHistory(1)
                  ? () => navigateHistory(1)
                  : null,
              icon: const Icon(Icons.arrow_forward),
            ),
          ],
          if (connection.connected)
            IconButton(
              tooltip: 'Новая вкладка',
              onPressed: () => act('new'),
              icon: const Icon(Icons.add),
            ),
          if (connection.connected && active != null) menu(active),
          if (desktop) ...[
            IconButton(tooltip: 'Свернуть окно', icon: const Icon(Icons.remove),
              onPressed: () => desktopChannel.invokeMethod<void>('minimize')),
            IconButton(tooltip: 'Развернуть окно', icon: const Icon(Icons.crop_square),
              onPressed: () => desktopChannel.invokeMethod<void>('maximize')),
            IconButton(tooltip: 'Закрыть окно', icon: const Icon(Icons.close),
              onPressed: () => desktopChannel.invokeMethod<void>('close')),
          ],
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
                            controller: desktop ? desktopTerminalController : null,
                            onSecondaryTapUp: desktop ? (details, _) => desktopContextMenu(details.globalPosition) : null,
                            focusNode: terminalFocus,
                            scrollController: terminalScroll,
                            keyboardType: TextInputType.text,
                            onKeyEvent: terminalKeyEvent,
                            hardwareKeyboardOnly: desktop || terminalIme != null,
                            readOnly: !connection.controlling,
                            textStyle: TerminalStyle(
                              fontSize: fontSize,
                              fontFamily: desktop ? 'Adwaita Mono' : 'monospace',
                              fontFamilyFallback: const ['Liberation Mono', 'monospace'],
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
              if (connection.controlling && !desktop)
                ConstrainedBox(
                  constraints: BoxConstraints(
                    maxHeight: (space.maxHeight - 40).clamp(0, space.maxHeight),
                  ),
                  child: SingleChildScrollView(
                    child: terminalControls(active?['id'] as String?),
                  ),
                ),
              if (!connection.controlling &&
                  (voice.busy || voice.hasPendingAudio))
                Padding(
                  padding: const EdgeInsets.all(12),
                  child: Row(
                    children: [
                      Expanded(
                        child: Text(
                          voice.recording
                              ? 'Запись продолжается без соединения'
                              : voice.hasPendingAudio
                              ? 'Запись сохранена. Подключись и нажми кнопку диктовки для распознавания.'
                              : 'Обработка записи…',
                        ),
                      ),
                      if (voice.recording)
                        IconButton.filledTonal(
                          tooltip: 'Остановить диктовку',
                          onPressed: toggleDictation,
                          icon: const Icon(Icons.stop_rounded),
                        ),
                    ],
                  ),
                ),
            ],
          ),
        ),
      ),
    );
    return PopScope<void>(
      canPop: !keyboardVisible,
      onPopInvokedWithResult: (didPop, _) {
        if (didPop || !keyboardVisible) return;
        closeTerminalKeyboard();
        FocusManager.instance.primaryFocus?.unfocus();
      },
      child: desktop ? Row(children: [
        if (desktopSidebar && connection.connected)
          SizedBox(width: 310, child: drawer()),
        if (desktopSidebar && connection.connected)
          const VerticalDivider(width: 1),
        Expanded(child: workspace),
      ]) : workspace,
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
