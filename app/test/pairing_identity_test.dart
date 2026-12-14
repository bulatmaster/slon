import 'dart:convert';
import 'package:cryptography/cryptography.dart';
import 'package:dartssh2/dartssh2.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/pairing_identity.dart';

void main() {
  test('generated key works with SSH and proves ownership', () async {
    final identity = await PairingIdentity.generate();
    final restored = SSHKeyPair.fromPem(identity.privateKeyPem).single;
    expect('ssh-ed25519 ${base64Encode(restored.toPublicKey().encode())}', identity.publicKey);
    final challenge = base64Url.encode(List.generate(32, (i) => i)).replaceAll('=', '');
    final signature = base64Url.decode(base64Url.normalize(await identity.signChallenge(challenge)));
    final wire = base64Decode(identity.publicKey.split(' ').last);
    expect(await Ed25519().verify(List.generate(32, (i) => i),
      signature: Signature(signature, publicKey: SimplePublicKey(wire.sublist(wire.length - 32), type: KeyPairType.ed25519))), isTrue);
    expect(await identity.confirmationCode(challenge, challenge), matches(RegExp(r'^\d{6}$')));
    await expectLater(identity.signChallenge('bad'), throwsFormatException);
  });
}
