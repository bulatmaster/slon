import 'package:flutter_test/flutter_test.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';
import 'package:slon/connection.dart';
import 'package:slon/main.dart';
import 'package:slon/terminal_links.dart';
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
  test('Find explicit URL at tap, excluding surrounding punctuation', () {
    final terminal = Terminal()..resize(80, 24);
    terminal.write('Ссылка (https://example.com/path?q=1).');
    expect(
      terminalLinkAt(terminal, const CellOffset(15, 0)).toString(),
      'https://example.com/path?q=1',
    );
    expect(terminalLinkAt(terminal, const CellOffset(2, 0)), isNull);
  });
  test('Find URL across a soft wrap', () {
    final terminal = Terminal()..resize(20, 24);
    terminal.write('https://example.com/long/path');
    expect(
      terminalLinkAt(terminal, const CellOffset(3, 1)).toString(),
      'https://example.com/long/path',
    );
  });
  test('Never open local paths or javascript links', () {
    final terminal = Terminal()..resize(80, 24);
    terminal.write('javascript:alert(1) /home/user/file');
    expect(terminalLinkAt(terminal, const CellOffset(5, 0)), isNull);
  });

  test('Preserve parentheses within a URL', () {
    final terminal = Terminal()..resize(80, 24);
    terminal.write('(https://example.com/path_(test)).');
    expect(
      terminalLinkAt(terminal, const CellOffset(5, 0)).toString(),
      'https://example.com/path_(test)',
    );
  });

  test('OSC 8 links follow styled cells across wraps and reflow', () {
    final terminal = SlonTerminal()..resize(12, 24);
    const url = 'https://example.com/a;b#part';
    terminal.write('\x1b]8;id=1;https://example.com/');
    terminal.write('a;b#part\x1b\\Посмотреть \x1b[0mблок\x1b]8;;\x07!');
    expect(terminalLinkAt(terminal, const CellOffset(0, 1)).toString(), url);
    terminal.resize(80, 24);
    expect(terminalLinkAt(terminal, const CellOffset(12, 0)).toString(), url);
    expect(terminalLinkAt(terminal, const CellOffset(15, 0)), isNull);

    terminal.write('\x1b[H\x1b[2Kзамена');
    expect(terminalLinkAt(terminal, const CellOffset(0, 0)), isNull);
  });

  test('Ignore non-web OSC 8 destinations', () {
    final terminal = SlonTerminal();
    terminal.write('\x1b]8;;file:///etc/passwd\x07Документ\x1b]8;;\x07');
    expect(terminalLinkAt(terminal, const CellOffset(0, 0)), isNull);
  });

  testWidgets('Tap opens a terminal link, drag and long press do not', (
    tester,
  ) async {
    final connection = ConnectedTerminal();
    const platform = MethodChannel('slon/platform');
    final opened = <String>[];
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(platform, (call) async {
      if (call.method == 'openUrl') opened.add(call.arguments as String);
      return null;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(platform, null));
    await tester.pumpWidget(
      MaterialApp(home: Workspace(connection: connection)),
    );
    await tester.pump();
    const url = 'https://example.com/#part';
    connection.terminal.write(
      '\x1b[2;4H\x1b]8;;$url\x07Посмотреть блок\x1b]8;;\x07',
    );
    connection.terminal.write('\x1b[3;4H($url)');
    await tester.pump();

    final finder = find.byType(TerminalView);
    final render = tester.state<TerminalViewState>(finder).renderTerminal;
    Offset center(CellOffset cell) => render.localToGlobal(
      render.getOffset(cell) + render.cellSize.center(Offset.zero),
    );

    final label = center(const CellOffset(5, 1));
    await tester.tapAt(label);
    await tester.pump(const Duration(milliseconds: 400));
    await tester.tapAt(center(const CellOffset(5, 2)));
    await tester.pump(const Duration(milliseconds: 400));
    expect(opened, [url, url]);

    await tester.dragFrom(label, const Offset(0, 30));
    await tester.pumpAndSettle();
    expect(opened, [url, url]);
    const hold = Duration(milliseconds: 700);
    final gesture = await tester.startGesture(label);
    await tester.pump(hold);
    await gesture.up(timeStamp: hold);
    await tester.pumpAndSettle();
    expect(opened, [url, url]);
    await tester.pumpWidget(const SizedBox());
  });
}
