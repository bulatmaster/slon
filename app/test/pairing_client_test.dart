import 'dart:convert';
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/pairing_client.dart';

void main() {
  final valid = {'version': 1, 'address': '192.168.1.2', 'port': 9876,
    'certificate_sha256': 'a' * 64, 'secret': base64Url.encode(List.filled(32, 1)).replaceAll('=', '')};
  test('validates QR before opening a connection', () {
    final invite = PairingInvitation.parse(jsonEncode(valid));
    expect(invite.address, '192.168.1.2');
    for (final change in [
      {'address': 'example.org'}, {'address': '224.1.2.3'}, {'port': 0},
      {'secret': 'bad'}, {'certificate_sha256': 'bad'}, {'version': 2}
    ]) {
      expect(() => PairingInvitation.parse(jsonEncode({...valid, ...change})), throwsFormatException);
    }
  });
}
