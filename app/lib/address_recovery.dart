import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:dartssh2/dartssh2.dart';

const _domain = 'SLON local address recovery v1\u0000';

/// Proves an existing Ed25519 key to the local recovery endpoint.
/// Successful recovery still requires a normal SSH connection with host-key
/// verification. The endpoint must be contacted only at an explicitly saved
/// local host address; it does not authenticate itself.
Future<void> recoverLocalAddress(String host, int port, String privateKeyPem,
    {bool Function()? cancelled}) async {
  final keys = SSHKeyPair.fromPem(privateKeyPem);
  if (keys.length != 1 || keys.single is! OpenSSHEd25519KeyPair) {
    throw const FormatException('Unsupported recovery key');
  }
  final key = keys.single as OpenSSHEd25519KeyPair;
  final publicKey = 'ssh-ed25519 ${base64Encode(key.toPublicKey().encode())}';

  Future<(Map<String, dynamic>, InternetAddress)> request(
      Map<String, String> body, {InternetAddress? requiredSource}) async {
    final socket = await Socket.connect(host, port, timeout: const Duration(seconds: 2));
    try {
      if (cancelled?.call() == true) throw StateError('Recovery cancelled');
      final source = socket.address;
      if (source.type != InternetAddressType.IPv4 ||
          (requiredSource != null && source.address != requiredSource.address)) {
        throw const FormatException('Local network changed during recovery');
      }
      socket.add(utf8.encode('${jsonEncode(body)}\n'));
      await socket.flush().timeout(const Duration(seconds: 2));
      final bytes = BytesBuilder(copy: false);
      final done = Completer<Map<String, dynamic>>();
      late StreamSubscription<List<int>> subscription;
      subscription = socket.listen((chunk) {
        if (done.isCompleted) return;
        final newline = chunk.indexOf(10);
        bytes.add(newline < 0 ? chunk : chunk.sublist(0, newline));
        if (bytes.length > 2048) {
          done.completeError(const FormatException('Recovery response too large'));
        } else if (newline >= 0) {
          try {
            final value = jsonDecode(utf8.decode(bytes.takeBytes()));
            if (value is! Map || value.keys.any((key) => key is! String)) {
              throw const FormatException('Invalid recovery response');
            }
            done.complete(Map<String, dynamic>.from(value));
          } catch (error, stack) {
            done.completeError(error, stack);
          }
        }
      }, onError: (Object error, StackTrace stack) {
        if (!done.isCompleted) done.completeError(error, stack);
      }, onDone: () {
        if (!done.isCompleted) done.completeError(const FormatException('Incomplete recovery response'));
      });
      try {
        return (await done.future.timeout(const Duration(seconds: 3)), source);
      } finally {
        await subscription.cancel();
      }
    } finally {
      socket.destroy();
    }
  }

  final (challenge, source) = await request({'action': 'challenge', 'key': publicKey});
  final token = challenge['token'], message = challenge['message'];
  if (token is! String || !RegExp(r'^[A-Za-z0-9_-]{43}$').hasMatch(token) ||
      message is! String || message.length > 128) {
    throw const FormatException('Invalid recovery challenge');
  }
  final nonce = base64Url.decode(base64Url.normalize(token));
  final bytes = base64Url.decode(base64Url.normalize(message));
  final prefix = utf8.encode(_domain);
  if (bytes.length != prefix.length + 4 + nonce.length) {
    throw const FormatException('Invalid recovery challenge');
  }
  // Socket.address on Android may report the destination; verify the peer
  // embedded by the server against local interfaces instead. The server also
  // binds the proof to the actual TCP peer on both requests.
  final peer = bytes.sublist(prefix.length, prefix.length + 4);
  final interfaces = await NetworkInterface.list(includeLoopback: true, type: InternetAddressType.IPv4);
  final isLocal = interfaces.expand((interface) => interface.addresses).any((address) =>
      address.rawAddress.length == 4 &&
      List.generate(4, (index) => address.rawAddress[index] == peer[index]).every((match) => match));
  final expected = <int>[...prefix, ...peer, ...nonce];
  if (!isLocal || nonce.length != 32 || bytes.length != expected.length ||
      !List.generate(bytes.length, (index) => bytes[index] == expected[index]).every((match) => match)) {
    throw const FormatException('Invalid recovery challenge');
  }
  final signature = key.sign(Uint8List.fromList(bytes)).signature;
  if (cancelled?.call() == true) throw StateError('Recovery cancelled');
  final (result, _) = await request({'action': 'prove', 'token': token,
    'signature': base64Url.encode(signature).replaceAll('=', '')}, requiredSource: source);
  if (result['ok'] != true) throw StateError('Address recovery rejected');
}
