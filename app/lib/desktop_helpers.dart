import 'dart:io';
import 'package:crypto/crypto.dart';

String desktopSetupError(String stderr) {
  final code = RegExp(r'^SLON_SETUP_ERROR=([a-z_]+)$', multiLine: true).firstMatch(stderr)?.group(1);
  return switch (code) {
    'existing_endpoint' => 'Обнаружена существующая или неполная настройка SSH SLON. Проверьте её перед продолжением.',
    'unsupported_config' => 'Существующая конфигурация SSH SLON отличается от ожидаемой и требует проверки.',
    'rollback_incomplete' => 'Не удалось остановить новую службу. Её файлы сохранены для восстановления.',
    'missing_dependency' => 'Не найдена системная утилита. Проверьте установку OpenSSH, nftables и systemd.',
    'sshd_failure' => 'Не удалось проверить SSH-сервер. Проверьте установку OpenSSH server и его конфигурацию.',
    'firewall_failure' => 'Не удалось проверить сетевые правила nftables.',
    'service_failure' => 'Не удалось запустить службу SSH SLON. Проверьте, свободен ли порт 2222, и системный журнал.',
    'host_key_failure' => 'Не удалось создать или прочитать ключ SSH-хоста.',
    'setup_failure' => 'Не удалось подготовить системные компоненты SLON.',
    _ => 'Не удалось получить системное разрешение или запустить настройку.',
  };
}

/// Installs fixed-purpose root-owned helpers after the system authorizes it.
Future<void> ensureDesktopHelpers(String root, {bool ensureEndpoint = false}) async {
  var installNeeded = false;
  final endpoint = File('/etc/ssh/sshd_config_slon');
  if (ensureEndpoint && !await endpoint.exists()) installNeeded = true;
  if (await endpoint.exists()) {
    final config = await endpoint.readAsString();
    final command = RegExp(r'^ForceCommand /usr/bin/python3 (\S+/server/slon\.py)\s*$', multiLine: true)
        .firstMatch(config);
    if (command != null && command.group(1) != '$root/server/slon.py') {
      installNeeded = true;
    }
    if (!RegExp(r'^\s*ExposeAuthInfo\s+yes\s*$', multiLine: true, caseSensitive: false).hasMatch(config)) {
      installNeeded = true;
    }
  }
  for (final name in ['device_admin.py', 'device_authorizations.py', 'ssh_policy.py',
      'address_challenge.py', 'address_policy.py', 'address_listener.py', 'address_service.py',
      'address_setup.py', 'slon-address-recovery.service',
      'relay_service_admin.py']) {
    final installed = File('/usr/local/lib/slon/$name');
    final source = File('$root/network/$name');
    if (!await source.exists()) throw StateError('Не найден системный компонент SLON');
    if (!await installed.exists() ||
        sha256.convert(await installed.readAsBytes()) != sha256.convert(await source.readAsBytes())) {
      installNeeded = true;
      break;
    }
  }
  if (!installNeeded) return;
  var user = Platform.environment['USER'] ?? '';
  if (user.isEmpty) {
    final result = await Process.run('/usr/bin/id', ['-un']);
    if (result.exitCode != 0) throw StateError('Не удалось определить пользователя');
    user = (result.stdout as String).trim();
  }
  final install = await Process.run('/usr/bin/pkexec', [
    '/usr/bin/python3', '$root/network/install.py',
    '--user', user, '--device-manager-only',
    if (ensureEndpoint) '--ensure-endpoint',
  ]);
  if (install.exitCode != 0) throw StateError(desktopSetupError(install.stderr as String));
}

Future<void> ensureDesktopPairingHelpers(String root) => ensureDesktopHelpers(root, ensureEndpoint: true);
