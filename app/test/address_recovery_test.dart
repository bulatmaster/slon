import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:cryptography/cryptography.dart';
import 'package:dartssh2/dartssh2.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/address_recovery.dart';
import 'package:slon/pairing_identity.dart';

void main() {
  test('uses the saved Ed25519 key and signs only the expected peer-bound message', () async {
    final identity = await PairingIdentity.generate();
    final key = SSHKeyPair.fromPem(identity.privateKeyPem).single as OpenSSHEd25519KeyPair;
    final server = await ServerSocket.bind(InternetAddress.loopbackIPv4, 0);
    final verified = Completer<bool>();
    final nonce = List<int>.generate(32, (i) => i);
    final token = base64Url.encode(nonce).replaceAll('=', '');
    late List<int> message;
    final subscription = server.listen((socket) async {
      try {
        final line = await utf8.decoder.bind(socket).transform(const LineSplitter()).first;
        final data = jsonDecode(line) as Map<String, dynamic>;
        if (data['action'] == 'challenge') {
          expect(data['key'], identity.publicKey);
          message = [...utf8.encode('SLON local address recovery v1\u0000'), ...socket.remoteAddress.rawAddress, ...nonce];
          socket.write('${jsonEncode({'token': token, 'message': base64Url.encode(message).replaceAll('=', '')})}\n');
        } else {
          expect(data['token'], token);
          final signature = base64Url.decode(base64Url.normalize(data['signature'] as String));
          final valid = await Ed25519().verify(message,
              signature: Signature(signature, publicKey: SimplePublicKey(key.publicKey, type: KeyPairType.ed25519)));
          verified.complete(valid);
          socket.write('${jsonEncode({'ok': valid})}\n');
        }
        await socket.flush();
      } finally {
        await socket.close();
      }
    });
    addTearDown(() async { await subscription.cancel(); await server.close(); });
    await recoverLocalAddress('127.0.0.1', server.port, identity.privateKeyPem);
    expect(await verified.future, isTrue);
  });

  test('rejects a challenge bound to another address without sending a signature', () async {
    final identity = await PairingIdentity.generate();
    final server = await ServerSocket.bind(InternetAddress.loopbackIPv4, 0);
    var requests = 0;
    final subscription = server.listen((socket) async {
      requests++;
      await utf8.decoder.bind(socket).transform(const LineSplitter()).first;
      final nonce = List<int>.filled(32, 7);
      final token = base64Url.encode(nonce).replaceAll('=', '');
      final message = [...utf8.encode('SLON local address recovery v1\u0000'), 192, 0, 2, 1, ...nonce];
      socket.write('${jsonEncode({'token': token, 'message': base64Url.encode(message).replaceAll('=', '')})}\n');
      await socket.flush();
      await socket.close();
    });
    addTearDown(() async { await subscription.cancel(); await server.close(); });
    await expectLater(recoverLocalAddress('127.0.0.1', server.port, identity.privateKeyPem), throwsFormatException);
    expect(requests, 1);
  });

  test('Dart client completes recovery proof with Python server and OpenSSL', () async {
    final identity = await PairingIdentity.generate();
    final fixture = '${Directory.current.parent.path}/tests/fixtures/address_listener_loopback.py';
    final process = await Process.start('python3', [fixture, identity.publicKey]);
    process.stderr.drain<void>();
    addTearDown(() async { process.kill(); await process.exitCode; });
    final port = int.parse(await utf8.decoder.bind(process.stdout).transform(const LineSplitter()).first
        .timeout(const Duration(seconds: 5)));
    await recoverLocalAddress('127.0.0.1', port, identity.privateKeyPem);
  }, skip: !Platform.isLinux);
}
