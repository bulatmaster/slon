import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/main.dart';
import 'package:slon/connection.dart';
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
}
