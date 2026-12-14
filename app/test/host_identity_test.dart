import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart' as hashes;
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/host_identity.dart';
import 'package:slon/address_recovery.dart';
import 'package:slon/pairing_identity.dart';

void main() {
  test('verifies real OpenSSH host signature and rejects replay and another key', () async {
    final directory = await Directory.systemTemp.createTemp('slon-host-identity-');
    addTearDown(() => directory.delete(recursive: true));
    final key = '${directory.path}/host';
    expect((await Process.run('ssh-keygen', ['-q', '-t', 'ed25519', '-N', '', '-f', key])).exitCode, 0);
    final fields = (await File('$key.pub').readAsString()).split(RegExp(r'\s+'));
    final fingerprint = 'SHA256:${base64.encode(hashes.sha256.convert(base64.decode(fields[1])).bytes).replaceAll('=', '')}';
    final nonce = List<int>.generate(32, (i) => i);
    final message = File('${directory.path}/message');
    await message.writeAsBytes(Uint8List.fromList([...utf8.encode('SLON host identity v1\u0000'), ...nonce]));
    expect((await Process.run('ssh-keygen', ['-Y', 'sign', '-f', key, '-n', 'slon-host-identity-v1', message.path])).exitCode, 0);
    final signature = await File('${message.path}.sig').readAsString();
    expect(await verifyHostSignature(signature, nonce, fingerprint), isTrue);
    expect(await verifyHostSignature(signature, List.filled(32, 7), fingerprint), isFalse);
    expect(await verifyHostSignature(signature, nonce, 'SHA256:${'a' * 43}'), isFalse);
    final body = signature.split('\n').where((line) => !line.startsWith('-----')).join();
    final tampered = base64.decode(body);
    tampered[tampered.length - 1] ^= 1;
    final changed = '-----BEGIN SSH SIGNATURE-----\n${base64.encode(tampered)}\n-----END SSH SIGNATURE-----\n';
    expect(await verifyHostSignature(changed, nonce, fingerprint), isFalse);
    expect(await verifyHostSignature('$signature\ninvalid', nonce, fingerprint), isFalse);
    final fixture = '${Directory.current.parent.path}/tests/fixtures/address_listener_loopback.py';
    final device = await PairingIdentity.generate();
    final server = await Process.start('python3', [fixture, device.publicKey, key]);
    server.stderr.drain<void>();
    addTearDown(() async { server.kill(); await server.exitCode; });
    final port = int.parse(await utf8.decoder.bind(server.stdout).transform(const LineSplitter()).first
        .timeout(const Duration(seconds: 5)));
    expect(await verifyLocalHostIdentity('127.0.0.1', port, fingerprint), isTrue);
    expect(await verifyLocalHostIdentity('127.0.0.1', port, 'SHA256:${'a' * 43}'), isFalse);
    await recoverLocalAddress('127.0.0.1', port, device.privateKeyPem);
  }, skip: !Platform.isLinux);
}
