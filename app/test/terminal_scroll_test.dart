import 'package:flutter/foundation.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:xterm/xterm.dart';
import 'package:slon/terminal_links.dart';

void main() {
  testWidgets('mouse-mode scrolling does not count as user input activity', (tester) async {
    final terminal = SlonTerminal();
    final events = <(String, bool)>[];
    terminal.onOutput = (data) => events.add((data, terminal.automaticOutput));
    terminal.write('\x1b[?1049h\x1b[?1000h\x1b[?1006h');
    await tester.pumpWidget(MaterialApp(home: Scaffold(body: TerminalView(terminal))));
    await tester.pump();
    await tester.drag(find.byType(TerminalView), const Offset(0, -180));
    await tester.pumpAndSettle();
    expect(events.where((event) => event.$1.contains('[<65;')), isNotEmpty);
    expect(events.every((event) => event.$2), isTrue);
    events.clear();
    terminal.textInput('x');
    expect(events.single, ('x', false));
  });
  testWidgets('scroll-generated fallback arrows are not user input activity', (tester) async {
    final terminal = SlonTerminal();
    final events = <(String, bool)>[];
    terminal.onOutput = (data) => events.add((data, terminal.automaticOutput));
    terminal.write('\x1b[?1049h');
    await tester.pumpWidget(MaterialApp(home: Scaffold(body: TerminalView(terminal))));
    await tester.pump();
    await tester.drag(find.byType(TerminalView), const Offset(0, -100));
    await tester.pumpAndSettle();
    expect(events, isNotEmpty);
    expect(events.every((event) => event.$2), isTrue);
    events.clear();
    terminal.keyInput(TerminalKey.arrowDown);
    expect(events.single.$2, isFalse);
  });
  testWidgets('iPhone switches scroll handling when a running app enters alternate screen', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    final terminal = Terminal();
    final controller = ScrollController();
    addTearDown(controller.dispose);
    final events = <String>[];
    terminal.onOutput = events.add;
    await tester.pumpWidget(MaterialApp(home: Scaffold(body: TerminalView(terminal, scrollController: controller))));
    await tester.pump();
    terminal.write('\x1b[?1049h\x1b[?1000h\x1b[?1006h');
    await tester.pump();
    final inner = tester.widgetList<Scrollable>(find.byType(Scrollable))
        .singleWhere((scrollable) => scrollable.controller == controller);
    expect(inner.physics, isA<NeverScrollableScrollPhysics>());
    await tester.drag(find.byType(TerminalView), const Offset(0, -180));
    await tester.pumpAndSettle();
    expect(events.where((e) => e.contains('[<65;')), isNotEmpty);
    terminal.write('\x1b[?1049l');
    await tester.pump();
    final restored = tester.widgetList<Scrollable>(find.byType(Scrollable))
        .singleWhere((scrollable) => scrollable.controller == controller);
    expect(restored.physics, isNull);
  });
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
