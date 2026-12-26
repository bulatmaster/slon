import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/main.dart';
import 'package:slon/connection.dart';
import 'package:slon/quick_keys.dart';
import 'package:slon/terminal_ime.dart';
import 'package:xterm/xterm.dart';

class ConnectedTerminal extends SlonConnection {
  ConnectedTerminal() {
    connected = true;
    controlling = true;
  }
  @override
  Future<void> load() async {}
}

class TaggedProjectsConnection extends ConnectedTerminal {
  TaggedProjectsConnection() {
    profile = {};
    windows = [
      {
        'id': '@1',
        'title': 'Test agent',
        'group': 'Tagged project',
        'path': '/test',
        'active': true,
        'tag': 'blue',
        'canTag': true,
      },
    ];
  }

  @override
  Future<void> setProjectTag(String group, String tag) async {
    windows.singleWhere((row) => row['group'] == group)['tag'] = tag;
    emit();
  }

  @override
  Future<void> setChatTag(String id, String tag) async {
    windows.singleWhere((row) => row['id'] == id)['chatTag'] = tag;
    emit();
  }
}

class ToolbarTerminal extends ConnectedTerminal {
  ToolbarTerminal() {
    terminal.onOutput = output.add;
  }
  final output = <String>[];
  final dictationPastes = <(String, String)>[];

  @override
  void key(String value) => output.add(value);

  @override
  Future<void> pasteDictation(String text, String id) async {
    dictationPastes.add((text, id));
  }
}

void main() {
  testWidgets('Back dismisses the terminal keyboard before leaving SLON', (
    tester,
  ) async {
    final messenger = tester.binding.defaultBinaryMessenger;
    var exitRequests = 0;
    messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
      if (call.method == 'SystemNavigator.pop') exitRequests++;
      return null;
    });
    addTearDown(
      () => messenger.setMockMethodCallHandler(SystemChannels.platform, null),
    );
    addTearDown(tester.view.resetViewInsets);

    final connection = ConnectedTerminal();
    await tester.pumpWidget(
      MaterialApp(home: Workspace(connection: connection)),
    );
    final keyboard = find.byTooltip('Открыть клавиатуру');
    await tester.tap(keyboard);
    await tester.pumpAndSettle();
    expect(tester.testTextInput.isVisible, isTrue);

    tester.view.viewInsets = const FakeViewPadding(bottom: 240);
    await tester.pumpAndSettle();
    await tester.binding.handlePopRoute();
    await tester.pumpAndSettle();
    expect(tester.testTextInput.isVisible, isFalse);
    expect(exitRequests, 0);
    expect(connection.controlling, isTrue);
    expect(keyboard, findsOneWidget);

    tester.view.resetViewInsets();
    await tester.pumpAndSettle();
    await tester.tap(keyboard);
    await tester.pumpAndSettle();
    expect(tester.testTextInput.isVisible, isTrue);

    tester.view.viewInsets = const FakeViewPadding(bottom: 240);
    await tester.pumpAndSettle();
    await tester.binding.handlePopRoute();
    tester.view.resetViewInsets();
    await tester.pumpAndSettle();
    await tester.binding.handlePopRoute();
    await tester.pumpAndSettle();
    expect(exitRequests, 1);

    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Minimizing keeps terminal control, detaching releases it', (
    tester,
  ) async {
    final connection = ConnectedTerminal();
    await tester.pumpWidget(
      MaterialApp(home: Workspace(connection: connection)),
    );
    await tester.pump();
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    expect(connection.connected, isTrue);
    expect(connection.controlling, isTrue);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pump();
    expect(connection.controlling, isTrue);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.detached);
    expect(connection.connected, isFalse);
    expect(connection.controlling, isFalse);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets(
    'Terminal autocorrect follows layout and commits one corrected word',
    (tester) async {
      const platform = MethodChannel('slon/platform');
      final messenger = tester.binding.defaultBinaryMessenger;
      var russian = false;
      messenger.setMockMethodCallHandler(platform, (call) async => russian);
      final output = <String>[];
      final terminal = Terminal()..onOutput = output.add;
      final ime = TerminalIme(
        terminal: terminal,
        onComposing: (_) {},
        scrollToBottom: () {},
        isKeyboardVisible: () => true,
      );
      try {
        await ime.show();
        expect(tester.testTextInput.setClientArgs?['autocorrect'], false);
        expect(tester.testTextInput.setClientArgs?['enableSuggestions'], false);
        tester.testTextInput.updateEditingValue(
          const TextEditingValue(text: '  git'),
        );
        await tester.pump();
        expect(output, ['git']);

        russian = true;
        await tester.pump(const Duration(milliseconds: 350));
        expect(tester.testTextInput.setClientArgs?['autocorrect'], true);
        expect(tester.testTextInput.setClientArgs?['enableSuggestions'], true);
        tester.testTextInput.updateEditingValue(
          const TextEditingValue(
            text: '  првиет',
            selection: TextSelection.collapsed(offset: 8),
            composing: TextRange(start: 2, end: 8),
          ),
        );
        await tester.pump();
        expect(output, ['git']);

        russian = false;
        await tester.pump(const Duration(milliseconds: 350));
        expect(tester.testTextInput.setClientArgs?['autocorrect'], true);
        tester.testTextInput.updateEditingValue(
          const TextEditingValue(text: '  привет '),
        );
        await tester.pump();
        expect(output, ['git', 'привет ']);
        await tester.pump(const Duration(milliseconds: 350));
        expect(tester.testTextInput.setClientArgs?['autocorrect'], false);
      } finally {
        ime.close();
        messenger.setMockMethodCallHandler(platform, null);
      }
    },
  );

  testWidgets('Cyrillic keystrokes without composing ranges keep one word', (
    tester,
  ) async {
    const platform = MethodChannel('slon/platform');
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(platform, (call) async => false);
    final output = <String>[];
    final terminal = Terminal()..onOutput = output.add;
    final ime = TerminalIme(
      terminal: terminal,
      onComposing: (_) {},
      scrollToBottom: () {},
      isKeyboardVisible: () => true,
    );
    try {
      await ime.show();
      for (final word in ['п', 'пр', 'прв', 'првиет']) {
        tester.testTextInput.updateEditingValue(
          TextEditingValue(
            text: '  $word',
            selection: TextSelection.collapsed(offset: 2 + word.length),
          ),
        );
        await tester.pump(const Duration(milliseconds: 350));
        expect(output, isEmpty);
        expect(ime.currentTextEditingValue.text, '  $word');
      }
      expect(tester.testTextInput.setClientArgs?['autocorrect'], true);
      tester.testTextInput.updateEditingValue(
        const TextEditingValue(text: '  привет '),
      );
      await tester.pump(const Duration(milliseconds: 350));
      expect(output, ['привет ']);
      expect(tester.testTextInput.setClientArgs?['autocorrect'], true);
      tester.testTextInput.updateEditingValue(
        const TextEditingValue(text: '  git'),
      );
      await tester.pump();
      expect(output, ['привет ', 'git']);
      expect(tester.testTextInput.setClientArgs?['autocorrect'], false);
    } finally {
      ime.close();
      messenger.setMockMethodCallHandler(platform, null);
    }
  });

  testWidgets('Losing terminal control hides sidebar and offers takeover', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(360, 700);
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final connection = ConnectedTerminal();
    connection.profile = {};
    connection.windows = [
      {
        'id': '@1',
        'title': 'Test agent',
        'group': 'Test project',
        'path': '/test',
        'active': true,
        'bell': false,
        'sleeping': false,
      },
      {
        'id': '@2',
        'title': 'Another agent',
        'group': 'Test project',
        'path': '/test',
        'active': false,
        'bell': true,
        'sleeping': false,
      },
    ];
    await tester.pumpWidget(
      MaterialApp(home: Workspace(connection: connection)),
    );
    await tester.pump();
    await tester.tap(find.byIcon(Icons.menu));
    await tester.pumpAndSettle();
    expect(find.text('Test agent'), findsWidgets);
    expect(find.byType(Drawer), findsOneWidget);
    final rowTitle = find.descendant(
      of: find.byType(Drawer),
      matching: find.text('Test agent'),
    );
    final row = find.ancestor(of: rowTitle, matching: find.byType(ListTile));
    expect(tester.getSize(row).height, lessThanOrEqualTo(40));
    expect(tester.widget<Text>(rowTitle).maxLines, 1);
    final group = find.descendant(
      of: find.byType(Drawer),
      matching: find.text('Test project'),
    );
    final ringTitle = find.text('Another agent');
    final bell = find.byIcon(Icons.notifications_active);
    expect(find.byIcon(Icons.folder_open_outlined), findsOneWidget);
    expect(
      tester.getTopLeft(rowTitle).dx - tester.getTopLeft(group).dx,
      greaterThanOrEqualTo(12),
    );
    expect(tester.getTopLeft(ringTitle).dx, tester.getTopLeft(rowTitle).dx);
    expect(
      tester.getTopLeft(bell).dx,
      greaterThan(tester.getTopRight(ringTitle).dx),
    );
    await tester.tap(group);
    await tester.pumpAndSettle();
    expect(rowTitle, findsOneWidget);
    await tester.tap(find.byIcon(Icons.expand_more));
    await tester.pumpAndSettle();
    expect(rowTitle, findsNothing);
    expect(find.byIcon(Icons.folder_outlined), findsOneWidget);
    await tester.tap(find.byIcon(Icons.chevron_right));
    await tester.pumpAndSettle();
    expect(rowTitle, findsOneWidget);
    connection.controlling = false;
    connection.emit();
    await tester.pumpAndSettle();
    expect(find.text('Вернуть управление'), findsOneWidget);
    expect(find.text('Управление на другом устройстве'), findsOneWidget);
    expect(find.byTooltip('Открыть клавиатуру'), findsNothing);
    expect(find.byType(Drawer), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Project tags can change while this device has control', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(360, 700);
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final connection = TaggedProjectsConnection();
    await tester.pumpWidget(
      MaterialApp(home: Workspace(connection: connection)),
    );
    await tester.pump();
    await tester.tap(find.byIcon(Icons.menu));
    await tester.pumpAndSettle();
    final drawer = find.byType(Drawer);
    final project = find.descendant(
      of: drawer,
      matching: find.text('Tagged project'),
    );
    final dot = find.descendant(
      of: drawer,
      matching: find.byIcon(Icons.circle),
    );
    expect(tester.widget<Icon>(dot).color, const Color(0xff0a84ff));
    await tester.longPress(project);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Фиолетовый'));
    await tester.pumpAndSettle();
    expect(tester.widget<Icon>(dot).color, const Color(0xffbf5af2));
    expect(connection.controlling, isTrue);
    await tester.longPress(project);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Без метки'));
    await tester.pumpAndSettle();
    expect(dot, findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets(
    'Chat menu sets and clears a tag while this device has control',
    (tester) async {
      final connection = TaggedProjectsConnection();
      await tester.pumpWidget(
        MaterialApp(home: Workspace(connection: connection)),
      );
      await tester.pump();
      await tester.tap(find.byIcon(Icons.menu));
      await tester.pumpAndSettle();
      final drawer = find.byType(Drawer);
      final chat = find.descendant(
        of: drawer,
        matching: find.text('Test agent'),
      );
      final dot = find.descendant(
        of: drawer,
        matching: find.byWidgetPredicate(
          (widget) => widget is Icon && widget.semanticLabel == 'Красный',
        ),
      );

      Future<void> setColor(String color) async {
        await tester.longPress(chat);
        await tester.pumpAndSettle();
        await tester.tap(find.text('Цвет метки'));
        await tester.pumpAndSettle();
        await tester.tap(find.text(color));
        await tester.pumpAndSettle();
      }

      await setColor('Красный');
      expect(tester.widget<Icon>(dot).color, const Color(0xffff453a));
      expect(connection.windows.single['tag'], 'blue');
      expect(connection.controlling, isTrue);
      await setColor('Без метки');
      expect(dot, findsNothing);
      await tester.pumpWidget(const SizedBox());
    },
  );

  testWidgets('Keyboard button opens terminal IME; no separate composer', (
    tester,
  ) async {
    final connection = ConnectedTerminal();
    await tester.pumpWidget(
      MaterialApp(home: Workspace(connection: connection)),
    );
    await tester.pump();
    expect(find.byType(TextField), findsNothing);
    await tester.tap(find.byTooltip('Открыть клавиатуру'));
    await tester.pump();
    expect(tester.testTextInput.isVisible, isTrue);
    expect(tester.testTextInput.hasAnyClients, isTrue);
    tester.testTextInput.hide();
    await tester.tap(find.byType(TerminalView));
    await tester.pump(const Duration(milliseconds: 400));
    expect(tester.testTextInput.isVisible, isTrue);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Phone controls fit in two key rows and one action row', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(320, 620);
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final connection = ToolbarTerminal();
    await tester.pumpWidget(
      MaterialApp(home: Workspace(connection: connection)),
    );
    await tester.pump();
    Offset position(String label) => tester.getCenter(find.text(label));
    double y(Finder finder) => tester.getCenter(finder).dy;
    final send = find.byTooltip('Отправить');
    for (final action in [
      'Открыть клавиатуру',
      'Прикрепить изображение',
      'Диктовка на русском',
    ]) {
      expect(y(find.byTooltip(action)), y(send));
    }
    expect(position('Esc').dy, position('Enter').dy);
    expect(position('Esc').dx, lessThan(position('Tab').dx));
    expect(position('Команды').dx, lessThan(position('Enter').dx));
    expect(position('Ctrl').dy, greaterThan(position('Esc').dy));
    expect(position('Ctrl').dx, lessThan(position('Shift').dx));
    expect(position('Ctrl').dy, position('←').dy);
    expect(position('↓').dy, position('←').dy);
    expect(position('→').dy, position('←').dy);
    expect(position('←').dx, lessThan(position('↓').dx));
    expect(position('→').dx, greaterThan(position('↓').dx));
    expect(position('↑').dx, position('↓').dx);
    expect(position('↑').dy, lessThan(position('↓').dy));
    expect(position('←').dy, lessThan(y(send)));

    Future<void> tap(String label) async {
      await tester.tap(find.text(label));
      await tester.pump();
    }

    await tap('Ctrl');
    await tap('←');
    await tap('Alt');
    await tap('→');
    await tap('Shift');
    await tap('/');
    await tap('/');
    await tap('Enter');
    await tap('Shift');
    await tap('Enter');
    expect(connection.output, [
      '\x1b[1;5D',
      '?',
      '/',
      '\r',
      '\x1b[13;2u',
    ]);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Dictation paste adds one trailing space without Enter', (
    tester,
  ) async {
    FlutterSecureStorage.setMockInitialValues({
      'composer-draft': 'Продолжение фразы  ',
    });
    addTearDown(() => FlutterSecureStorage.setMockInitialValues({}));
    final connection = ToolbarTerminal()
      ..windows = [
        {'id': '@1', 'title': 'Terminal', 'group': 'Project', 'active': true},
      ];
    await tester.pumpWidget(
      MaterialApp(home: Workspace(connection: connection)),
    );
    final insert = find.text('Вставить в терминал');
    await tester.pumpAndSettle();
    await tester.tap(insert);
    await tester.pumpAndSettle();
    expect(connection.dictationPastes, [('Продолжение фразы ', '@1')]);
    expect(connection.output, isEmpty);
    expect(insert, findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Slash opens the keyboard and types slash in the terminal', (
    tester,
  ) async {
    final connection = ToolbarTerminal();
    await tester.pumpWidget(
      MaterialApp(home: Workspace(connection: connection)),
    );
    await tester.pump();
    expect(tester.testTextInput.isVisible, isFalse);
    await tester.tap(find.text('/'));
    await tester.pumpAndSettle();
    expect(tester.testTextInput.isVisible, isTrue);
    tester.testTextInput.enterText('status');
    await tester.pump();
    expect(connection.output, ['/', 'status']);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Choosing a command opens the keyboard and waits for Enter', (
    tester,
  ) async {
    final connection = ToolbarTerminal();
    await tester.pumpWidget(
      MaterialApp(home: Workspace(connection: connection)),
    );
    await tester.pump();
    connection.terminal.write('\x1b[?2004h');
    expect(tester.testTextInput.isVisible, isFalse);
    await tester.tap(find.text('Команды'));
    await tester.pumpAndSettle();
    expect(tester.testTextInput.isVisible, isFalse);
    await tester.tap(find.text('/compact'));
    await tester.pumpAndSettle();
    const paste = '\x1b[200~/compact\x1b[201~';
    expect(connection.output, [paste]);
    expect(tester.testTextInput.isVisible, isTrue);
    await tester.tap(find.byTooltip('Отправить'));
    await tester.pump();
    expect(connection.output, [paste, '\r']);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Terminal can request English and return to the current layout', (
    tester,
  ) async {
    const platform = MethodChannel('slon/platform');
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(platform, (_) async => true);
    final ime = TerminalIme(
      terminal: Terminal(),
      onComposing: (_) {},
      scrollToBottom: () {},
      isKeyboardVisible: () => tester.testTextInput.isVisible,
    );
    try {
      await ime.show();
      expect(tester.testTextInput.setClientArgs?['hintLocales'], isEmpty);
      expect(tester.testTextInput.setClientArgs?['autocorrect'], isTrue);

      await ime.show(preferEnglish: true);
      await tester.pump(const Duration(milliseconds: 350));
      expect(tester.testTextInput.setClientArgs?['hintLocales'], ['en-US']);
      expect(tester.testTextInput.setClientArgs?['autocorrect'], isFalse);
      expect(tester.testTextInput.isVisible, isTrue);

      // The user can still choose a Cyrillic layout for this input.
      tester.testTextInput.updateEditingValue(
        const TextEditingValue(text: '  привет'),
      );
      await tester.pump();
      expect(ime.composingText, 'привет');
      expect(tester.testTextInput.setClientArgs?['hintLocales'], isEmpty);
      expect(tester.testTextInput.setClientArgs?['autocorrect'], isTrue);

      ime.flush();
      await ime.show(preferEnglish: true);
      ime.close();
      await ime.show();
      expect(tester.testTextInput.setClientArgs?['hintLocales'], isEmpty);
      expect(tester.testTextInput.setClientArgs?['autocorrect'], isTrue);
    } finally {
      ime.close();
      messenger.setMockMethodCallHandler(platform, null);
    }
  });

  testWidgets('An armed Ctrl consumes a Cyrillic IME key as a shortcut', (
    tester,
  ) async {
    const platform = MethodChannel('slon/platform');
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(platform, (_) async => true);
    final output = <String>[];
    final terminal = Terminal()..onOutput = output.add;
    var pendingCtrl = true;
    final ime = TerminalIme(
      terminal: terminal,
      onComposing: (_) {},
      scrollToBottom: () {},
      isKeyboardVisible: () => true,
      onShortcutText: (text) {
        if (!pendingCtrl) return false;
        pendingCtrl = false;
        terminal.textInput(modifiedText(text, {QuickModifier.ctrl}));
        return true;
      },
    );
    try {
      await ime.show();
      tester.testTextInput.updateEditingValue(
        const TextEditingValue(text: '  с'),
      );
      await tester.pump();
      expect(output, ['\x03']);
      expect(ime.composingText, isNull);
      tester.testTextInput.updateEditingValue(
        const TextEditingValue(text: '  c'),
      );
      await tester.pump();
      expect(output, ['\x03', 'c']);
    } finally {
      ime.close();
      messenger.setMockMethodCallHandler(platform, null);
    }
  });
}
