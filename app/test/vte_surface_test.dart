import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:slon/vte_surface.dart';

void main() {
  test('OSC 52 survives byte boundaries, both terminators and UTF-8', () {
    final writes = <String>[];
    final parser = ClipboardWrites(writes.add);
    final text = base64.encode(utf8.encode('тест'));
    for (final char in 'abc\x1b]52;c;$text\x1b\\x\x1b]52;;YQ==\x07'.split('')) {
      parser.add(char.codeUnits);
    }
    expect(writes, ['тест', 'a']);
  });

  test('Do not answer reads, accept bad data or join two sessions', () {
    final writes = <String>[];
    final parser = ClipboardWrites(writes.add);
    parser.add('\x1b]52;c;?\x07\x1b]52;c;!bad\x07\x1b]52;c;YQ'.codeUnits);
    parser.reset();
    parser.add('==\x07\x1b]8;;https://example.org\x07'.codeUnits);
    expect(writes, isEmpty);
  });
}
