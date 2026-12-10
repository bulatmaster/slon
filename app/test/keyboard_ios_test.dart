import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:slon/connection.dart';
import 'package:slon/main.dart';
import 'package:slon/terminal_ime.dart';
import 'package:xterm/xterm.dart';

class PhoneConnection extends SlonConnection {
  PhoneConnection() {
    connected = true;
    controlling = true;
  }
  @override
  Future<void> load() async {}
}

void main() {
  testWidgets('IME sends backspace after Latin and Cyrillic text', (
    tester,
  ) async {
    const channel = MethodChannel('slon/platform');
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
      channel,
      (_) async => false,
    );
    addTearDown(
      () => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
        channel,
        null,
      ),
    );
    final output = <String>[];
    final terminal = Terminal()..onOutput = output.add;
    final ime = TerminalIme(
      terminal: terminal,
      onComposing: (_) {},
      scrollToBottom: () {},
      isKeyboardVisible: () => true,
    );
    await ime.show();
    tester.testTextInput.updateEditingValue(
      const TextEditingValue(text: '  a'),
    );
    await tester.pump();
    tester.testTextInput.updateEditingValue(
      const TextEditingValue(
        text: ' ',
        selection: TextSelection.collapsed(offset: 1),
      ),
    );
    await tester.pump();
    expect(output, ['a', '\x7f']);
    tester.testTextInput.updateEditingValue(
      const TextEditingValue(text: '  привет'),
    );
    await tester.pump();
    ime.flush();
    tester.testTextInput.updateEditingValue(
      const TextEditingValue(
        text: ' ',
        selection: TextSelection.collapsed(offset: 1),
      ),
    );
    await tester.pump();
    expect(output, ['a', '\x7f', 'привет', '\x7f']);
    ime.close();
  });
  testWidgets('Keyboard button opens then hides the keyboard', (tester) async {
    final connection = PhoneConnection();
    await tester.pumpWidget(
      MaterialApp(home: Workspace(connection: connection)),
    );
    await tester.tap(find.byTooltip('Открыть клавиатуру'));
    await tester.pumpAndSettle();
    expect(tester.testTextInput.isVisible, isTrue);
    tester.view.viewInsets = const FakeViewPadding(bottom: 240);
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Открыть клавиатуру'));
    await tester.pumpAndSettle();
    expect(tester.testTextInput.isVisible, isFalse);
    tester.view.resetViewInsets();
    await tester.pumpWidget(const SizedBox());
  });
}
