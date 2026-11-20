import 'package:flutter/services.dart';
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

class ToolbarTerminal extends ConnectedTerminal {
  ToolbarTerminal() {
    terminal.onOutput = output.add;
  }
  final output = <String>[];
  @override
  void key(String value) => output.add(value);
}

void main() {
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

  testWidgets('Losing terminal control retains sidebar and takeover action', (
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
    connection.controlling = false;
    connection.emit();
    await tester.pump();
    expect(find.text('Открыть терминал'), findsOneWidget);
    expect(find.textContaining('Управление'), findsNothing);
    expect(find.byTooltip('Открыть клавиатуру'), findsNothing);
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
    expect(rowTitle, findsNothing);
    expect(find.byIcon(Icons.folder_outlined), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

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
    double y(Finder finder) => tester.getCenter(finder).dy;
    final send = find.byTooltip('Отправить');
    for (final action in [
      'Открыть клавиатуру',
      'Прикрепить изображение',
      'Диктовка на русском',
    ]) {
      expect(y(find.byTooltip(action)), y(send));
    }
    expect(y(find.text('Ctrl')), y(find.text('Команды')));
    expect(y(find.text('←')), greaterThan(y(find.text('Ctrl'))));
    expect(y(find.text('←')), lessThan(y(send)));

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
    await tap('Shift');
    await tester.tap(send);
    await tester.pump();
    expect(connection.output, [
      '\x1b[1;5D',
      '\x1b[1;3C',
      '?',
      '/',
      '\x1b[13;2u',
    ]);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Choosing a command inserts it without pressing Enter', (
    tester,
  ) async {
    final connection = ToolbarTerminal();
    await tester.pumpWidget(
      MaterialApp(home: Workspace(connection: connection)),
    );
    await tester.pump();
    connection.terminal.write('\x1b[?2004h');
    await tester.tap(find.text('Команды'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('/compact'));
    await tester.pumpAndSettle();
    const paste = '\x1b[200~/compact\x1b[201~';
    expect(connection.output, [paste]);
    await tester.tap(find.byTooltip('Отправить'));
    await tester.pump();
    expect(connection.output, [paste, '\r']);
    await tester.pumpWidget(const SizedBox());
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
