import 'dart:io';
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/pairing_identity.dart';
import 'package:slon/pairing_probe.dart';

void main() {
  test('tries the relay when the local network is unavailable', () async {
    final calls = <String>[];
    await probePairingRoutes(() async {
      calls.add('local');
      throw StateError('offline');
    }, () async { calls.add('relay'); });
    expect(calls, ['local', 'relay']);
  });

  test('does not mask a local host key mismatch by trying the relay', () async {
    var relayCalled = false;
    await expectLater(probePairingRoutes(() async {
      throw PairingHostKeyMismatch();
    }, () async { relayCalled = true; }), throwsA(isA<PairingHostKeyMismatch>()));
    expect(relayCalled, isFalse);
  });

  test('reports the local failure when no relay is configured', () async {
    await expectLater(probePairingRoutes(() async => throw StateError('offline'), null),
      throwsStateError);
  });

  test('recovers through an actual SSH relay when direct access is unavailable', () async {
    final root = await Directory.systemTemp.createTemp('slon-probe-');
    final processes = <Process>[];
    addTearDown(() async {
      for (final process in processes) { process.kill(); await process.exitCode; }
      await root.delete(recursive: true);
    });
    final identity = await PairingIdentity.generate();
    final user = Platform.environment['USER']!;
    Future<int> freePort() async {
      final socket = await ServerSocket.bind(InternetAddress.loopbackIPv4, 0);
      final port = socket.port;
      await socket.close();
      return port;
    }
    Future<(int, String)> startServer(String name, {int? target}) async {
      final key = '${root.path}/$name';
      final generated = await Process.run('ssh-keygen', ['-q', '-t', 'ed25519', '-N', '', '-f', key]);
      expect(generated.exitCode, 0);
      final fingerprint = await Process.run('ssh-keygen', ['-lf', '$key.pub', '-E', 'sha256']);
      final hostFingerprint = (fingerprint.stdout as String).split(RegExp(r'\s+'))[1];
      final authorized = File('$key.authorized');
      await authorized.writeAsString('${identity.publicKey}\n');
      final port = await freePort();
      final script = File('$key.command');
      await script.writeAsString('#!/bin/sh\nprintf \'%s\' \'{"result":{}}\'\n');
      await Process.run('chmod', ['700', script.path]);
      final config = File('$key.config');
      await config.writeAsString('Port $port\nListenAddress 127.0.0.1\nHostKey $key\n'
        'PidFile $key.pid\nAuthorizedKeysFile ${authorized.path}\nStrictModes no\nUsePAM no\n'
        'PasswordAuthentication no\nAllowTcpForwarding local\n'
        '${target == null ? 'ForceCommand ${script.path}\n' : 'PermitOpen 127.0.0.1:$target\n'}');
      final server = await Process.start('/usr/bin/sshd', ['-D', '-e', '-f', config.path]);
      processes.add(server);
      server.stderr.drain<void>();
      for (var i = 0; i < 50; i++) {
        try { final s = await Socket.connect('127.0.0.1', port); s.destroy(); return (port, hostFingerprint); }
        catch (_) { await Future<void>.delayed(const Duration(milliseconds: 50)); }
      }
      throw StateError('isolated sshd did not start');
    }
    final (hostPort, hostFingerprint) = await startServer('host');
    final (jumpPort, jumpFingerprint) = await startServer('relay', target: hostPort);
    final profile = <String, dynamic>{'localHost': '127.0.0.1', 'localPort': await freePort(),
      'host': '127.0.0.1', 'port': hostPort, 'user': user, 'hostFingerprint': hostFingerprint,
      'jumpHost': '127.0.0.1', 'jumpPort': jumpPort, 'jumpUser': user,
      'jumpFingerprint': jumpFingerprint, 'privateKey': identity.privateKeyPem};
    await probePairedSsh(profile);
    await expectLater(probePairedSsh({...profile, 'hostFingerprint': 'SHA256:${'a' * 43}'}),
      throwsA(isA<PairingHostKeyMismatch>()));
  }, skip: !Platform.isLinux);
}
