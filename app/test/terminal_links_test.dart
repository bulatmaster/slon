import 'package:flutter_test/flutter_test.dart';
import 'package:slon/terminal_links.dart';
import 'package:xterm/xterm.dart';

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
}
