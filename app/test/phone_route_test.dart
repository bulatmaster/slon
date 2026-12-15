import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/phone_route.dart';
import 'package:slon/connection.dart';
import 'package:slon/pairing_identity.dart';

class RouteConnection extends SlonConnection {
  Object? receivedRoute;
  Object? receivedLocal;
  int saves = 0;
  bool failSave = false;
  @override
  Future<Map<String, dynamic>> command(String action, {String? id, String? name, String? tag}) async =>
      {'windows': <dynamic>[], 'phoneRoute': receivedRoute, 'phoneLocal': receivedLocal};
  @override
  Future<void> writeProfile(Map<String, dynamic> value) async {
    if (failSave) throw StateError('storage unavailable');
    saves++;
  }
}

class DelayedProfileConnection extends RouteConnection {
  final firstStarted = Completer<void>();
  final releaseFirst = Completer<void>();
  final writes = <Map<String, dynamic>>[];
  @override
  Future<void> writeProfile(Map<String, dynamic> value) async {
    if (writes.isEmpty) {
      firstStarted.complete();
      await releaseFirst.future;
    }
    writes.add(Map<String, dynamic>.from(value));
  }
}

class RecoveringConnection extends SlonConnection {
  Future<void> Function()? recovery;
  int recoveryCalls = 0;
  final recoveryHosts = <String>[];
  List<InternetAddress>? discovered;
  bool discoveredIdentityTrusted = false;
  bool useRealIdentity = false;
  bool identityUnavailable = false;
  int identityChecks = 0;
  @override
  Future<List<InternetAddress>> lookupLocalHostname(String hostname) async =>
      discovered ?? super.lookupLocalHostname(hostname);
  @override
  bool usableLocalDiscoveryAddress(InternetAddress address) =>
      discovered != null || super.usableLocalDiscoveryAddress(address);
  @override
  Future<bool> verifyDiscoveredHost(String host, int port, String fingerprint,
      {bool Function()? cancelled}) async {
    identityChecks++;
    if (identityUnavailable) throw StateError('older recovery service');
    return useRealIdentity
        ? super.verifyDiscoveredHost(host, port, fingerprint, cancelled: cancelled)
        : discoveredIdentityTrusted;
  }
  @override
  Future<void> writeProfile(Map<String, dynamic> value) async {}
  @override
  Future<void> recoverAddress(String host, int port, String key, {bool Function()? cancelled}) async {
    recoveryCalls++;
    recoveryHosts.add(host);
    await recovery?.call();
  }
}

void main() {
  test('learns an unambiguous local address while keeping the SSH identity', () {
    final old = {'localHost': '192.168.1.2', 'privateKey': 'secret', 'hostFingerprint': 'original'};
    final updated = mergePhoneLocal(old, {'addresses': ['192.168.2.3'], 'port': 2223})!;
    expect(updated['localHost'], '192.168.2.3');
    expect(updated['addressRecoveryPort'], 2223);
    expect(updated['privateKey'], 'secret');
    expect(updated['hostFingerprint'], 'original');
    expect(mergePhoneLocal(updated, {'addresses': ['192.168.2.3'], 'port': 2223}), isNull);
    expect(mergePhoneLocal(old, {'addresses': ['192.168.2.3', '192.168.2.4'], 'port': 2223}), isNull);
    expect(mergePhoneLocal(old, {'addresses': ['127.0.0.1'], 'port': 2223}), isNull);
    expect(mergePhoneLocal(old, {'addresses': ['192.168.2.3'], 'port': 22}), isNull);
    final named = mergePhoneLocal(updated, {'addresses': ['192.168.2.3'], 'port': 2223,
      'hostname': 'laptop.local'})!;
    expect(named['localHostname'], 'laptop.local');
    expect(mergePhoneLocal(named, {'addresses': ['192.168.2.3'], 'port': 2223,
      'hostname': 'untrusted.example'}), isNull);
  });

  test('refresh saves local and relay updates in one profile', () async {
    final connection = RouteConnection();
    connection.profile = {'privateKey': 'secret', 'localHost': '192.168.1.2'};
    connection.receivedLocal = {'addresses': ['192.168.2.3'], 'port': 2223};
    connection.receivedRoute = {'host': '127.0.0.1', 'port': 22058, 'jumpHost': 'relay.example',
      'jumpPort': 22, 'jumpUser': 'slon-relay', 'jumpFingerprint': 'SHA256:${'a' * 43}'};
    await connection.refresh();
    expect(connection.saves, 1);
    expect(connection.profile!['localHost'], '192.168.2.3');
    expect(connection.profile!['jumpHost'], 'relay.example');
    expect(connection.profile!['privateKey'], 'secret');
    connection.dispose();
  });
  test('a delayed automatic route update cannot overwrite a manually selected profile', () async {
    final connection = DelayedProfileConnection();
    connection.profile = {'localHost': '192.168.1.2', 'privateKey': 'old-key'};
    connection.receivedLocal = {'addresses': ['192.168.2.3'], 'port': 2223};
    final refresh = connection.refresh();
    await connection.firstStarted.future;
    connection.disconnect();
    final selected = {'localHost': '192.168.5.6', 'privateKey': 'new-key'};
    final save = connection.saveProfile(selected);
    connection.releaseFirst.complete();
    await Future.wait([refresh, save]);
    expect(connection.writes.last, selected);
    expect(connection.profile, selected);
    connection.dispose();
  });
  test('a failed profile write does not block a later save', () async {
    final connection = RouteConnection()..failSave = true;
    await expectLater(connection.saveProfile({'localHost': 'old'}), throwsStateError);
    connection.failSave = false;
    await connection.saveProfile({'localHost': 'new'});
    expect(connection.profile!['localHost'], 'new');
    connection.dispose();
  });
  test('updates only public route and preserves the phone identity', () {
    final profile = {'privateKey': 'secret', 'user': 'owner', 'hostFingerprint': 'original'};
    final route = {'host': '127.0.0.1', 'port': 22058, 'jumpHost': 'relay.example',
      'jumpPort': 22, 'jumpUser': 'slon-relay', 'jumpFingerprint': 'SHA256:${'a' * 43}',
      'privateKey': 'injected', 'user': 'other'};
    final updated = mergePhoneRoute(profile, route)!;
    expect(updated['privateKey'], 'secret');
    expect(updated['user'], 'owner');
    expect(updated['hostFingerprint'], 'original');
    expect(updated['jumpHost'], 'relay.example');
    expect(mergePhoneRoute(updated, route), isNull);
    expect(mergePhoneRoute(profile, {...route, 'jumpFingerprint': 'bad'}), isNull);
    expect(mergePhoneRoute(profile, {...route, 'jumpHost': 'bad host'}), isNull);
    expect(mergePhoneRoute(profile, {1: 'bad'}), isNull);
  });

  test('keeps bounded, deduplicated previous relay routes without credentials', () {
    Map<String, dynamic> route(String host) => {'host': '127.0.0.1', 'port': 22058,
      'jumpHost': host, 'jumpPort': 22, 'jumpUser': 'slon-relay',
      'jumpFingerprint': 'SHA256:${'a' * 43}'};
    var profile = <String, dynamic>{...route('first.example'), 'privateKey': 'secret'};
    for (final host in ['second.example', 'third.example', 'fourth.example', 'fifth.example']) {
      profile = mergePhoneRoute(profile, {...route(host), 'privateKey': 'injected'})!;
    }
    final routes = phoneRelayRoutes(profile);
    expect(routes.map((r) => r['jumpHost']), ['fifth.example', 'fourth.example', 'third.example', 'second.example']);
    expect(routes.every((r) => !r.containsKey('privateKey')), isTrue);
    expect(profile['privateKey'], 'secret');
    profile = mergePhoneRoute(profile, route('third.example'))!;
    expect(phoneRelayRoutes(profile).map((r) => r['jumpHost']),
        ['third.example', 'fifth.example', 'fourth.example', 'second.example']);
  });

  test('legacy manually entered string ports remain usable and are preserved', () {
    final old = {'host': '127.0.0.1', 'port': '22058', 'jumpHost': 'old.example',
      'jumpPort': '22', 'jumpUser': 'slon-relay', 'jumpFingerprint': 'SHA256:${'a' * 43}'};
    final next = {...old, 'port': 22059, 'jumpPort': 22, 'jumpHost': 'new.example'};
    final routes = phoneRelayRoutes(mergePhoneRoute(old, next)!);
    expect(routes.map((r) => r['jumpHost']), ['new.example', 'old.example']);
    expect(routes.last['port'], 22058);
    expect(routes.last['jumpPort'], 22);
  });

  test('falls back on connection errors but never on key mismatch or cancellation', () async {
    final routes = [{'jumpHost': 'new'}, {'jumpHost': 'old'}];
    final calls = <String>[];
    final selected = await tryPhoneRelays<String>(routes, (route) async {
      calls.add(route['jumpHost']!);
      if (route['jumpHost'] == 'new') throw StateError('offline');
      return 'connected';
    });
    expect(selected, 'connected');
    expect(calls, ['new', 'old']);
    for (final error in [PhoneHostKeyMismatch(), PhoneRouteCancelled()]) {
      calls.clear();
      await expectLater(tryPhoneRelays<String>(routes, (route) async {
        calls.add(route['jumpHost']!);
        throw error;
      }), throwsA(same(error)));
      expect(calls, ['new']);
    }
  });

  test('actual SSH connection uses an older relay only for a network failure', () async {
    final root = await Directory.systemTemp.createTemp('slon-relay-fallback-');
    final processes = <Process>[];
    final connection = RecoveringConnection();
    addTearDown(() async {
      connection.dispose();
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
      expect((await Process.run('ssh-keygen', ['-q', '-t', 'ed25519', '-N', '', '-f', key])).exitCode, 0);
      final fingerprint = await Process.run('ssh-keygen', ['-lf', '$key.pub', '-E', 'sha256']);
      final hostFingerprint = (fingerprint.stdout as String).split(RegExp(r'\s+'))[1];
      final authorized = File('$key.authorized');
      await authorized.writeAsString('${identity.publicKey}\n');
      final port = await freePort();
      final script = File('$key.command');
      await script.writeAsString('''#!/usr/bin/python3
import base64,json,os,sys,time
command=os.environ.get('SSH_ORIGINAL_COMMAND','')
if command.startswith('api '):
 print(json.dumps({'result': {'windows': [], 'history': {}, 'recent': []}}),flush=True)
elif command.startswith('image '):
 request=json.loads(base64.urlsafe_b64decode(command.split()[1]))
 data=sys.stdin.buffer.read(request['size'])
 valid=len(data)==request['size'] and data[0]==13 and data[-1]==29
 print(json.dumps({'result': {'ok': True}} if valid else {'error': 'Invalid upload'}),flush=True)
elif command == 'watch':
 print(json.dumps({'device': 'desktop'}),flush=True); time.sleep(30)
else:
 time.sleep(30)
''');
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
    final (relayPort, relayFingerprint) = await startServer('relay', target: hostPort);
    final oldRoute = {'host': '127.0.0.1', 'port': hostPort, 'jumpHost': '127.0.0.1',
      'jumpPort': relayPort, 'jumpUser': user, 'jumpFingerprint': relayFingerprint};
    final stages = <String>[];
    connection.addListener(() => stages.add(connection.message));
    connection.profile = <String, dynamic>{...oldRoute,
      'jumpPort': '${await freePort()}', 'relayFallbacks': [{...oldRoute, 'port': '$hostPort', 'jumpPort': '$relayPort'}], 'user': user,
      'hostFingerprint': hostFingerprint, 'privateKey': identity.privateKeyPem};
    await connection.connect();
    expect(connection.connected, isTrue, reason: connection.message);
    expect(connection.route, 'Через сервер');
    expect(stages, isNot(contains('Проверка локальной сети…')));
    final photo = Uint8List(5 * 1024 * 1024);
    photo[0] = 13;
    photo[photo.length - 1] = 29;
    await connection.attachImage(photo, '@1').timeout(const Duration(seconds: 15));
    connection.disconnect();
    connection.profile = {...connection.profile!, 'jumpPort': relayPort,
      'jumpFingerprint': 'SHA256:${'a' * 43}'};
    await connection.connect();
    expect(connection.connected, isFalse);
    expect(connection.message, contains('Отпечаток SSH-сервера не совпадает'));
    connection.profile = <String, dynamic>{...connection.profile!, 'localHost': '127.0.0.1',
      'localPort': await freePort(), 'addressRecoveryPort': 2223,
      'hostFingerprint': hostFingerprint, 'jumpPort': relayPort, 'jumpFingerprint': relayFingerprint};
    connection.recovery = () async { connection.profile!['localPort'] = hostPort; };
    await connection.connect();
    expect(connection.connected, isTrue, reason: connection.message);
    expect(connection.route, 'Локальная сеть');
    expect(connection.recoveryCalls, 1);
    await connection.attachImage(photo, '@1').timeout(const Duration(seconds: 15));
    connection.disconnect();
    connection.profile = {...connection.profile!, 'hostFingerprint': 'SHA256:${'a' * 43}'};
    await connection.connect();
    expect(connection.connected, isFalse);
    expect(connection.message, contains('Отпечаток SSH-сервера'));
    expect(connection.recoveryCalls, 1, reason: 'host key mismatch must never trigger recovery');
    connection.profile = {...connection.profile!, 'localPort': await freePort(),
      'hostFingerprint': hostFingerprint};
    connection.recovery = () async { throw StateError('recovery service offline'); };
    await connection.connect();
    expect(connection.connected, isTrue, reason: connection.message);
    expect(connection.route, 'Через сервер');
    expect(connection.recoveryCalls, 2);
    connection.disconnect();
    connection.discovered = [InternetAddress('127.0.0.1')];
    connection.profile = <String, dynamic>{'localHost': '127.0.0.2', 'localHostname': 'laptop.local',
      'localPort': hostPort, 'user': user, 'hostFingerprint': hostFingerprint,
      'privateKey': identity.privateKeyPem};
    await connection.connect();
    expect(connection.connected, isTrue, reason: connection.message);
    expect(connection.route, 'Локальная сеть');
    expect(connection.profile!['localHost'], '127.0.0.1');
    connection.disconnect();
    final hostAuthorized = File('${root.path}/host.authorized');
    await hostAuthorized.writeAsString('');
    connection.profile = {...connection.profile!, 'localHost': '127.0.0.2', 'addressRecoveryPort': 2223};
    connection.recovery = () async {
      if (connection.recoveryHosts.last != '127.0.0.1') throw StateError('old address unavailable');
      await hostAuthorized.writeAsString('${identity.publicKey}\n');
    };
    await connection.connect();
    expect(connection.connected, isTrue, reason: connection.message);
    expect(connection.profile!['localHost'], '127.0.0.1');
    expect(connection.recoveryHosts.sublist(connection.recoveryHosts.length - 2), ['127.0.0.2', '127.0.0.1']);
    connection.disconnect();
    final fixture = '${Directory.current.parent.path}/tests/fixtures/address_listener_loopback.py';
    final identityServer = await Process.start('python3', [fixture, identity.publicKey, '${root.path}/host']);
    processes.add(identityServer);
    identityServer.stderr.drain<void>();
    final identityPort = int.parse(await identityServer.stdout.transform(utf8.decoder)
        .transform(const LineSplitter()).first.timeout(const Duration(seconds: 5)));
    connection.useRealIdentity = true;
    connection.profile = {...connection.profile!, 'localHost': '127.0.0.2',
      'localPort': await freePort(), 'addressRecoveryPort': identityPort};
    connection.recovery = () async {
      if (connection.recoveryHosts.last != '127.0.0.1') throw StateError('old address unavailable');
      connection.profile!['localPort'] = hostPort;
    };
    await connection.connect();
    expect(connection.connected, isTrue, reason: connection.message);
    expect(connection.identityChecks, greaterThan(0));
    expect(connection.profile!['localHost'], '127.0.0.1');
    connection.disconnect();
    connection.useRealIdentity = false;
    connection.profile!['localPort'] = hostPort;
    connection.profile = {...connection.profile!, 'localHost': '127.0.0.2',
      'hostFingerprint': 'SHA256:${'a' * 43}', 'addressRecoveryPort': 2223};
    final oldRecoveryCalls = connection.recoveryCalls;
    await connection.connect();
    expect(connection.connected, isFalse);
    expect(connection.recoveryCalls, oldRecoveryCalls + 1,
        reason: 'an unverified discovered host must not receive a recovery proof');
    expect(connection.profile!['localHost'], '127.0.0.2');
    connection.identityUnavailable = true;
    connection.profile = <String, dynamic>{...oldRoute, 'localHost': '127.0.0.2',
      'localHostname': 'laptop.local', 'localPort': await freePort(), 'addressRecoveryPort': 2223,
      'user': user, 'hostFingerprint': hostFingerprint, 'privateKey': identity.privateKeyPem};
    connection.recovery = () async { throw StateError('old address unavailable'); };
    await connection.connect();
    expect(connection.connected, isTrue, reason: 'older recovery service must fall back to relay');
    expect(connection.route, 'Через сервер');
    connection.disconnect();
    connection.identityUnavailable = false;
    connection.discovered = null;
    connection.profile = {...connection.profile!, 'localPort': await freePort()};
    final recovering = Completer<void>();
    final release = Completer<void>();
    connection.recovery = () async { recovering.complete(); await release.future; };
    final pending = connection.connect();
    await recovering.future.timeout(const Duration(seconds: 5));
    connection.disconnect();
    release.complete();
    await pending;
    expect(connection.connected, isFalse, reason: 'cancelled recovery must not reconnect');
  }, skip: !Platform.isLinux, timeout: const Timeout(Duration(seconds: 45)));

  test('refresh persists a newly supplied route once', () async {
    final connection = RouteConnection();
    connection.profile = {'privateKey': 'secret', 'user': 'owner', 'hostFingerprint': 'original'};
    connection.receivedRoute = {'host': '127.0.0.1', 'port': 22058, 'jumpHost': 'relay.example',
      'jumpPort': 22, 'jumpUser': 'slon-relay', 'jumpFingerprint': 'SHA256:${'a' * 43}'};
    await connection.refresh();
    expect(connection.profile!['jumpHost'], 'relay.example');
    expect(connection.profile!['privateKey'], 'secret');
    expect(connection.saves, 1);
    await connection.refresh();
    expect(connection.saves, 1);
    connection.dispose();
  });

  test('storage failure does not interrupt terminal refresh', () async {
    final connection = RouteConnection();
    connection.profile = {'privateKey': 'secret'};
    connection.failSave = true;
    connection.receivedRoute = {'host': '127.0.0.1', 'port': 22058, 'jumpHost': 'relay.example',
      'jumpPort': 22, 'jumpUser': 'slon-relay', 'jumpFingerprint': 'SHA256:${'a' * 43}'};
    await connection.refresh();
    expect(connection.profile!['privateKey'], 'secret');
    expect(connection.saves, 0);
    connection.dispose();
  });
}
