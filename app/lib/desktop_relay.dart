import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:material_ui/material_ui.dart';
import 'desktop_helpers.dart';

class DesktopRelayDialog extends StatefulWidget {
  const DesktopRelayDialog({super.key, required this.root, this.ensureHelpers = ensureDesktopPairingHelpers});
  final String root;
  final Future<void> Function(String) ensureHelpers;
  @override
  State<DesktopRelayDialog> createState() => _DesktopRelayDialogState();
}

class _DesktopRelayDialogState extends State<DesktopRelayDialog> {
  final host = TextEditingController();
  final user = TextEditingController(text: 'root');
  final port = TextEditingController(text: '22');
  final identity = TextEditingController();
  final password = TextEditingController();
  final sudoPassword = TextEditingController();
  final remotePort = TextEditingController(text: '22058');
  Map<String, dynamic>? scanned;
  Process? process;
  bool busy = false, done = false, clearPassword = false;
  String? status;
  String currentServer = File('/etc/systemd/system/caravan-reverse-ssh.service').existsSync() ? 'Caravan' : 'не настроен';

  @override
  void initState() {
    super.initState();
    final home = Platform.environment['HOME'];
    if (home != null) {
      File('$home/.config/slon/relay.json').readAsString().then((text) {
        final value = jsonDecode(text) as Map<String, dynamic>;
        if (mounted) {
          setState(() {
          final target = value['target'] as String? ?? '';
          currentServer = target;
          final separator = target.indexOf('@');
          if (host.text.isEmpty && user.text == 'root' && port.text == '22' &&
              remotePort.text == '22058' && identity.text.isEmpty && separator > 0) {
            user.text = target.substring(0, separator);
            host.text = target.substring(separator + 1);
            if (value['port'] != null) port.text = '${value['port']}';
            if (value['remotePort'] != null) remotePort.text = '${value['remotePort']}';
            if (identity.text.isEmpty) identity.text = value['identity'] as String? ?? '';
          }
          });
        }
      }).catchError((Object _) {});
    }
  }

  @override
  void dispose() {
    // Let an active setup finish its rollback rather than killing it midway.
    for (final controller in [host, user, port, identity, password, sudoPassword, remotePort]) { controller.dispose(); }
    super.dispose();
  }

  Map<String, dynamic> request() => {
    'host': host.text.trim(), 'user': user.text.trim(), 'port': int.parse(port.text),
    'identity': identity.text.trim(), 'remotePort': int.parse(remotePort.text),
    if (!clearPassword && password.text.isNotEmpty) 'password': password.text,
    if (clearPassword) 'clearPassword': true,
    if (sudoPassword.text.isNotEmpty) 'sudoPassword': sudoPassword.text,
    if (scanned != null) 'key': scanned!['key'],
    if (scanned != null) 'fingerprint': scanned!['fingerprint'],
  };

  Future<void> run(String action) async {
    if (busy) return;
    Map<String, dynamic> data;
    try { data = request(); } catch (_) {
      setState(() => status = 'Проверьте адрес и номера портов');
      return;
    }
    if (action == 'scan') {
      data.remove('password');
      data.remove('sudoPassword');
    }
    setState(() { busy = true; status = action == 'scan' ? 'Проверяю ключ сервера…' : 'Подключаюсь к серверу…'; });
    try {
      if (action == 'apply') await widget.ensureHelpers(widget.root);
      final child = await Process.start('/usr/bin/python3', ['${widget.root}/server/relay_setup_cli.py', action, widget.root]);
      process = child;
      child.stdin.writeln(jsonEncode(data));
      await child.stdin.close();
      var gotResult = false;
      final errors = child.stderr.transform(utf8.decoder).join();
      await for (final line in child.stdout.transform(utf8.decoder).transform(const LineSplitter())) {
        final event = jsonDecode(line) as Map<String, dynamic>;
        if (!mounted) continue;
        setState(() {
          switch (event['event']) {
            case 'scan':
              scanned = event;
              status = 'Сверьте отпечаток ключа сервера перед подключением';
              gotResult = true;
            case 'progress':
              status = event['message'] as String?;
            case 'done':
              done = true;
              gotResult = true;
              currentServer = '${user.text.trim()}@${host.text.trim()}';
              password.clear();
              sudoPassword.clear();
              status = 'Сервер настроен. Новые телефоны будут подключаться через него.';
            case 'error':
              status = 'Не удалось настроить сервер. ${event['message'] ?? ''}';
          }
        });
      }
      final exit = await child.exitCode;
      await errors;
      if (mounted && exit != 0 && !gotResult && status == null) {
        setState(() => status = 'Не удалось настроить сервер');
      }
    } catch (_) {
      if (mounted) setState(() => status = 'Не удалось запустить настройку сервера');
    } finally {
      process = null;
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => PopScope(
    canPop: !busy,
    child: AlertDialog(
      title: const Text('Сервер для подключения'),
      content: SizedBox(width: 480, child: SingleChildScrollView(child: Column(
        mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Текущий сервер: $currentServer'),
          const SizedBox(height: 8),
          const Text('Укажите SSH-доступ к серверу. Для настройки нужны root или доступ через sudo. SLON проверит туннель, прежде чем выбрать новый сервер.'),
          const SizedBox(height: 12),
          TextField(controller: host, enabled: !busy && !done, decoration: const InputDecoration(labelText: 'Адрес сервера'),
            onChanged: (_) => setState(() => scanned = null)),
          const SizedBox(height: 12),
          Row(children: [
            Expanded(child: TextField(controller: user, enabled: !busy && !done,
              decoration: const InputDecoration(labelText: 'Пользователь SSH'))),
            const SizedBox(width: 12),
            SizedBox(width: 100, child: TextField(controller: port, enabled: !busy && !done,
              keyboardType: TextInputType.number, decoration: const InputDecoration(labelText: 'SSH-порт'),
              onChanged: (_) => setState(() => scanned = null))),
          ]),
          const SizedBox(height: 12),
          TextField(controller: identity, enabled: !busy && !done,
            decoration: const InputDecoration(labelText: 'Путь к SSH-ключу', hintText: 'Пусто - ключи SSH или агент')),
          const SizedBox(height: 12),
          TextField(controller: password, enabled: !busy && !done && !clearPassword, obscureText: true,
            autocorrect: false, enableSuggestions: false,
            decoration: const InputDecoration(labelText: 'Пароль SSH', hintText: 'Пусто - использовать сохранённый пароль или SSH-ключ')),
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Использовать SSH-ключ вместо сохранённого пароля'),
            value: clearPassword,
            onChanged: busy || done ? null : (value) => setState(() => clearPassword = value ?? false),
            controlAffinity: ListTileControlAffinity.leading,
          ),
          const SizedBox(height: 6),
          const Text('Пароль хранится в системной связке ключей и шифруется для запуска туннеля после перезагрузки.',
            style: TextStyle(fontSize: 12, color: Colors.white70)),
          const SizedBox(height: 12),
          TextField(controller: sudoPassword, enabled: !busy && !done, obscureText: true,
            autocorrect: false, enableSuggestions: false,
            decoration: const InputDecoration(labelText: 'Пароль sudo', hintText: 'Если отличается от пароля SSH')),
          const SizedBox(height: 12),
          TextField(controller: remotePort, enabled: !busy && !done, keyboardType: TextInputType.number,
            decoration: const InputDecoration(labelText: 'Порт туннеля на сервере')),
          if (scanned != null) ...[
            const SizedBox(height: 16), const Text('Отпечаток SSH-сервера'),
            SelectableText('${scanned!['fingerprint']}', style: const TextStyle(fontFamily: 'monospace')),
          ],
          if (status != null) Padding(padding: const EdgeInsets.only(top: 16), child: Text(status!)),
          if (busy) const Padding(padding: EdgeInsets.only(top: 12), child: LinearProgressIndicator()),
        ]))),
      actions: [
        TextButton(onPressed: busy ? null : () => Navigator.pop(context), child: Text(done ? 'Готово' : 'Отмена')),
        if (!done && scanned == null) FilledButton(onPressed: busy ? null : () => run('scan'), child: const Text('Проверить сервер')),
        if (!done && scanned != null) FilledButton(onPressed: busy ? null : () => run('apply'), child: const Text('Подтвердить и настроить')),
      ],
    ),
  );
}
