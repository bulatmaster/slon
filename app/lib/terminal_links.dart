import 'package:xterm/xterm.dart';

class SlonTerminal extends Terminal {
  SlonTerminal({super.maxLines});

  // xterm stores eight style flags in a 32-bit word. The unused bits travel
  // with the glyph through scrolling, reflow and redraws.
  static const _linkShift = 8;
  static const _maxLinks = 4096;
  static const _maxLinkId = 0xffffff;
  final _links = <int, Uri>{};
  final _linkIds = <Uri, int>{};
  int _nextLink = 0;
  int _activeLink = 0;

  @override
  void unknownOSC(String ps, List<String> pt) {
    if (ps != '8') {
      super.unknownOSC(ps, pt);
      return;
    }
    final uri = pt.length < 2 ? null : _webUri(pt.skip(1).join(';'));
    _activeLink = uri == null
        ? 0
        : _linkIds.putIfAbsent(uri, () {
            // Never reuse IDs while an old cell can still refer to one.
            if (_nextLink == _maxLinkId) return 0;
            if (_links.length == _maxLinks) {
              _linkIds.remove(_links.remove(_links.keys.first));
            }
            final id = ++_nextLink;
            _links[id] = uri;
            return id;
          });
  }

  @override
  void writeChar(int char) {
    if (_activeLink == 0) {
      super.writeChar(char);
      return;
    }
    final original = cursor.attrs;
    cursor.attrs = original | CellFlags.underline | (_activeLink << _linkShift);
    try {
      super.writeChar(char);
    } finally {
      cursor.attrs = original;
    }
  }

  void endHyperlink() => _activeLink = 0;

  Uri? _hyperlinkAt(BufferLine line, int x) =>
      _links[line.getAttributes(x) >>> _linkShift];
}

Uri? _webUri(String value) {
  if (value.length > 8192 || _invalidUrlChars.hasMatch(value)) return null;
  final uri = Uri.tryParse(value);
  if (uri == null ||
      (uri.scheme != 'https' && uri.scheme != 'http') ||
      uri.host.isEmpty) {
    return null;
  }
  return uri;
}

final _invalidUrlChars = RegExp(r'[\s\x00-\x1f\x7f]');
final _urlPattern = RegExp(r'''https?://[^\s<>"']+''', caseSensitive: false);
final _trailingPunctuation = RegExp(r'[.,;!]+$');

/// Resolve OSC 8 and printed HTTP(S) URLs, including across soft wraps.
Uri? terminalLinkAt(Terminal terminal, CellOffset at) {
  final lines = terminal.buffer.lines;
  if (at.y < 0 ||
      at.y >= lines.length ||
      at.x < 0 ||
      at.x >= lines[at.y].length) {
    return null;
  }
  if (terminal is SlonTerminal) {
    final hyperlink = terminal._hyperlinkAt(lines[at.y], at.x);
    if (hyperlink != null) return hyperlink;
  }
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
    var wide = false;
    for (var x = 0; x < line.length; x++) {
      if (y == at.y && x == at.x) hit = text.length;
      final code = line.getCodePoint(x);
      if (code != 0) {
        text.writeCharCode(code);
      } else if (!wide) {
        text.write(' ');
      }
      wide = line.getWidth(x) == 2;
    }
  }
  for (final match in _urlPattern.allMatches(text.toString())) {
    var value = match.group(0)!.replaceFirst(_trailingPunctuation, '');
    // Preserve balanced parentheses (for example in Wikipedia article URLs).
    for (final (open, close) in const [('(', ')'), ('[', ']'), ('{', '}')]) {
      if (!value.endsWith(close)) continue;
      final excess =
          close.allMatches(value).length - open.allMatches(value).length;
      for (
        var remaining = excess;
        remaining > 0 && value.endsWith(close);
        remaining--
      ) {
        value = value.substring(0, value.length - 1);
      }
    }
    if (hit >= match.start && hit < match.start + value.length) {
      return _webUri(value);
    }
  }
  return null;
}
