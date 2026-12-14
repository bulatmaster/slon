import 'dart:convert';
import 'dart:typed_data';
import 'package:cryptography/cryptography.dart';
import 'package:dartssh2/dartssh2.dart';

/// A newly generated key stays in memory until a pairing has succeeded.
class PairingIdentity {
  PairingIdentity._(this._keyPair, this._sshKey, this.publicKey);
  final SimpleKeyPair _keyPair;
  final OpenSSHEd25519KeyPair _sshKey;
  final String publicKey;

  static Future<PairingIdentity> generate() async {
    final keyPair = await Ed25519().newKeyPair();
    final private = await keyPair.extractPrivateKeyBytes();
    final public = (await keyPair.extractPublicKey()).bytes;
    final sshKey = OpenSSHEd25519KeyPair(Uint8List.fromList(public),
        Uint8List.fromList([...private, ...public]), 'slon-device');
    return PairingIdentity._(keyPair, sshKey,
        'ssh-ed25519 ${base64Encode(sshKey.toPublicKey().encode())}');
  }

  String get privateKeyPem => _sshKey.toPem();

  Future<String> signChallenge(String challenge) async {
    final bytes = base64Url.decode(base64Url.normalize(challenge));
    if (bytes.length != 32) throw const FormatException('Invalid challenge');
    final signature = await Ed25519().sign(bytes, keyPair: _keyPair);
    return base64Url.encode(signature.bytes).replaceAll('=', '');
  }

  Future<String> confirmationCode(String secret, String challenge) async {
    final secretBytes = base64Url.decode(base64Url.normalize(secret));
    final challengeBytes = base64Url.decode(base64Url.normalize(challenge));
    if (secretBytes.length != 32 || challengeBytes.length != 32) {
      throw const FormatException('Invalid invitation');
    }
    final digest = await Sha256().hash([...secretBytes, ...challengeBytes, ...utf8.encode(publicKey)]);
    var number = BigInt.zero;
    for (final byte in digest.bytes.take(8)) {
      number = (number << 8) | BigInt.from(byte);
    }
    return (number % BigInt.from(1000000)).toString().padLeft(6, '0');
  }
}
