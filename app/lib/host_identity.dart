import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:crypto/crypto.dart' as hashes;
import 'package:cryptography/cryptography.dart';

const _namespace = 'slon-host-identity-v1';
const _domain = 'SLON host identity v1\u0000';

class _Reader {
  _Reader(this.bytes);
  final Uint8List bytes;
  int offset = 0;
  int uint32() {
    if (offset + 4 > bytes.length) throw const FormatException('Invalid SSH signature');
    final value = ByteData.sublistView(bytes, offset, offset + 4).getUint32(0);
    offset += 4;
    return value;
  }
  Uint8List field() {
    final size = uint32();
    if (size > 2048 || offset + size > bytes.length) throw const FormatException('Invalid SSH signature');
    final value = Uint8List.sublistView(bytes, offset, offset + size);
    offset += size;
    return value;
  }
  void end() {
    if (offset != bytes.length) throw const FormatException('Invalid SSH signature');
  }
}

List<int> _field(List<int> value) {
  final length = ByteData(4)..setUint32(0, value.length);
  return [...length.buffer.asUint8List(), ...value];
}

/// Verify an OpenSSH SSHSIG against the previously pinned SSH host key.
Future<bool> verifyHostSignature(String armored, List<int> nonce, String fingerprint) async {
  if (nonce.length != 32 || armored.length > 2048 ||
      !RegExp(r'^SHA256:[A-Za-z0-9+/]{43}$').hasMatch(fingerprint)) {
    return false;
  }
  try {
    final match = RegExp(r'^-----BEGIN SSH SIGNATURE-----\n([A-Za-z0-9+/=\n]+)-----END SSH SIGNATURE-----\n?$')
        .firstMatch(armored);
    if (match == null) return false;
    final blob = Uint8List.fromList(base64.decode(match[1]!.replaceAll('\n', '')));
    if (blob.length < 10 || utf8.decode(blob.sublist(0, 6)) != 'SSHSIG') return false;
    final reader = _Reader(Uint8List.sublistView(blob, 6));
    if (reader.uint32() != 1) return false;
    final publicWire = reader.field();
    final namespace = reader.field();
    final reserved = reader.field();
    final algorithm = reader.field();
    final signatureWire = reader.field();
    reader.end();
    if (utf8.decode(namespace) != _namespace || reserved.isNotEmpty || utf8.decode(algorithm) != 'sha512') return false;
    final actualFingerprint = 'SHA256:${base64.encode(hashes.sha256.convert(publicWire).bytes).replaceAll('=', '')}';
    if (actualFingerprint != fingerprint) return false;
    final publicReader = _Reader(publicWire);
    if (utf8.decode(publicReader.field()) != 'ssh-ed25519') return false;
    final publicKey = publicReader.field();
    publicReader.end();
    final signatureReader = _Reader(signatureWire);
    if (utf8.decode(signatureReader.field()) != 'ssh-ed25519') return false;
    final signature = signatureReader.field();
    signatureReader.end();
    if (publicKey.length != 32 || signature.length != 64) return false;
    final digest = hashes.sha512.convert([...utf8.encode(_domain), ...nonce]).bytes;
    final signed = <int>[...utf8.encode('SSHSIG'), ..._field(namespace), ..._field(reserved),
      ..._field(algorithm), ..._field(digest)];
    return await Ed25519().verify(signed,
      signature: Signature(signature, publicKey: SimplePublicKey(publicKey, type: KeyPairType.ed25519)));
  } catch (_) {
    return false;
  }
}

/// Ask a discovered LAN endpoint to prove possession of the pinned host key.
Future<bool> verifyLocalHostIdentity(String host, int port, String fingerprint,
    {bool Function()? cancelled}) async {
  final random = Random.secure();
  final nonce = List<int>.generate(32, (_) => random.nextInt(256));
  final socket = await Socket.connect(host, port, timeout: const Duration(seconds: 2));
  try {
    if (cancelled?.call() == true) return false;
    socket.write('${jsonEncode({'action': 'identity', 'nonce': base64Url.encode(nonce).replaceAll('=', '')})}\n');
    await socket.flush().timeout(const Duration(seconds: 2));
    final bytes = BytesBuilder(copy: false);
    final result = Completer<String>();
    late StreamSubscription<List<int>> subscription;
    subscription = socket.listen((chunk) {
      if (result.isCompleted) return;
      final end = chunk.indexOf(10);
      bytes.add(end < 0 ? chunk : chunk.sublist(0, end));
      if (bytes.length > 4096) {
        result.completeError(const FormatException('Host response too large'));
      } else if (end >= 0) {
        try {
          final response = jsonDecode(utf8.decode(bytes.takeBytes()));
          if (response is! Map || response['signature'] is! String) throw const FormatException('Invalid host response');
          result.complete(response['signature'] as String);
        } catch (error, stack) { result.completeError(error, stack); }
      }
    }, onError: (Object error, StackTrace stack) {
      if (!result.isCompleted) result.completeError(error, stack);
    }, onDone: () {
      if (!result.isCompleted) result.completeError(const FormatException('Incomplete host response'));
    });
    try {
      final signature = await result.future.timeout(const Duration(seconds: 7));
      return cancelled?.call() != true && await verifyHostSignature(signature, nonce, fingerprint);
    } finally { await subscription.cancel(); }
  } finally { socket.destroy(); }
}
