import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:dartssh2/dartssh2.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:path_provider/path_provider.dart';
import 'package:xterm/xterm.dart';

class SlonConnection extends ChangeNotifier {
  static const storage = FlutterSecureStorage();
  Map<String, dynamic>? profile;
  List<Map<String, dynamic>> windows = [];
  final terminal = Terminal(maxLines: 10000);
  SSHClient? _host, _jump;
  SSHSession? _shell;
  Timer? _poll;
  bool busy = false, connected = false, _polling = false;
  String message = 'Твои сессии, где бы ты ни был', token = '';
  int _generation = 0;
  bool _disposed = false;
  void emit() {
    if (!_disposed) notifyListeners();
  }

  SlonConnection() {
    terminal.onOutput = (data) {
      if (connected) _shell?.stdin.add(utf8.encode(data));
    };
    terminal.onResize = (w, h, pw, ph) {
      if (connected && w > 0 && h > 0) _shell?.resizeTerminal(w, h, pw, ph);
    };
  }

  Future<void> load() async {
    // Private one-time provisioning; credentials are never bundled in the APK.
    final directory = Platform.isAndroid
        ? await const MethodChannel('slon/platform')
              .invokeMethod<String>('supportDirectory')
        : (await getApplicationSupportDirectory()).path;
    if (directory == null) {
      throw StateError('Private app directory unavailable');
    }
    final file = File('$directory/slon-bootstrap.json');
    if (await file.exists()) {
      await saveProfile(
        Map<String, dynamic>.from(jsonDecode(await file.readAsString())),
      );
      await file.delete();
    }
    final value = await storage.read(key: 'connection');
    if (value != null) profile = Map<String, dynamic>.from(jsonDecode(value));
    emit();
  }

  Future<void> saveProfile(Map<String, dynamic> value) async {
    await storage.write(key: 'connection', value: jsonEncode(value));
    profile = value;
    emit();
  }

  SSHClient _client(SSHSocket socket, String user, String fingerprint) {
    if (!fingerprint.startsWith('SHA256:')) {
      socket.close();
      throw StateError('Добавь отпечаток SSH-сервера в настройках');
    }
    return SSHClient(
      socket,
      username: user,
      identities: SSHKeyPair.fromPem(profile!['privateKey'] as String),
      onVerifyHostKey: (_, received) => utf8.decode(received) == fingerprint,
      keepAliveInterval: const Duration(seconds: 15),
    );
  }

  Future<void> connect() async {
    if (busy || profile == null) return;
    disconnect(notify: false);
    final generation = _generation;
    busy = true;
    Future<T> step<T>(
      Future<T> task,
      String stage, {
      void Function(T)? closeIfCancelled,
    }) {
      message = stage;
      emit();
      return task
          .then((value) {
            if (_generation != generation) {
              closeIfCancelled?.call(value);
              throw StateError('Подключение отменено');
            }
            return value;
          })
          .timeout(
            const Duration(seconds: 12),
            onTimeout: () => throw TimeoutException(stage),
          );
    }

    message = 'Подключение по SSH…';
    emit();
    try {
      final p = profile!;
      SSHSocket socket;
      if ((p['jumpHost'] ?? '').toString().isNotEmpty) {
        _jump = _client(
          await step(
            SSHSocket.connect(
              p['jumpHost'],
              int.parse('${p['jumpPort'] ?? 22}'),
              timeout: const Duration(seconds: 12),
            ),
            'Соединение с сервером…',
            closeIfCancelled: (s) => s.close(),
          ),
          p['jumpUser'],
          p['jumpFingerprint'],
        );
        await step(_jump!.authenticated, 'Авторизация на сервере…');
        socket = await step(
          _jump!.forwardLocal(p['host'], int.parse('${p['port']}')),
          'Открытие туннеля к ноутбуку…',
          closeIfCancelled: (s) => s.close(),
        );
      } else {
        socket = await step(
          SSHSocket.connect(
            p['host'],
            int.parse('${p['port']}'),
            timeout: const Duration(seconds: 12),
          ),
          'Соединение с ноутбуком…',
          closeIfCancelled: (s) => s.close(),
        );
      }
      _host = _client(socket, p['user'], p['hostFingerprint']);
      await step(_host!.authenticated, 'Авторизация на ноутбуке…');
      await step(refresh(), 'Загрузка вкладок…');
      final random = Random.secure();
      token = List.generate(
        24,
        (_) => random.nextInt(16).toRadixString(16),
      ).join();
      terminal.write('\x1b[2J\x1b[H');
      _shell = await step(
        _host!.execute(
          'terminal $token',
          pty: SSHPtyConfig(
            type: 'xterm-256color',
            width: max(20, terminal.viewWidth),
            height: max(6, terminal.viewHeight),
          ),
        ),
        'Открытие терминала…',
        closeIfCancelled: (s) => s?.close(),
      );
      connected = true;
      message = 'Подключено';
      _shell!.stdout
          .cast<List<int>>()
          .transform(const Utf8Decoder(allowMalformed: true))
          .listen(terminal.write, onError: (_) => _lost(generation));
      _shell!.stderr
          .cast<List<int>>()
          .transform(const Utf8Decoder(allowMalformed: true))
          .listen(terminal.write);
      _shell!.done.then(
        (_) => _lost(generation),
        onError: (Object _) => _lost(generation),
      );
      _poll = Timer.periodic(const Duration(seconds: 2), (_) async {
        if (_polling || !connected) return;
        _polling = true;
        try {
          await refresh();
        } catch (_) {
          _lost(generation);
        } finally {
          _polling = false;
        }
      });
    } catch (e) {
      if (_generation == generation) {
        disconnect(notify: false);
        message = e is TimeoutException
            ? 'Нет ответа: ${e.message} Проверь туннель и повтори подключение.'
            : 'Не удалось подключиться: $e';
        emit();
      }
    } finally {
      if (_generation == generation) {
        busy = false;
        emit();
      }
    }
  }

  void _lost(int generation) {
    if (generation != _generation) return;
    disconnect(notify: false);
    message =
        'Соединение закрыто. Сессии сохранены — можно подключиться снова.';
    emit();
  }

  Future<Map<String, dynamic>> command(
    String action, {
    String? id,
    String? name,
  }) async {
    if (_host == null) throw StateError('Сначала подключись');
    final request = base64Url.encode(
      utf8.encode(
        jsonEncode({'action': action, 'token': token, 'id': id, 'name': name}),
      ),
    );
    final output = await _host!
        .run('api $request')
        .timeout(const Duration(seconds: 10));
    final data = jsonDecode(utf8.decode(output)) as Map<String, dynamic>;
    if (data['error'] != null) throw StateError(data['error']);
    return Map<String, dynamic>.from(data['result']);
  }

  Future<void> refresh() async {
    final result = await command('list');
    windows = (result['windows'] as List)
        .map((e) => Map<String, dynamic>.from(e))
        .toList();
    emit();
  }

  Map<String, dynamic>? get current =>
      windows.where((w) => w['active'] == true).firstOrNull;
  Future<void> act(String action, {String? id, String? name}) async {
    await command(action, id: id ?? current?['id'], name: name);
    await refresh();
  }

  Future<void> attachImage(Uint8List bytes, String id) async {
    final host = _host;
    if (!connected || host == null) throw StateError('Сначала подключись');
    final metadata = base64Url.encode(
      utf8.encode(jsonEncode({'token': token, 'id': id, 'size': bytes.length})),
    );
    final upload = await host.execute('image $metadata');
    try {
      final output = upload.stdout
          .cast<List<int>>()
          .transform(utf8.decoder)
          .join();
      final errors = upload.stderr.drain<void>();
      upload.stdin.add(bytes);
      await upload.stdin.close();
      final response = jsonDecode(
        await output.timeout(const Duration(seconds: 95)),
      );
      await errors;
      if (response['error'] != null) throw StateError(response['error']);
    } finally {
      upload.close();
    }
  }

  void send(String text) {
    if (!connected) return;
    terminal.paste(text);
    terminal.keyInput(TerminalKey.enter);
  }

  void key(String value) {
    if (connected) _shell?.stdin.add(utf8.encode(value));
  }

  void disconnect({bool notify = true}) {
    _generation++;
    busy = false;
    _poll?.cancel();
    _poll = null;
    _shell?.close();
    _shell = null;
    _host?.close();
    _jump?.close();
    _host = null;
    _jump = null;
    connected = false;
    message = 'Отключено. Агенты продолжают работать.';
    if (notify) emit();
  }

  @override
  void dispose() {
    _disposed = true;
    disconnect(notify: false);
    super.dispose();
  }
}
