import 'package:flutter_test/flutter_test.dart';
import 'dart:io';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';
import 'package:slon/connection.dart';
import 'package:slon/main.dart';
import 'package:slon/local_connection.dart';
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

class ConnectedLocalTerminal extends LocalConnection {
  ConnectedLocalTerminal({super.root}) {
    connected = true;
    controlling = true;
  }
  @override
  Future<void> load() async {}
  @override
  Future<String?> readLegacyGrouping() async => null;
}

class ActivityConnection extends SlonConnection {
  final sent = <String>[];
  final userInput = <String>[];
  ActivityConnection() {
    connected = true;
    controlling = true;
  }
  @override
  void writeTerminalOutput(String value) => sent.add(value);
  @override
  void recordTerminalInput(String value) => userInput.add(value);
}

void main() {
  test('underlined link text can be identified without guessing its destination', () {
    final terminal = Terminal()..resize(100, 24);
    terminal.write('• \x1b[4;38;2;137;180;250mСкачать карточку ООО (PDF)\x1b[0m');
    expect(terminalLinkAt(terminal, const CellOffset(6, 0), allowLocalFiles: true), isNull);
    expect(terminalLinkLabelAt(terminal, const CellOffset(6, 0)), 'Скачать карточку ООО (PDF)');
    expect(terminalLinkLabelAt(terminal, const CellOffset(0, 0)), isNull);
  });
  test('underlined label is reconstructed across terminal rows', () {
    final terminal = Terminal()..resize(20, 24);
    const label = 'Открыть подробный документ PDF';
    terminal.write('\x1b[4m$label\x1b[0m');
    expect(terminalLinkLabelAt(terminal, const CellOffset(5, 0)), label);
    expect(terminalLinkLabelAt(terminal, const CellOffset(5, 1)), label);
  });
  test('underlined label survives tmux redraw across full-width rows', () {
    final terminal = Terminal()..resize(20, 24);
    terminal.write('\x1b[4m12345678901234567890\r\ncontinued\x1b[0m');
    expect(terminalLinkLabelAt(terminal, const CellOffset(5, 0)), '12345678901234567890continued');
    expect(terminalLinkLabelAt(terminal, const CellOffset(5, 1)), '12345678901234567890continued');
  });
  test('Terminal responses and mouse reports do not count as input activity', () {
    final connection = ActivityConnection();
    connection.terminal.write('\x1b[6n\x1b[?1000h');
    connection.terminal.mouseInput(TerminalMouseButton.wheelDown,
        TerminalMouseButtonState.down, const CellOffset(1, 1));
    connection.terminal.scrollKeyInput(TerminalKey.arrowDown);
    expect(connection.sent, hasLength(3));
    expect(connection.userInput, isEmpty);
    connection.terminal.textInput('hello');
    connection.terminal.keyInput(TerminalKey.enter);
    connection.key('x');
    expect(connection.userInput, ['hello', '\r', 'x']);
    expect(connection.sent.length, 6);
  });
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
  test('Find URL redrawn across full-width lines by tmux', () {
    final terminal = Terminal()..resize(20, 24);
    terminal.write('https://example.com/\r\nlong/path');
    for (final cell in [const CellOffset(3, 0), const CellOffset(3, 1)]) {
      expect(terminalLinkAt(terminal, cell).toString(),
          'https://example.com/long/path');
    }
  });

  test('Do not join a URL across a partially filled line', () {
    final terminal = Terminal()..resize(30, 24);
    terminal.write('https://example.com/\r\nother');
    expect(terminalLinkAt(terminal, const CellOffset(3, 0)).toString(),
        'https://example.com/');
    expect(terminalLinkAt(terminal, const CellOffset(3, 1)), isNull);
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

  test('Local desktop can open file links and paths; remote clients cannot', () {
    final terminal = SlonTerminal()..resize(100, 24);
    terminal.write('\x1b]8;;file:///tmp/test%20image.png\x07Изображение\x1b]8;;\x07');
    expect(terminalLinkAt(terminal, const CellOffset(2, 0)), isNull);
    expect(terminalLinkAt(terminal, const CellOffset(2, 0), allowLocalFiles: true).toString(),
        'file:///tmp/test%20image.png');
    terminal.write('\r\nПуть: /home/user/example.png:12');
    expect(terminalLinkAt(terminal, const CellOffset(10, 1), allowLocalFiles: true).toString(),
        'file:///home/user/example.png');
    expect(terminalLinkAt(terminal, const CellOffset(10, 1)), isNull);
  });

  test('Reject remote file hosts and unsafe schemes on the desktop', () {
    for (final destination in ['file://remote.example/etc/passwd', 'javascript:alert(1)', 'file:///tmp/test%00.png']) {
      final terminal = SlonTerminal();
      terminal.write('\x1b]8;;$destination\x07Нажать\x1b]8;;\x07');
      expect(terminalLinkAt(terminal, const CellOffset(0, 0), allowLocalFiles: true), isNull);
    }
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

  testWidgets('Desktop tap sends a local file URI to the OS opener', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    final connection = ConnectedLocalTerminal();
    const channel = MethodChannel('slon/desktop');
    final opened = <String>[];
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'openUrl') opened.add(call.arguments as String);
      return null;
    });
    addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, null));
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
    await tester.pump();
    connection.terminal.write('\x1b[2;4H/tmp/example.png');
    await tester.pump();
    final render = tester.state<TerminalViewState>(find.byType(TerminalView)).renderTerminal;
    final point = render.localToGlobal(render.getOffset(const CellOffset(6, 1)) + render.cellSize.center(Offset.zero));
    await tester.tapAt(point);
    await tester.pump(const Duration(milliseconds: 400));
    expect(opened, ['file:///tmp/example.png']);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Desktop resolves a Codex underlined label before opening it', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    final root = Directory.systemTemp.createTempSync('slon-codex-link-');
    addTearDown(() => root.deleteSync(recursive: true));
    Directory('${root.path}/server').createSync();
    File('${root.path}/server/codex_links.py').writeAsStringSync('''
import json,sys
r=json.loads(sys.stdin.readline())
print(json.dumps({'uri': 'file:///tmp/test.pdf' if r == {'pane':'%1','label':'Скачать PDF'} else None}))
''');
    final connection = ConnectedLocalTerminal(root: root.path)..windows = [
      {'id': '@1', 'pane': '%1', 'title': 'Chat', 'group': 'Project', 'active': true},
    ];
    const channel = MethodChannel('slon/desktop');
    final opened = <String>[];
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'openUrl') opened.add(call.arguments as String);
      return null;
    });
    addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, null));
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
    await tester.pump();
    connection.terminal.write('\x1b[2;4H\x1b[4mСкачать PDF\x1b[0m');
    await tester.pump();
    final render = tester.state<TerminalViewState>(find.byType(TerminalView)).renderTerminal;
    final point = render.localToGlobal(render.getOffset(const CellOffset(6, 1)) + render.cellSize.center(Offset.zero));
    await tester.runAsync(() async {
      await tester.tapAt(point);
      await Future<void>.delayed(const Duration(milliseconds: 300));
    });
    await tester.pump();
    expect(opened, ['file:///tmp/test.pdf']);
    await tester.pumpWidget(const SizedBox());
  });
}
