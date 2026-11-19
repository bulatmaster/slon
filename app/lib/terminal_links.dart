import 'package:xterm/xterm.dart';

/// Match only explicit HTTP(S) URLs, including soft-wrapped terminal rows.
Uri? terminalLinkAt(Terminal terminal, CellOffset at) {
  final lines = terminal.buffer.lines;
  if (at.y < 0 || at.y >= lines.length) return null;
  var first = at.y, last = at.y;
  while (first > 0 && lines[first].isWrapped) {
    first--;
  }
  while (last + 1 < lines.length && lines[last + 1].isWrapped) {
    last++;
  }
  final text = StringBuffer();
  var hit = -1;
  for (var y = first; y <= last; y++) {
    final line = lines[y];
    for (var x = 0; x < terminal.viewWidth; x++) {
      if (y == at.y && x == at.x) hit = text.length;
      final code = line.getCodePoint(x);
      if (code != 0) {
        text.writeCharCode(code);
      } else if (line.getWidth(x) != 0) {
        text.write(' ');
      }
    }
  }
  for (final match in RegExp(
    r'''https?://[^\s<>"']+''',
  ).allMatches(text.toString())) {
    final value = match.group(0)!.replaceFirst(RegExp(r'[.,;!\)\]\}]+$'), '');
    if (hit >= match.start && hit < match.start + value.length) {
      final uri = Uri.tryParse(value);
      if (uri != null && uri.host.isNotEmpty) return uri;
    }
  }
  return null;
}
