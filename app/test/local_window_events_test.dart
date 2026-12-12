import 'dart:async';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:slon/local_connection.dart';

class EventConnection extends LocalConnection {
  EventConnection() {
    connected = true;
    controlling = true;
    windows = [
      {'id': '@1', 'active': true},
      {'id': '@2', 'active': false},
    ];
  }
  final pendingList = Completer<Map<String, dynamic>>();
  @override
  Future<Map<String, dynamic>> command(String action, {String? id, String? name, String? tag}) => pendingList.future;
}

void main() {
  test('Window event updates selection before the server list completes', () async {
    final runtime = Platform.environment['XDG_RUNTIME_DIR'];
    if (runtime == null || runtime.isEmpty) return;
    final directory = Directory('$runtime/slon-desktop-events');
    await directory.create(recursive: true);
    final before = directory.listSync().map((entry) => entry.path).toSet();
    final connection = EventConnection();
    final notified = Completer<void>();
    connection.addListener(() {
      if (connection.current?['id'] == '@2' && !notified.isCompleted) notified.complete();
    });
    await connection.startWindowEvents(0);
    final paths = directory.listSync().map((entry) => entry.path)
        .where((path) => !before.contains(path) && path.endsWith('.sock')).toList();
    expect(paths, hasLength(1));
    final socket = await Socket.connect(InternetAddress(paths.single, type: InternetAddressType.unix), 0);
    socket.write('100 @2\n');
    await socket.flush();
    await socket.close();
    await notified.future.timeout(const Duration(seconds: 2));
    expect(connection.current?['id'], '@2');
    expect(connection.pendingList.isCompleted, isFalse);
    connection.previewTarget = '@1';
    connection.showActiveWindow('@1');
    final refreshed = Completer<void>();
    connection.addListener(() {
      if (connection.pendingList.isCompleted && connection.current?['id'] == '@1' && !refreshed.isCompleted) {
        refreshed.complete();
      }
    });
    connection.pendingList.complete({
      'windows': [{'id': '@1', 'active': false}, {'id': '@2', 'active': true}],
      'history': <String, dynamic>{}, 'device': 'desktop', 'owner': '',
    });
    await refreshed.future.timeout(const Duration(seconds: 2));
    expect(connection.current?['id'], '@1');
    connection.dispose();
  });
}
