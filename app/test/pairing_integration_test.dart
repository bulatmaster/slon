import 'package:async/async.dart';
import 'dart:convert';
import 'dart:io';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:slon/pairing_client.dart';
import 'package:slon/pairing_identity.dart';
import 'package:slon/pairing_recovery.dart';

void main() {
  test('malformed acknowledgement keeps pending key and previous connection', () async {
    final process = await Process.start('/usr/bin/python3', [
      '-c',
      'import pairing_server\n'
      'original = pairing_server.PairingEndpoint.request\n'
      'def request(self, path, body, peer):\n'
      '    return {"ok": False} if path == "/ack" else original(self, path, body, peer)\n'
      'pairing_server.PairingEndpoint.request = request\n'
      'pairing_server.main()\n',
      '--address', '127.0.0.1',
    ], workingDirectory: '../server');
    final events = StreamQueue(process.stdout.transform(utf8.decoder).transform(const LineSplitter()));
    try {
      final ready = jsonDecode(await events.next.timeout(const Duration(seconds: 10))) as Map<String, dynamic>;
      FlutterSecureStorage.setMockInitialValues({'connection': '{"host":"old"}'});
      const storage = FlutterSecureStorage();
      await savePendingPairing(storage, jsonEncode(ready), {'privateKey': 'synthetic'});
      await expectLater(completePendingPairing(storage), throwsFormatException);
      expect(await storage.read(key: 'connection'), '{"host":"old"}');
      expect((await pendingPairingProfile(storage))!['privateKey'], 'synthetic');
    } finally {
      process.stdin.writeln(jsonEncode({'action': 'cancel'}));
      await process.stdin.close();
      await process.exitCode.timeout(const Duration(seconds: 5), onTimeout: () { process.kill(); return -1; });
      await events.cancel();
    }
  });
  test('unreachable host does not discard the pending key or old profile', () async {
    final server = await ServerSocket.bind(InternetAddress.loopbackIPv4, 0);
    final port = server.port;
    await server.close();
    final invitation = {'version': 1, 'address': '127.0.0.1', 'port': port,
      'certificate_sha256': 'a' * 64, 'secret': base64Url.encode(List.filled(32, 1)).replaceAll('=', '')};
    FlutterSecureStorage.setMockInitialValues({'connection': '{"host":"old"}'});
    const storage = FlutterSecureStorage();
    await savePendingPairing(storage, jsonEncode(invitation), {'privateKey': 'synthetic'});
    await expectLater(cancelPendingPairing(storage), throwsA(isA<Exception>()));
    expect((await pendingPairingProfile(storage))!['privateKey'], 'synthetic');
    expect(await storage.read(key: 'connection'), '{"host":"old"}');
  });

  test('cancel removes only the pending profile after host confirmation', () async {
    final process = await Process.start('/usr/bin/python3', ['../server/pairing_server.py', '--address', '127.0.0.1']);
    final events = StreamQueue(process.stdout.transform(utf8.decoder).transform(const LineSplitter()));
    try {
      final ready = jsonDecode(await events.next.timeout(const Duration(seconds: 10))) as Map<String, dynamic>;
      final invitation = PairingInvitation.parse(jsonEncode(ready));
      final identity = await PairingIdentity.generate();
      final client = PairingClient(invitation);
      final begin = await client.post('begin', {'name': 'phone', 'public_key': identity.publicKey});
      await client.post('prove', {'signature': await identity.signChallenge(begin['challenge'] as String)});
      await events.next;
      process.stdin.writeln(jsonEncode({'action': 'approve'}));
      await events.next;
      process.stdin.writeln(jsonEncode({'action': 'finish', 'profile': {'host': '127.0.0.1'}}));
      await events.next;
      FlutterSecureStorage.setMockInitialValues({'connection': '{"host":"old"}'});
      const storage = FlutterSecureStorage();
      await savePendingPairing(storage, jsonEncode(ready), {'privateKey': 'synthetic'});
      await cancelPendingPairing(storage);
      expect(await pendingPairingProfile(storage), isNull);
      expect(await storage.read(key: 'connection'), '{"host":"old"}');
      expect((jsonDecode(await events.next) as Map)['event'], 'cancelled');
      expect((await client.post('cancel', {}))['cancelled'], true);
    } finally {
      process.stdin.writeln(jsonEncode({'action': 'cancel'}));
      await process.stdin.close();
      await process.exitCode.timeout(const Duration(seconds: 5), onTimeout: () { process.kill(); return -1; });
      await events.cancel();
    }
  });

  test('Flutter and Python complete the signed, pinned TLS exchange', () async {
    final process = await Process.start('/usr/bin/python3', ['../server/pairing_server.py', '--address', '127.0.0.1']);
    final events = StreamQueue(process.stdout.transform(utf8.decoder).transform(const LineSplitter()));
    try {
      final ready = jsonDecode(await events.next.timeout(const Duration(seconds: 10))) as Map<String, dynamic>;
      expect(ready['event'], 'ready');
      final invitation = PairingInvitation.parse(jsonEncode(ready));
      final wrongCert = PairingInvitation.parse(jsonEncode({...ready, 'certificate_sha256': '0' * 64}));
      await expectLater(PairingClient(wrongCert).post('result', {}), throwsA(isA<Exception>()));
      final identity = await PairingIdentity.generate();
      final client = PairingClient(invitation);
      final begin = await client.post('begin', {'name': 'phone', 'public_key': identity.publicKey});
      final challenge = begin['challenge'] as String;
      final proof = await client.post('prove', {'signature': await identity.signChallenge(challenge)});
      expect(proof['code'], await identity.confirmationCode(invitation.secret, challenge));
      final requested = jsonDecode(await events.next) as Map<String, dynamic>;
      expect(requested['event'], 'approval');
      expect(requested['code'], proof['code']);
      expect((await client.post('result', {}))['pending'], true);
      process.stdin.writeln(jsonEncode({'action': 'approve'}));
      expect((jsonDecode(await events.next) as Map)['event'], 'approved');
      process.stdin.writeln(jsonEncode({'action': 'finish', 'profile': {'host': '127.0.0.1'}}));
      expect((jsonDecode(await events.next) as Map)['event'], 'ready_for_device');
      expect((await client.post('result', {}))['profile']['host'], '127.0.0.1');
      expect((await client.post('result', {}))['profile']['host'], '127.0.0.1');
      expect((await client.post('ack', {}))['ok'], true);
      expect((jsonDecode(await events.next) as Map)['event'], 'paired');
      // Simulate a lost acknowledgement response: the host has committed,
      // while the phone still has a pending key and repeats the request.
      FlutterSecureStorage.setMockInitialValues({});
      const storage = FlutterSecureStorage();
      await savePendingPairing(storage, jsonEncode(ready), {'host': '127.0.0.1', 'privateKey': 'synthetic'});
      await expectLater(savePendingPairing(storage, jsonEncode(ready), {'privateKey': 'replacement'}),
          throwsStateError);
      expect((await pendingPairingProfile(storage))!['privateKey'], 'synthetic');
      await completePendingPairing(storage);
      final saved = jsonDecode((await storage.read(key: 'connection'))!) as Map<String, dynamic>;
      expect(saved['privateKey'], 'synthetic');
      expect(await storage.read(key: 'pending-pairing'), isNull);
      await expectLater(client.post('result', {}), throwsFormatException);
    } finally {
      process.stdin.writeln(jsonEncode({'action': 'cancel'}));
      await process.stdin.close();
      await process.exitCode.timeout(const Duration(seconds: 5), onTimeout: () { process.kill(); return -1; });
      await events.cancel();
    }
  });
}
