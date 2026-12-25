import 'dart:io';

import 'package:xterm/xterm.dart';

class SlonTerminal extends Terminal {
  SlonTerminal({super.maxLines});

  bool _automaticOutput = false;
  bool get automaticOutput => _automaticOutput;

  @override
  void write(String data) {
    final previous = _automaticOutput;
    _automaticOutput = true;
    try {
      super.write(data);
    } finally {
      _automaticOutput = previous;
    }
  }

  @override
  bool mouseInput(TerminalMouseButton button, TerminalMouseButtonState buttonState,
      CellOffset position) {
    final previous = _automaticOutput;
    _automaticOutput = true;
    try {
      return super.mouseInput(button, buttonState, position);
    } finally {
      _automaticOutput = previous;
    }
  }

  @override
  bool scrollKeyInput(TerminalKey key) {
    final previous = _automaticOutput;
    _automaticOutput = true;
    try {
      return super.scrollKeyInput(key);
    } finally {
      _automaticOutput = previous;
    }
  }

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
    final uri = pt.length < 2 ? null : _supportedUri(pt.skip(1).join(';'), allowLocalFiles: true);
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

Uri? _supportedUri(String value, {required bool allowLocalFiles}) {
  final web = _webUri(value);
  if (web != null || !allowLocalFiles || value.length > 8192 || _invalidUrlChars.hasMatch(value)) return web;
  final uri = Uri.tryParse(value);
  if (uri == null || !uri.path.startsWith('/') || uri.hasQuery || uri.hasFragment ||
      !value.toLowerCase().startsWith('file://')) {
    return null;
  }
  try {
    if (uri.pathSegments.any((part) => RegExp(r'[\x00-\x1f\x7f]').hasMatch(part))) {
      return null;
    }
  } on FormatException {
    return null;
  }
  return localFileUri(uri);
}

/// Codex includes the machine name in OSC 8 links. Give GTK a local URI
/// only when the authority names this machine, without resolving aliases.
Uri? localFileUri(Uri uri) {
  if (uri.scheme != 'file' || uri.hasPort || uri.userInfo.isNotEmpty) return null;
  if (uri.host.isEmpty) return uri;
  if (uri.host != 'localhost' && uri.host != Platform.localHostname.toLowerCase()) {
    return null;
  }
  return uri.replace(host: '');
}

final _invalidUrlChars = RegExp(r'[\s\x00-\x1f\x7f]');
final _urlPattern = RegExp(r'''https?://[^\s<>"']+''', caseSensitive: false);
final _filePattern = RegExp(r'''(?:file://[^\s<>"']+|/[^\s<>"']+)''', caseSensitive: false);
final _trailingPunctuation = RegExp(r'[.,;!]+$');

String _trimLink(String value) {
  value = value.replaceFirst(_trailingPunctuation, '');
  for (final (open, close) in const [('(', ')'), ('[', ']'), ('{', '}')]) {
    final excess = close.allMatches(value).length - open.allMatches(value).length;
    for (var remaining = excess; remaining > 0 && value.endsWith(close); remaining--) {
      value = value.substring(0, value.length - 1);
    }
  }
  return value;
}

/// Resolve web links and, for local desktop sessions, local file references.
Uri? terminalLinkAt(Terminal terminal, CellOffset at, {bool allowLocalFiles = false}) {
  final lines = terminal.buffer.lines;
  if (at.y < 0 ||
      at.y >= lines.length ||
      at.x < 0 ||
      at.x >= lines[at.y].length) {
    return null;
  }
  if (terminal is SlonTerminal) {
    final hyperlink = terminal._hyperlinkAt(lines[at.y], at.x);
    if (hyperlink != null && (allowLocalFiles || hyperlink.scheme != 'file')) return hyperlink;
  }
  // tmux can redraw a wrapped line with explicit cursor movement, which loses
  // xterm's soft-wrap flag. A completely filled line followed immediately by
  // non-whitespace may nevertheless be a visual continuation.
  bool continues(int y) {
    final previous = lines[y - 1];
    final current = lines[y];
    if (current.isWrapped) return true;
    if (previous.length == 0 || current.length == 0) return false;
    final end = previous.getCodePoint(previous.length - 1);
    final start = current.getCodePoint(0);
    return end > 32 && start > 32;
  }
  var first = at.y, last = at.y;
  while (first > 0 && continues(first)) {
    first--;
  }
  while (last + 1 < lines.length && continues(last + 1)) {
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
    final value = _trimLink(match.group(0)!);
    if (hit >= match.start && hit < match.start + value.length) {
      return _webUri(value);
    }
  }
  if (allowLocalFiles) {
    final content = text.toString();
    for (final match in _filePattern.allMatches(content)) {
      if (match.start > 0 && RegExp(r'[A-Za-z0-9_:/]').hasMatch(content[match.start - 1])) continue;
      final value = _trimLink(match.group(0)!);
      if (hit < match.start || hit >= match.start + value.length) continue;
      if (value.startsWith('/')) {
        return Uri.file(value.replaceFirst(RegExp(r':\d+(?::\d+)?$'), ''));
      }
      return _supportedUri(value, allowLocalFiles: true);
    }
  }
  return null;
}
