import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'connection.dart';
import 'package:flutter/services.dart';
import 'vte_surface.dart';

/// Desktop talks to local processes. tmux keeps jobs alive when the UI closes.
class LocalConnection extends SlonConnection {
  Process? _pty;
  int _cols = 80, _rows = 24;
  final _clipboard = ClipboardWrites((text) => Clipboard.setData(ClipboardData(text: text)));

  void resizeVte(int cols, int rows) {
    if (cols < 1 || rows < 1 || (_cols == cols && _rows == rows)) return;
    _cols = cols;
    _rows = rows;
    _write({'resize': [cols, rows]});
  }

  void vteInput(Uint8List bytes) {
    if (controlling) _write({'input': base64Encode(bytes)});
  }
  Timer? _timer;
  ServerSocket? _eventServer;
  String? _eventPath;
  int _epoch = 0;
  int _refreshSerial = 0;
  int _lastEvent = 0;
  bool _refreshing = false;
  bool _eventRefreshing = false, _eventPending = false;
  final String root;
  LocalConnection({String? root}) : root = root ?? Platform.environment['SLON_REPO'] ?? Directory.current.parent.path;
  Future<String?> readLegacyGrouping() async {
    // Read a previous preference only while the existing keyring is unlocked;
    // a display setting must never cause a keyring creation or unlock prompt.
    try {
      final status = await Process.run('gdbus', ['call', '--session', '--dest', 'org.freedesktop.secrets',
        '--object-path', '/org/freedesktop/secrets/aliases/default', '--method',
        'org.freedesktop.DBus.Properties.Get', 'org.freedesktop.Secret.Collection', 'Locked'])
          .timeout(const Duration(seconds: 2));
      if (status.exitCode == 0 && (status.stdout as String).trim() == '(<false>,)') {
        return await SlonConnection.storage.read(key: 'sidebar-grouping');
      }
    } catch (_) {}
    return null;
  }
  @override
  Future<void> load() async { profile = {'mode': 'local'}; emit(); }
  void _write(Map<String, dynamic> data) {
    final process = _pty;
    if (process != null) process.stdin.writeln(jsonEncode(data));
  }
  @override
  void writeTerminalOutput(String value) {
    if (controlling) {
      _write({'input': base64Encode(utf8.encode(value))});
    }
  }
  @override
  Future<Map<String, dynamic>> command(String action, {String? id, String? name, String? tag}) async {
    final request = base64Url.encode(utf8.encode(jsonEncode({
      'action': action, 'token': token, 'id': id, 'name': name, 'tag': tag,
    })));
    final process = await Process.start('/usr/bin/python3', ['$root/server/slon.py', 'api', request],
      environment: {'SSH_ORIGINAL_COMMAND': ''});
    try {
      final results = await Future.wait([
        process.stdout.transform(utf8.decoder).join(),
        process.stderr.transform(utf8.decoder).join(),
        process.exitCode,
      ]).timeout(Duration(seconds: action == 'sleep' || action == 'wake' ? 190 : 15));
      if (results[2] != 0) throw StateError('Локальный сервер: ${results[1]}');
      final data = jsonDecode(results[0] as String) as Map<String, dynamic>;
      if (data['error'] != null) throw StateError('${data['error']}');
      return Map<String, dynamic>.from(data['result']);
    } finally { process.kill(); }
  }
  @override
  Future<void> refresh() async {
    final epoch = _epoch, serial = ++_refreshSerial;
    final result = await command('list');
    if (epoch != _epoch || serial != _refreshSerial) return;
    final updated = (result['windows'] as List).map((w) => Map<String, dynamic>.from(w)).toList();
    final target = previewTarget ?? keyboardTarget;
    if (target != null && updated.any((row) => row['id'] == target)) {
      for (final row in updated) { row['active'] = row['id'] == target; }
    }
    windows = updated;
    sessionHistory = Map<String, dynamic>.from(result['history']);
    recentWindows = (result['recent'] as List? ?? []).whereType<String>().toList();
    activeDevice = result['device'] ?? 'desktop';
    if (connected && result['owner'] != token) controlling = false;
    emit();
  }

  Future<void> startWindowEvents(int epoch) async {
    final runtime = Platform.environment['XDG_RUNTIME_DIR'];
    if (runtime == null || runtime.isEmpty) return;
    try {
      final directory = Directory('$runtime/slon-desktop-events');
      await directory.create(recursive: true);
      final path = '${directory.path}/$pid-${Random.secure().nextInt(1 << 32)}.sock';
      final server = await ServerSocket.bind(InternetAddress(path, type: InternetAddressType.unix), 0);
      if (epoch != _epoch) { await server.close(); await File(path).delete(); return; }
      _eventPath = path;
      _eventServer = server;
      server.listen((socket) {
        socket.cast<List<int>>().transform(utf8.decoder).transform(const LineSplitter()).listen((line) {
          final match = RegExp(r'^(\d+) (@\d+)$').firstMatch(line);
          if (match == null || epoch != _epoch || !connected) return;
          final timestamp = int.tryParse(match[1]!);
          if (timestamp == null || timestamp <= _lastEvent) return;
          _lastEvent = timestamp;
          _refreshSerial++; // Ignore a snapshot taken before this event.
          if (previewTarget == null && keyboardTarget == null) showActiveWindow(match[2]!);
          _eventPending = true;
          if (!_eventRefreshing) unawaited(refreshAfterEvent(epoch));
        }, onError: (Object _) {}, onDone: socket.destroy);
      }, onError: (Object _) {});
    } catch (_) {
      // The regular poll remains available if desktop events are unavailable.
    }
  }

  Future<void> refreshAfterEvent(int epoch) async {
    _eventRefreshing = true;
    try {
      while (_eventPending && connected && epoch == _epoch) {
        _eventPending = false;
        try { await refresh(); } catch (_) { /* The regular poll retries. */ }
      }
    } finally { _eventRefreshing = false; }
  }
  @override
  Future<void> connect() async {
    if (busy) return;
    disconnect(notify: false);
    final epoch = _epoch;
    busy = true;
    message = 'Открываю локальные сессии…';
    emit();
    try {
      final ensure = await Process.run('/usr/bin/python3', ['$root/server/slon.py', 'ensure-local'],
        environment: {'SSH_ORIGINAL_COMMAND': ''});
      if (ensure.exitCode != 0) throw StateError('${ensure.stderr}');
      await refresh();
      if (epoch != _epoch) return;
      connected = true;
      route = 'Этот компьютер';
      await takeControl();
      await startWindowEvents(epoch);
      _timer = Timer.periodic(const Duration(seconds: 1), (_) async {
        if (_refreshing || epoch != _epoch) return;
        _refreshing = true;
        try {
          await refresh();
        } catch (e) {
          if (epoch == _epoch) { message = '$e'; emit(); }
        } finally { _refreshing = false; }
      });
    } catch (e) {
      if (epoch == _epoch) { disconnect(notify: false); message = '$e'; }
    } finally { if (epoch == _epoch || !connected) { busy = false; emit(); } }
  }
  @override
  Future<void> takeControl() async {
    if (!connected || takingControl) return;
    takingControl = true;
    final epoch = _epoch;
    final old = _pty;
    _pty = null;
    await old?.stdin.close();
    try {
      token = List.generate(32, (_) => Random.secure().nextInt(16).toRadixString(16)).join();
      final process = await Process.start('/usr/bin/python3', ['$root/server/local_pty.py', token,
        '$_cols', '$_rows']);
      if (epoch != _epoch) { await process.stdin.close(); return; }
      _pty = process;
      process.stdin.done.catchError((Object _) {});
      _clipboard.reset();
      unawaited(vteChannel.invokeMethod<void>('vteReset'));
      _write({'resize': [_cols, _rows]});
      process.stdout.transform(utf8.decoder).transform(const LineSplitter()).listen((line) {
        if (_pty != process || !controlling) return;
        final bytes = base64Decode(jsonDecode(line)['output']);
        _clipboard.add(bytes);
        unawaited(vteChannel.invokeMethod<void>('vteFeed', bytes));
      });
      process.stderr.transform(utf8.decoder).listen((error) {
        if (_pty == process) { message = error; emit(); }
      });
      process.exitCode.then((_) {
        if (_pty == process) { _pty = null; controlling = false; emit(); }
      });
      controlling = true;
      activeDevice = 'desktop';
      message = 'Этот компьютер';
      emit();
    } finally { takingControl = false; }
  }
  @override
  Future<void> pasteDictation(String text, String id) async {
    if (controlling && current?['id'] == id) await vteChannel.invokeMethod<void>('vtePaste', text);
  }
  @override
  void disconnect({bool notify = true}) {
    _epoch++;
    _timer?.cancel();
    _timer = null;
    final eventServer = _eventServer;
    _eventServer = null;
    unawaited(eventServer?.close() ?? Future<void>.value());
    final eventPath = _eventPath;
    _eventPath = null;
    if (eventPath != null) unawaited(File(eventPath).delete().catchError((Object _) => File(eventPath)));
    _eventPending = false;
    _lastEvent = 0;
    final process = _pty;
    _pty = null;
    unawaited(process?.stdin.close().catchError((Object _) {}) ?? Future<void>.value());
    super.disconnect(notify: notify);
  }
}
