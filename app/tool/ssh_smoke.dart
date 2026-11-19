import 'dart:io';
import 'dart:convert';
import 'package:dartssh2/dartssh2.dart';
Future<void> main(List<String> args) async {
  final p = jsonDecode(await File(args.single).readAsString());
  final keys = SSHKeyPair.fromPem(p['privateKey']);
  final jump = SSHClient(await SSHSocket.connect(p['jumpHost'], p['jumpPort']), username: p['jumpUser'], identities: keys,
    onVerifyHostKey: (_, f) => utf8.decode(f) == p['jumpFingerprint']);
  await jump.authenticated;
  final host = SSHClient(await jump.forwardLocal(p['host'], p['port']), username: p['user'], identities: keys,
    onVerifyHostKey: (_, f) => utf8.decode(f) == p['hostFingerprint']);
  try {
    await host.authenticated;
    final request=base64Url.encode(utf8.encode(jsonEncode({'action':'list'})));
    final data=jsonDecode(utf8.decode(await host.run('api $request')));
    if(data['error'] != null) throw StateError(data['error']);
    stdout.writeln('Pinned SSH jump + nested SSH + restricted API: ${data['result']['windows'].length} windows');
    final denied = utf8.decode(await host.run('sh -c id', stderr: false));
    if(denied.contains('uid=')) throw StateError('Unexpected shell access');
    var rejected = false;
    try { await jump.forwardLocal('127.0.0.1', 22); } catch (_) { rejected = true; }
    if(!rejected) throw StateError('Unexpected forwarding permission');
    stdout.writeln('Arbitrary shell and unrelated forwarding denied');
  } finally { host.close(); jump.close(); }
}
