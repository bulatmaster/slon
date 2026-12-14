import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:xterm/xterm.dart';

void main() {
  testWidgets('mouse drag reaches application with SGR coordinates', (tester) async {
    final terminal = Terminal();
    final output = <String>[];
    terminal.onOutput = output.add;
    terminal.write('\x1b[?1002h\x1b[?1006h');
    await tester.pumpWidget(MaterialApp(home: SizedBox(width: 600, height: 300,
      child: TerminalView(terminal, hardwareKeyboardOnly: true))));
    await tester.pump();
    final origin = tester.getTopLeft(find.byType(TerminalView)) + const Offset(30, 30);
    final pointer = await tester.createGesture(kind: PointerDeviceKind.mouse);
    await pointer.addPointer(location: origin);
    await pointer.down(origin);
    await pointer.moveBy(const Offset(100, 25));
    await tester.pump();
    await pointer.moveBy(const Offset(40, 0));
    await tester.pump();
    await pointer.up();
    expect(output.any((s) => RegExp(r'^\x1b\[<0;\d+;\d+M$').hasMatch(s)), isTrue);
    expect(output.any((s) => RegExp(r'^\x1b\[<32;\d+;\d+M$').hasMatch(s)), isTrue);
    expect(output.any((s) => RegExp(r'^\x1b\[<0;\d+;\d+m$').hasMatch(s)), isTrue);
    await pointer.removePointer();
  });
}
