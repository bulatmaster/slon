import 'dart:convert';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'pairing_client.dart';
import 'pairing_probe.dart';

const _pendingKey = 'pending-pairing';
const _connectionKey = 'connection';

Future<void> discardPendingPairing(FlutterSecureStorage storage) =>
    storage.delete(key: _pendingKey);

/// Keep the key if the host cannot confirm cancellation or already committed it.
Future<void> cancelPendingPairing(FlutterSecureStorage storage) async {
  final raw = await storage.read(key: _pendingKey);
  if (raw == null) return;
  final pending = Map<String, dynamic>.from(jsonDecode(raw) as Map);
  final invitation = PairingInvitation.parse(pending['invitation'] as String);
  final result = await PairingClient(invitation).post('cancel', {});
  if (result['cancelled'] != true || result['committed'] != false) {
    throw StateError('Компьютер уже подтвердил устройство');
  }
  await storage.delete(key: _pendingKey);
}

Future<Map<String, dynamic>?> pendingPairingProfile(FlutterSecureStorage storage) async {
  final raw = await storage.read(key: _pendingKey);
  if (raw == null) return null;
  final pending = Map<String, dynamic>.from(jsonDecode(raw) as Map);
  return Map<String, dynamic>.from(pending['profile'] as Map);
}

/// Store the verified key before confirming it, so a lost response cannot lose it.
Future<void> savePendingPairing(FlutterSecureStorage storage, String invitation,
    Map<String, dynamic> profile) async {
  if (await storage.read(key: _pendingKey) != null) {
    throw StateError('Предыдущее подключение ещё ожидает подтверждения');
  }
  await storage.write(key: _pendingKey, value: jsonEncode({
    'invitation': invitation, 'profile': profile, 'created': DateTime.now().millisecondsSinceEpoch,
  }));
}

Future<void> completePendingPairing(FlutterSecureStorage storage) async {
  final raw = await storage.read(key: _pendingKey);
  if (raw == null) return;
  final pending = Map<String, dynamic>.from(jsonDecode(raw) as Map);
  final profile = Map<String, dynamic>.from(pending['profile'] as Map);
  final invitation = PairingInvitation.parse(pending['invitation'] as String);
  try {
    final result = await PairingClient(invitation).post('ack', {});
    if (result['ok'] != true) {
      throw const FormatException('Подтверждение привязки не получено');
    }
  } catch (_) {
    // An acknowledgement response can be lost. Once the provisional helper
    // must have expired, a working SSH key proves that it was committed.
    final created = DateTime.fromMillisecondsSinceEpoch(pending['created'] as int);
    if (DateTime.now().difference(created) < const Duration(seconds: 160)) rethrow;
    await probePairedSsh(profile);
  }
  await storage.write(key: _connectionKey, value: jsonEncode(profile));
  await storage.delete(key: _pendingKey);
}
