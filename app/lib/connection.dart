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

import 'terminal_links.dart';
import 'address_recovery.dart';
import 'pairing_recovery.dart';
import 'phone_route.dart';
import 'host_identity.dart';

class SlonConnection extends ChangeNotifier {
  static const storage = FlutterSecureStorage();
  Map<String, dynamic>? profile;
  List<Map<String, dynamic>> windows = [];
  Map<String, dynamic> sessionHistory = const {};
  List<String> recentWindows = [];
  String? previewTarget;
  String? keyboardTarget;
  final Map<String, DateTime> _lastInputActivity = {};
  Future<void> _profileWrites = Future<void>.value();

  bool canNavigateHistory(int direction) =>
      connected && sessionHistory[direction < 0 ? 'back' : 'forward'] == true;

  final terminal = SlonTerminal(maxLines: 10000);
  SSHClient? _host, _jump;
  SSHSession? _shell, _watch;
  Timer? _poll;
  bool busy = false, connected = false, controlling = false, _polling = false;
  bool takingControl = false;
  String activeDevice = 'unknown', route = '';
  int _terminalGeneration = 0;
  String message = '', token = '';
  int _generation = 0;
  bool _disposed = false;
  void emit() {
    if (!_disposed) notifyListeners();
  }

  SlonConnection() {
    terminal.onOutput = (value) {
      if (terminal.automaticOutput) {
        writeTerminalOutput(value);
      } else {
        key(value);
      }
    };
    terminal.onResize = (w, h, pw, ph) {
      if (controlling && w > 0 && h > 0) _shell?.resizeTerminal(w, h, pw, ph);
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
    try {
      await completePendingPairing(storage);
    } catch (_) {
      // Keep the previous connection and retry recovery on the next launch.
    }
    final value = await storage.read(key: 'connection');
    if (value != null) {
      final saved = Map<String, dynamic>.from(jsonDecode(value));
      // Experimental HTTPS profiles cannot be used as SSH credentials.
      // Keep stored data until the user saves a replacement profile.
      profile = saved['mode'] == 'host' ? null : saved;
    }
    emit();
  }

  Future<void> writeProfile(Map<String, dynamic> value) =>
      storage.write(key: 'connection', value: jsonEncode(value));

  Future<void> _queueProfileWrite(Future<void> Function() action) {
    final write = _profileWrites.then((_) => action());
    _profileWrites = write.catchError((Object _) {});
    return write;
  }

  Future<void> saveProfile(Map<String, dynamic> value) => _queueProfileWrite(() async {
    await writeProfile(value);
    profile = value;
    emit();
  });

  Future<void> _saveAutomaticProfile(Map<String, dynamic> value,
      Map<String, dynamic> expected, int generation) => _queueProfileWrite(() async {
    if (generation != _generation || !identical(profile, expected)) return;
    await writeProfile(value);
    if (generation == _generation && identical(profile, expected)) {
      profile = value;
      emit();
    }
  });

  Future<void> recoverAddress(String host, int port, String key, {bool Function()? cancelled}) =>
      recoverLocalAddress(host, port, key, cancelled: cancelled);

  Future<List<InternetAddress>> lookupLocalHostname(String hostname) =>
      InternetAddress.lookup(hostname, type: InternetAddressType.IPv4);

  Future<bool> verifyDiscoveredHost(String host, int port, String fingerprint,
      {bool Function()? cancelled}) =>
      verifyLocalHostIdentity(host, port, fingerprint, cancelled: cancelled);

  bool usableLocalDiscoveryAddress(InternetAddress address) =>
      address.type == InternetAddressType.IPv4 && !address.isLoopback && !address.isMulticast &&
      address.address != '0.0.0.0';

  SSHClient _client(SSHSocket socket, String user, String fingerprint,
      {void Function()? onHostKeyMismatch, void Function()? onHostKeyVerified}) {
    if (!fingerprint.startsWith('SHA256:')) {
      socket.close();
      throw StateError('Добавь отпечаток SSH-сервера в настройках');
    }
    return SSHClient(
      socket,
      username: user,
      identities: SSHKeyPair.fromPem(profile!['privateKey'] as String),
      onVerifyHostKey: (_, received) {
        final matches = utf8.decode(received) == fingerprint;
        if (!matches) onHostKeyMismatch?.call();
        if (matches) onHostKeyVerified?.call();
        return matches;
      },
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
      final localHost = (p['localHost'] ?? '').toString();
      if (localHost.isNotEmpty) {
        Future<(bool, bool)> tryDirect(String address, {bool strict = true}) async {
          SSHClient? local;
          var hostKeyMismatch = false, hostKeyVerified = false, socketConnected = false;
          try {
            message = 'Проверка локальной сети…';
            emit();
            final direct = await SSHSocket.connect(
              address,
              int.parse('${p['localPort'] ?? 2222}'),
              timeout: const Duration(milliseconds: 1500),
            );
            socketConnected = true;
            if (_generation != generation) {
              direct.close();
              return (false, false);
            }
            local = _client(direct, p['user'], p['hostFingerprint'],
                onHostKeyMismatch: () => hostKeyMismatch = true,
                onHostKeyVerified: () => hostKeyVerified = true);
            await local.authenticated.timeout(const Duration(seconds: 3));
            if (_generation != generation) {
              local.close();
              return (false, false);
            }
            _host = local;
            route = 'Локальная сеть';
            return (false, true);
          } catch (_) {
            local?.close();
            if (_generation != generation) return (false, false);
            if (hostKeyMismatch && strict) {
              throw StateError('Отпечаток SSH-сервера в локальной сети не совпадает');
            }
            return (!socketConnected, hostKeyVerified);
          }
        }
        final (unreachable, _) = await tryDirect(localHost);
        if (_generation != generation) return;
        final recoveryPort = p['addressRecoveryPort'];
        if (unreachable && recoveryPort is int && recoveryPort > 0 && recoveryPort <= 65535) {
          var recovered = false;
          try {
            message = 'Восстановление локального подключения…';
            emit();
            await recoverAddress(localHost, recoveryPort, p['privateKey'] as String,
                cancelled: () => _generation != generation);
            recovered = true;
          } catch (_) {
            if (_generation != generation) return;
          }
          if (_generation != generation) return;
          if (recovered) await tryDirect(localHost);
        }
        if (_generation != generation) return;
        final hostname = p['localHostname'];
        if (_host == null && hostname is String &&
            RegExp(r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.local$').hasMatch(hostname)) {
          try {
            final addresses = await lookupLocalHostname(hostname)
                .timeout(const Duration(seconds: 2));
            for (final address in addresses.take(4)) {
              if (_generation != generation) return;
              if (address.address == localHost || !usableLocalDiscoveryAddress(address)) continue;
              final (_, verified) = await tryDirect(address.address, strict: false);
              if (_generation != generation) return;
              if (_host == null && recoveryPort is int && recoveryPort > 0 && recoveryPort <= 65535) {
                try {
                  final trusted = verified || await verifyDiscoveredHost(address.address, recoveryPort,
                      p['hostFingerprint'] as String, cancelled: () => _generation != generation);
                  if (_generation != generation) return;
                  if (trusted) {
                    await recoverAddress(address.address, recoveryPort, p['privateKey'] as String,
                        cancelled: () => _generation != generation);
                    if (_generation != generation) return;
                    await tryDirect(address.address, strict: false);
                  }
                } catch (_) {
                  if (_generation != generation) return;
                }
              }
              if (_host != null) {
                await _saveAutomaticProfile({...p, 'localHost': address.address}, p, generation);
                if (_generation != generation) return;
                break;
              }
            }
          } catch (_) {
            if (_generation != generation) return;
          }
        }
      }
      if (_host == null) {
        if ((p['jumpHost'] ?? '').toString().isNotEmpty) {
          final clients = await tryPhoneRelays(phoneRelayRoutes(p), (candidate) async {
            SSHClient? jump, host;
            var active = true, mismatch = false;
            Future<T> relayStep<T>(Future<T> task, String stage, {void Function(T)? closeIfCancelled}) {
              message = stage;
              emit();
              return task.then((value) {
                if (!active || _generation != generation) {
                  closeIfCancelled?.call(value);
                  throw PhoneRouteCancelled();
                }
                return value;
              }).timeout(const Duration(seconds: 12));
            }
            try {
              jump = _client(
                await relayStep(SSHSocket.connect(candidate['jumpHost'], candidate['jumpPort'],
                    timeout: const Duration(seconds: 12)), 'Соединение с сервером…',
                    closeIfCancelled: (s) => s.close()),
                candidate['jumpUser'], candidate['jumpFingerprint'], onHostKeyMismatch: () => mismatch = true);
              await relayStep(jump.authenticated, 'Авторизация на сервере…');
              final forwarded = await relayStep(jump.forwardLocal(candidate['host'], candidate['port']),
                  'Открытие туннеля к ноутбуку…', closeIfCancelled: (s) => s.close());
              host = _client(forwarded, p['user'], p['hostFingerprint'], onHostKeyMismatch: () => mismatch = true);
              await relayStep(host.authenticated, 'Авторизация на ноутбуке…');
              return (jump, host);
            } catch (_) {
              host?.close();
              jump?.close();
              if (_generation != generation) throw PhoneRouteCancelled();
              if (mismatch) throw PhoneHostKeyMismatch();
              rethrow;
            } finally {
              active = false;
            }
          });
          _jump = clients.$1;
          _host = clients.$2;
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
          _host = _client(socket, p['user'], p['hostFingerprint']);
          await step(_host!.authenticated, 'Авторизация на ноутбуке…');
        }
        route = (p['jumpHost'] ?? '').toString().isNotEmpty
            ? 'Через сервер'
            : 'Прямой SSH';
      }
      await step(refresh(), 'Загрузка вкладок…');
      connected = true;
      await step(startWatch(generation), 'Канал состояния устройств…');
      await step(takeControl(), 'Открытие терминала…');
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

  Future<void> startWatch(int generation) async {
    final watch = await _host!
        .execute('watch')
        .timeout(const Duration(seconds: 8));
    if (generation != _generation) {
      watch.close();
      return;
    }
    _watch = watch;
    watch.stdout
        .cast<List<int>>()
        .transform(utf8.decoder)
        .transform(const LineSplitter())
        .listen((line) {
          if (generation != _generation) return;
          try {
            final state = jsonDecode(line);
            final device = state['device'] ?? 'unknown';
            if (activeDevice == device) return;
            activeDevice = device;
            emit();
          } catch (_) {}
        }, onError: (_) => _lost(generation));
    watch.stderr.drain<void>();
    watch.done.then(
      (_) => _lost(generation),
      onError: (Object _) => _lost(generation),
    );
  }

  Future<void> takeControl() async {
    if (!connected || takingControl || _host == null) return;
    takingControl = true;
    final generation = _generation;
    final terminalGeneration = ++_terminalGeneration;
    _shell?.close();
    controlling = false;
    message = 'Переключаю управление на телефон…';
    emit();
    try {
      token = List.generate(
        24,
        (_) => Random.secure().nextInt(16).toRadixString(16),
      ).join();
      final shell = await _host!
          .execute(
            'terminal $token',
            pty: SSHPtyConfig(
              type: 'xterm-256color',
              width: max(20, terminal.viewWidth),
              height: max(6, terminal.viewHeight),
            ),
          )
          .then((session) {
            if (generation != _generation ||
                terminalGeneration != _terminalGeneration) {
              session.close();
              throw StateError('Переключение отменено');
            }
            return session;
          })
          .timeout(const Duration(seconds: 10));
      if (generation != _generation ||
          terminalGeneration != _terminalGeneration) {
        shell.close();
        return;
      }
      _shell = shell;
      terminal.endHyperlink();
      terminal.write('\x1b[2J\x1b[H');
      controlling = true;
      message = 'Подключено · $route';
      void ended() {
        if (generation != _generation ||
            terminalGeneration != _terminalGeneration) {
          return;
        }
        controlling = false;
        _shell = null;
        emit();
      }

      shell.stdout
          .cast<List<int>>()
          .transform(const Utf8Decoder(allowMalformed: true))
          .listen(terminal.write, onError: (_) => ended());
      shell.stderr
          .cast<List<int>>()
          .transform(const Utf8Decoder(allowMalformed: true))
          .listen(terminal.write);
      shell.done.then((_) => ended(), onError: (Object _) => ended());
    } catch (_) {
      if (generation == _generation &&
          terminalGeneration == _terminalGeneration) {
        _terminalGeneration++;
        controlling = false;
      }
      rethrow;
    } finally {
      if (generation == _generation) {
        takingControl = false;
        emit();
      }
    }
  }

  void _lost(int generation) {
    if (generation != _generation) return;
    disconnect(notify: false);
    message = 'Соединение прервано.';
    emit();
  }

  Future<Map<String, dynamic>> command(
    String action, {
    String? id,
    String? name,
    String? tag,
  }) async {
    if (_host == null) throw StateError('Сначала подключись');
    final request = base64Url.encode(
      utf8.encode(
        jsonEncode({
          'action': action,
          'token': token,
          'id': id,
          'name': name,
          'tag': tag,
        }),
      ),
    );
    final output = await _host!
        .run('api $request')
        .timeout(
          Duration(seconds: action == 'sleep' || action == 'wake' ? 190 : 10),
        );
    final data = jsonDecode(utf8.decode(output)) as Map<String, dynamic>;
    if (data['error'] != null) throw StateError(data['error']);
    return Map<String, dynamic>.from(data['result']);
  }

  Future<void> refresh() async {
    final generation = _generation;
    final result = await command('list');
    if (generation != _generation) return;
    final oldProfile = profile;
    if (oldProfile != null) {
      final withRelay = mergePhoneRoute(oldProfile, result['phoneRoute']) ?? oldProfile;
      final updated = mergePhoneLocal(withRelay, result['phoneLocal']) ?? withRelay;
      if (!identical(updated, oldProfile) && generation == _generation && identical(profile, oldProfile)) {
        try {
          await _saveAutomaticProfile(updated, oldProfile, generation);
        } catch (_) {
          // A temporary secure-storage failure must not disconnect the terminal.
        }
        if (generation != _generation) return;
      }
    }
    sessionHistory = (result['history'] as Map<String, dynamic>?) ?? const {};
    recentWindows = (result['recent'] as List? ?? []).whereType<String>().toList();
    windows = (result['windows'] as List)
        .map((e) => Map<String, dynamic>.from(e))
        .toList();
    emit();
  }

  Map<String, dynamic>? get current =>
      windows.where((w) => w['active'] == true).firstOrNull;

  void showActiveWindow(String id) {
    if (!windows.any((row) => row['id'] == id)) return;
    if (current?['id'] == id) return;
    for (final row in windows) {
      row['active'] = row['id'] == id;
    }
    emit();
  }

  Future<void> setProjectTag(String group, String tag) async {
    await command('project-tag', name: group, tag: tag);
    await refresh();
  }

  Future<void> setChatTag(String id, String tag) async {
    await command('chat-tag', id: id, tag: tag);
    await refresh();
  }

  Future<void> setSleeping(String id, bool sleeping) async {
    await command(sleeping ? 'sleep' : 'wake', id: id);
    await refresh();
  }

  Future<void> act(String action, {String? id, String? name}) async {
    if (!controlling) await takeControl();
    // execute() confirms SSH channel creation before tmux publishes its owner.
    for (var attempt = 0; attempt < 20; attempt++) {
      final state = await command('list');
      if (state['owner'] == token) break;
      await Future<void>.delayed(const Duration(milliseconds: 100));
    }
    await command(action, id: id ?? current?['id'], name: name);
    await refresh();
  }

  Future<void> attachImage(Uint8List bytes, String id) async {
    await _upload('image', bytes, id, const Duration(seconds: 95));
  }

  Future<void> pasteDictation(String text, String id) async {
    await _upload('paste', utf8.encode(text), id, const Duration(seconds: 10));
  }

  Future<String> transcribe(Uint8List recording) async {
    final data = await _upload(
      'speech',
      recording,
      null,
      const Duration(seconds: 105),
    );
    return data['text'] as String;
  }

  Future<Map<String, dynamic>> _upload(
    String command,
    Uint8List bytes,
    String? id,
    Duration timeout,
  ) async {
    final host = _host;
    if (!controlling || host == null) throw StateError('Сначала подключись');
    final metadata = base64Url.encode(
      utf8.encode(jsonEncode({'token': token, 'id': id, 'size': bytes.length})),
    );
    final upload = await host.execute('$command $metadata').timeout(timeout);
    try {
      final output = upload.stdout
          .cast<List<int>>()
          .transform(utf8.decoder)
          .join();
      final errors = upload.stderr.drain<void>();
      upload.stdin.add(bytes);
      final (reply, _, _) = await (
        output,
        errors,
        upload.stdin.close(),
      ).wait.timeout(timeout);
      final response = jsonDecode(reply);
      if (response['error'] != null) throw StateError(response['error']);
      return Map<String, dynamic>.from(response['result']);
    } finally {
      upload.close();
    }
  }

  void send(String text) {
    if (!controlling) return;
    terminal.paste(text);
    terminal.keyInput(TerminalKey.enter);
  }

  void key(String value) {
    if (controlling) {
      writeTerminalOutput(value);
      recordTerminalInput(value);
    }
  }

  void writeTerminalOutput(String value) {
    if (controlling) _shell?.stdin.add(utf8.encode(value));
  }

  void recordTerminalInput(String value) {
    final id = current?['id'] as String?;
    if (!connected || !controlling || value.isEmpty || id == null) return;
    final now = DateTime.now();
    final previous = _lastInputActivity[id];
    if (previous != null && now.difference(previous) < const Duration(seconds: 1)) return;
    _lastInputActivity[id] = now;
    unawaited(command('input-activity', id: id).catchError((Object _) => <String, dynamic>{}));
  }

  void disconnect({bool notify = true}) {
    _generation++;
    busy = false;
    takingControl = false;
    controlling = false;
    _terminalGeneration++;
    _watch?.close();
    _watch = null;
    _poll?.cancel();
    _poll = null;
    _shell?.close();
    _shell = null;
    _host?.close();
    _jump?.close();
    _host = null;
    _jump = null;
    connected = false;
    message = '';
    if (notify) emit();
  }

  @override
  void dispose() {
    _disposed = true;
    disconnect(notify: false);
    super.dispose();
  }
}
