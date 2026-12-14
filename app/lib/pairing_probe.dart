import 'dart:convert';
import 'package:dartssh2/dartssh2.dart';

class PairingHostKeyMismatch implements Exception {}

/// A changed local host key is a security error, never a reason to try a relay.
Future<void> probePairingRoutes(Future<void> Function() local,
    Future<void> Function()? relay) async {
  try {
    await local();
  } on PairingHostKeyMismatch {
    rethrow;
  } catch (_) {
    if (relay == null) rethrow;
    await relay();
  }
}

/// Verify an SSH route without taking ownership of the terminal.
Future<void> probePairedSsh(Map<String, dynamic> profile) async {
  final identities = SSHKeyPair.fromPem(profile['privateKey'] as String);
  final hostFingerprint = profile['hostFingerprint'] as String;
  final jumpHost = (profile['jumpHost'] ?? '').toString();

  Future<SSHClient> open(SSHSocket socket, String user, String fingerprint) async {
    if (!fingerprint.startsWith('SHA256:')) {
      socket.close();
      throw const FormatException('Invalid SSH fingerprint');
    }
    var mismatch = false;
    final client = SSHClient(socket, username: user, identities: identities,
      onVerifyHostKey: (_, received) {
        final matches = utf8.decode(received) == fingerprint;
        mismatch = !matches;
        return matches;
      });
    try {
      await client.authenticated.timeout(const Duration(seconds: 5));
      return client;
    } catch (_) {
      client.close();
      if (mismatch) throw PairingHostKeyMismatch();
      rethrow;
    }
  }

  Future<void> check(SSHClient client) async {
    final request = base64Url.encode(utf8.encode(jsonEncode({'action': 'list'})));
    final response = jsonDecode(utf8.decode(await client.run('api $request').timeout(const Duration(seconds: 10))));
    if (response is! Map || response['error'] != null || response['result'] is! Map) {
      throw const FormatException('SSH check failed');
    }
  }

  Future<void> local() async {
    final socket = await SSHSocket.connect(profile['localHost'] as String,
      int.parse('${profile['localPort']}'), timeout: const Duration(seconds: 5));
    final client = await open(socket, profile['user'] as String, hostFingerprint);
    try { await check(client); } finally { client.close(); }
  }

  Future<void> relay() async {
    final socket = await SSHSocket.connect(jumpHost, int.parse('${profile['jumpPort']}'),
      timeout: const Duration(seconds: 5));
    final jump = await open(socket, profile['jumpUser'] as String,
      profile['jumpFingerprint'] as String);
    try {
      final forwarded = await jump.forwardLocal(profile['host'] as String,
        int.parse('${profile['port']}')).timeout(const Duration(seconds: 5));
      final client = await open(forwarded, profile['user'] as String, hostFingerprint);
      try { await check(client); } finally { client.close(); }
    } finally { jump.close(); }
  }

  await probePairingRoutes(local, jumpHost.isEmpty ? null : relay);
}
