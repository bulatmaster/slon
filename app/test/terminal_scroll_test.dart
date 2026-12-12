import 'package:flutter/foundation.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:xterm/xterm.dart';

void main() {
  testWidgets('iPhone alternate-screen scroll moves down immediately and after reentry', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    final terminal = Terminal();
    final events = <String>[];
    terminal.onOutput = events.add;
    terminal.write('\x1b[?1049h\x1b[?1000h\x1b[?1006h');
    await tester.pumpWidget(MaterialApp(home: Scaffold(body: TerminalView(terminal))));
    await tester.pump();
    await tester.drag(find.byType(TerminalView), const Offset(0, -180));
    await tester.pumpAndSettle();
    expect(events.where((e) => e.contains('[<65;')), isNotEmpty, reason: 'downward content scrolling must work without scrolling up first');
    terminal.write('\x1b[?1049l');
    await tester.pump();
    terminal.write('\x1b[?1049h');
    await tester.pump();
    events.clear();
    await tester.drag(find.byType(TerminalView), const Offset(0, -100));
    await tester.pumpAndSettle();
    expect(events.where((e) => e.contains('[<65;')), isNotEmpty);
    expect(events.where((e) => e.contains('[<64;')), isEmpty, reason: 'reentering must reset the previous gesture offset');
    events.clear();
    await tester.drag(find.byType(TerminalView), const Offset(0, 100));
    await tester.pumpAndSettle();
    expect(events.where((e) => e.contains('[<64;')), isNotEmpty);
  });
}
