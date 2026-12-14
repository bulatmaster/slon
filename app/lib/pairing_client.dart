import 'dart:convert';
import 'dart:io';
import 'package:crypto/crypto.dart';

class PairingInvitation {
  PairingInvitation._(this.address, this.port, this.fingerprint, this.secret);
  final String address;
  final int port;
  final String fingerprint;
  final String secret;

  factory PairingInvitation.parse(String raw) {
    if (raw.length > 2048) throw const FormatException('Invalid QR code');
    final decoded = jsonDecode(raw);
    if (decoded is! Map<String, dynamic> || decoded['version'] != 1 ||
        decoded['address'] is! String || decoded['port'] is! int ||
        decoded['certificate_sha256'] is! String || decoded['secret'] is! String) {
      throw const FormatException('Invalid QR code');
    }
    final address = InternetAddress.tryParse(decoded['address'] as String);
    final port = decoded['port'] as int;
    final fingerprint = decoded['certificate_sha256'] as String;
    final secret = decoded['secret'] as String;
    final bytes = address?.rawAddress;
    if (address?.type != InternetAddressType.IPv4 || bytes == null ||
        bytes[0] == 0 || bytes[0] >= 224 || port < 1 || port > 65535 ||
        !RegExp(r'^[a-f0-9]{64}$').hasMatch(fingerprint) ||
        !RegExp(r'^[A-Za-z0-9_-]{43}$').hasMatch(secret) ||
        base64Url.decode(base64Url.normalize(secret)).length != 32) {
      throw const FormatException('Invalid QR code');
    }
    return PairingInvitation._(address!.address, port, fingerprint, secret);
  }
}

class PairingClient {
  PairingClient(this.invitation);
  final PairingInvitation invitation;

  Future<Map<String, dynamic>> post(String path, Map<String, dynamic> data) async {
    if (!const {'begin', 'prove', 'result', 'ack', 'cancel'}.contains(path)) throw ArgumentError('Invalid pairing path');
    final client = HttpClient(context: SecurityContext(withTrustedRoots: false));
    client.connectionTimeout = const Duration(seconds: 5);
    client.badCertificateCallback = (certificate, _, _) =>
        sha256.convert(certificate.der).toString() == invitation.fingerprint;
    try {
      final request = await client.postUrl(Uri.https('${invitation.address}:${invitation.port}', '/$path'));
      request.followRedirects = false;
      request.headers.contentType = ContentType.json;
      final body = utf8.encode(jsonEncode({...data, 'secret': invitation.secret}));
      request.contentLength = body.length;
      request.add(body);
      final response = await request.close().timeout(const Duration(seconds: 8));
      if (response.statusCode != 200) throw const FormatException('Pairing request rejected');
      final bytes = <int>[];
      await for (final chunk in response.timeout(const Duration(seconds: 8))) {
        bytes.addAll(chunk);
        if (bytes.length > 8192) throw const FormatException('Pairing response too large');
      }
      final result = jsonDecode(utf8.decode(bytes));
      if (result is! Map<String, dynamic>) throw const FormatException('Invalid pairing response');
      return result;
    } finally {
      client.close(force: true);
    }
  }
}
