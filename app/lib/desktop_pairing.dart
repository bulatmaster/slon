import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'desktop_helpers.dart';
import 'package:material_ui/material_ui.dart';
import 'package:qr_flutter/qr_flutter.dart';

class DesktopPairingDialog extends StatefulWidget {
  const DesktopPairingDialog({super.key, required this.root, this.ensureHelpers = ensureDesktopPairingHelpers,
    this.addressesOverride});
  final String root;
  final Future<void> Function(String) ensureHelpers;
  final List<String>? addressesOverride;
  @override
  State<DesktopPairingDialog> createState() => _DesktopPairingDialogState();
}

class _DesktopPairingDialogState extends State<DesktopPairingDialog> {
  final addresses = <String>[];
  String? selected, qr, code, name, status;
  Process? process;
  Timer? timer;
  int remaining = 120;
  bool starting = false, preparing = false, paired = false, localOnly = false;

  @override
  void initState() {
    super.initState();
    findAddresses();
  }

  Future<void> findAddresses() async {
    try {
      if (widget.addressesOverride != null) {
        addresses.addAll(widget.addressesOverride!);
        if (mounted) setState(() { selected = addresses.firstOrNull; });
        return;
      }
      final interfaces = await NetworkInterface.list(type: InternetAddressType.IPv4);
      for (final interface in interfaces) {
        if (RegExp(r'^(lo|docker|veth|br-|tun|tap|virbr)').hasMatch(interface.name)) continue;
        for (final address in interface.addresses) {
          if (!address.isLoopback && !address.isLinkLocal && !addresses.contains(address.address)) {
            addresses.add(address.address);
          }
        }
      }
      if (!mounted) return;
      setState(() { selected = addresses.firstOrNull; if (selected == null) status = 'Локальная сеть недоступна'; });
    } catch (_) {
      if (mounted) setState(() => status = 'Не удалось определить адрес компьютера');
    }
  }

  Future<void> start() async {
    if (selected == null || starting) return;
    setState(() { starting = true; localOnly = false; status = 'Подготавливаю подключение…'; });
    try {
      await widget.ensureHelpers(widget.root);
      final child = await Process.start('/usr/bin/python3', [
        '${widget.root}/server/pairing_server.py', '--address', selected!, '--managed']);
      if (!mounted) { await child.stdin.close(); return; }
      process = child;
      child.stdout.transform(utf8.decoder).transform(const LineSplitter()).listen((line) {
        try {
          final data = jsonDecode(line) as Map<String, dynamic>;
          if (!mounted || process != child) return;
          setState(() {
            switch (data['event']) {
              case 'ready':
                qr = jsonEncode(data);
                remaining = (data['lifetime'] as int?) ?? 120;
                status = 'Отсканируйте код в SLON на телефоне';
                timer?.cancel();
                timer = Timer.periodic(const Duration(seconds: 1), (_) {
                  if (mounted && remaining > 0) setState(() => remaining--);
                });
              case 'approval':
                qr = null;
                name = data['name'] as String?;
                code = data['code'] as String?;
                status = 'Сверьте код на телефоне и подтвердите подключение';
              case 'ready_for_device':
                status = localOnly
                    ? 'Сервер недоступен. Проверяю подключение телефона по локальной сети…'
                    : 'Проверяю подключение телефона…';
              case 'local_only':
                localOnly = true;
                status = 'Сервер недоступен. Телефон будет подключаться только по локальной сети.';
              case 'paired':
                paired = true;
                status = localOnly ? 'Телефон подключён только по локальной сети' : 'Телефон подключён';
                timer?.cancel();
              case 'cancelled':
                qr = null;
                code = null;
                status = 'Привязка отменена на телефоне. Создайте новый QR-код.';
                preparing = false;
                timer?.cancel();
                unawaited(child.stdin.close());
              case 'error':
                status = 'Не удалось подключить телефон. ${data['message'] ?? ''}';
                preparing = false;
            }
          });
        } catch (_) {
          if (mounted) setState(() => status = 'Ошибка подготовки подключения');
        }
      });
      child.stderr.transform(utf8.decoder).listen((_) {});
      unawaited(child.exitCode.then((_) {
        if (mounted && process == child && !paired) {
          setState(() { process = null; qr = null; code = null; starting = false; preparing = false; status = 'Приглашение завершилось. Создайте новое.'; });
        }
      }));
    } catch (error) {
      final detail = error is StateError ? error.message.toString() : 'Не удалось запустить системный компонент.';
      if (mounted) setState(() { starting = false; status = 'Не удалось запустить привязку. $detail'; });
    }
  }

  void approve() {
    if (process == null || preparing) return;
    setState(() { preparing = true; status = 'Разрешите настройку системного доступа'; });
    process!.stdin.writeln(jsonEncode({'action': 'approve'}));
  }

  @override
  void dispose() {
    timer?.cancel();
    final child = process;
    if (child != null) unawaited(child.stdin.close());
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Подключить телефон'),
    content: SizedBox(width: 380, child: Column(mainAxisSize: MainAxisSize.min, children: [
      if (!starting && addresses.length > 1)
        DropdownButton<String>(value: selected, isExpanded: true,
          items: addresses.map((a) => DropdownMenuItem(value: a, child: Text(a))).toList(),
          onChanged: (value) => setState(() => selected = value)),
      if (qr != null) ...[
        Container(color: Colors.white, padding: const EdgeInsets.all(12),
          child: QrImageView(data: qr!, size: 260)),
        const SizedBox(height: 8), Text('Осталось $remaining сек.'),
      ],
      if (code != null) ...[
        Text(name ?? 'Телефон'),
        const SizedBox(height: 8),
        SelectableText(code!, style: Theme.of(context).textTheme.headlineMedium),
      ],
      if (status != null) Padding(padding: const EdgeInsets.only(top: 16),
        child: Text(status!, textAlign: TextAlign.center)),
    ])),
    actions: [
      TextButton(onPressed: () => Navigator.pop(context), child: Text(paired ? 'Готово' : 'Отмена')),
      if (!starting) FilledButton(onPressed: selected == null ? null : start, child: const Text('Показать QR-код')),
      if (code != null && !preparing && !paired)
        FilledButton(onPressed: approve, child: const Text('Подтвердить')),
    ],
  );
}

class DesktopDeviceList extends StatefulWidget {
  const DesktopDeviceList({super.key, required this.root});
  final String root;
  @override
  State<DesktopDeviceList> createState() => _DesktopDeviceListState();
}

class DesktopConnectivityStatus extends StatefulWidget {
  const DesktopConnectivityStatus({super.key, required this.root,
    this.sessionsConnected = true, this.onConfigureRelay});
  final String root;
  final bool sessionsConnected;
  final VoidCallback? onConfigureRelay;
  @override
  State<DesktopConnectivityStatus> createState() => _DesktopConnectivityStatusState();
}

class _DesktopConnectivityStatusState extends State<DesktopConnectivityStatus> {
  Map<String, dynamic>? status;
  @override
  void initState() { super.initState(); refresh(); }
  Future<void> refresh() async {
    try {
      final result = await Process.run('/usr/bin/python3', ['${widget.root}/server/connectivity_status.py'])
          .timeout(const Duration(seconds: 12));
      if (result.exitCode != 0) throw StateError('Connection status unavailable');
      final value = jsonDecode(result.stdout as String) as Map<String, dynamic>;
      if (mounted) setState(() => status = value);
    } catch (_) {
      if (mounted) setState(() => status = {});
    }
  }
  String describe(String key) {
    if (status == null) return 'проверка…';
    if (status![key] == true) return 'доступен';
    if (status![key] == false) return 'недоступен';
    return 'не удалось проверить';
  }
  Widget statusRow(IconData icon, String title, String value, bool? available) {
    final color = available == null ? Colors.white60 : available
        ? Theme.of(context).colorScheme.primary : Theme.of(context).colorScheme.error;
    return ListTile(
      dense: true,
      leading: Icon(icon),
      title: Text(title),
      subtitle: Row(children: [
        Icon(available == null ? Icons.schedule : available ? Icons.check_circle : Icons.error_outline,
          size: 15, color: color),
        const SizedBox(width: 6),
        Expanded(child: Text(value, style: TextStyle(color: color))),
      ]),
    );
  }
  @override
  Widget build(BuildContext context) => Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
    Card(margin: EdgeInsets.zero, child: Column(children: [
      statusRow(Icons.computer_outlined, 'Сессии на компьютере',
        widget.sessionsConnected ? 'Работают' : 'Недоступны', widget.sessionsConnected),
      statusRow(Icons.lan_outlined, 'Локальная служба SSH', describe('local'),
        status?['local'] is bool ? status!['local'] as bool : null),
      statusRow(Icons.cloud_outlined, 'Туннель через сервер', describe('relay'),
        status?['relay'] is bool ? status!['relay'] as bool : null),
    ])),
    if (widget.onConfigureRelay != null)
      TextButton.icon(onPressed: widget.onConfigureRelay, icon: const Icon(Icons.settings_outlined),
        label: const Text('Настроить сервер')),
  ]);
}

class _DesktopDeviceListState extends State<DesktopDeviceList> {
  List<dynamic> devices = [];
  bool loading = true;
  String? busyId, error, notice;

  @override
  void initState() { super.initState(); refresh(); }

  Future<void> refresh() async {
    try {
      final result = await Process.run('/usr/bin/python3', ['${widget.root}/server/device_cli.py', 'list']);
      if (result.exitCode != 0) throw StateError('Не удалось получить устройства');
      final value = jsonDecode(result.stdout as String) as List<dynamic>;
      if (mounted) setState(() { devices = value; error = null; loading = false; });
    } catch (_) {
      if (mounted) setState(() { error = 'Не удалось получить список устройств'; loading = false; });
    }
  }

  Future<void> revoke(Map<String, dynamic> device) async {
    final confirmed = await showDialog<bool>(context: context, builder: (context) => AlertDialog(
      title: const Text('Отключить устройство?'),
      content: Text('Доступ устройства ${device['name']} будет отозван.'),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Отмена')),
        FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Отключить')),
      ],
    ));
    if (confirmed != true || !mounted) return;
    setState(() { busyId = device['id'] as String; error = null; });
    try {
      final result = await Process.run('/usr/bin/python3', ['${widget.root}/server/device_cli.py', 'revoke', device['id'] as String]);
      if (result.exitCode != 0) throw StateError('Не удалось отозвать доступ');
      final response = jsonDecode(result.stdout as String) as Map<String, dynamic>;
      await refresh();
      if (mounted && response['relay_revoked'] != true) {
        setState(() => error = 'Локальный доступ закрыт. Доступ через сервер будет отозван при восстановлении связи.');
      }
    } catch (_) {
      if (mounted) setState(() => error = 'Не удалось отключить устройство. Проверьте системное разрешение.');
    } finally { if (mounted) setState(() => busyId = null); }
  }

  Future<void> rename(Map<String, dynamic> device) async {
    final name = await showDialog<String>(context: context,
      builder: (_) => _RenameDeviceDialog(name: device['name'] as String? ?? ''));
    if (name == null || !mounted) return;
    if (name.trim().isEmpty) {
      setState(() => error = 'Введите название устройства');
      return;
    }
    setState(() { busyId = device['id'] as String; error = null; });
    try {
      final result = await Process.run('/usr/bin/python3',
          ['${widget.root}/server/device_cli.py', 'rename', device['id'] as String, name]);
      if (result.exitCode != 0) throw StateError('Не удалось переименовать устройство');
      await refresh();
    } catch (_) {
      if (mounted) setState(() => error = 'Не удалось переименовать устройство');
    } finally { if (mounted) setState(() => busyId = null); }
  }

  Future<void> enableRelay(Map<String, dynamic> device) async {
    setState(() { busyId = device['id'] as String; error = null; notice = null; });
    try {
      final result = await Process.run('/usr/bin/python3',
          ['${widget.root}/server/device_cli.py', 'enable-relay', device['id'] as String]);
      if (result.exitCode != 0) throw StateError('Relay setup failed');
      await refresh();
      if (mounted) {
        setState(() => notice = 'Маршрут подготовлен. Подключите телефон к SLON, '
            'чтобы он получил новые настройки сервера.');
      }
    } catch (_) {
      if (mounted) setState(() => error = 'Не удалось настроить сервер для устройства. Проверьте подключение к серверу.');
    } finally { if (mounted) setState(() => busyId = null); }
  }

  Widget deviceActions(Map<String, dynamic> item, bool compact) {
    if (busyId == item['id']) {
      return const SizedBox(width: 24, height: 24, child: CircularProgressIndicator(strokeWidth: 2));
    }
    if (compact) {
      return PopupMenuButton<String>(tooltip: 'Действия с устройством', onSelected: (action) {
        if (action == 'relay') enableRelay(item);
        if (action == 'rename') rename(item);
        if (action == 'revoke') revoke(item);
      }, itemBuilder: (_) => const [
        PopupMenuItem(value: 'relay', child: Text('Настроить сервер')),
        PopupMenuItem(value: 'rename', child: Text('Переименовать')),
        PopupMenuItem(value: 'revoke', child: Text('Отключить устройство')),
      ]);
    }
    return Row(mainAxisSize: MainAxisSize.min, children: [
      IconButton(tooltip: 'Настроить сервер для устройства', icon: const Icon(Icons.cloud_outlined), onPressed: () => enableRelay(item)),
      IconButton(tooltip: 'Переименовать устройство', icon: const Icon(Icons.edit_outlined), onPressed: () => rename(item)),
      IconButton(tooltip: 'Отключить устройство', icon: const Icon(Icons.link_off), onPressed: () => revoke(item)),
    ]);
  }

  @override
  Widget build(BuildContext context) => Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
    const Text('Устройства с доступом', style: TextStyle(fontWeight: FontWeight.bold)),
    if (loading) const Padding(padding: EdgeInsets.symmetric(vertical: 8), child: Text('Загружаем устройства…')),
    if (!loading && error == null && devices.isEmpty)
      const Padding(padding: EdgeInsets.symmetric(vertical: 8), child: Text(
        'Устройств пока нет. Для первой привязки подключите телефон и компьютер к одной сети и отсканируйте QR-код в SLON.')),
    for (final item in devices)
      if (item is Map<String, dynamic>) LayoutBuilder(builder: (context, constraints) => ListTile(
        contentPadding: EdgeInsets.zero,
        leading: const Icon(Icons.phone_android),
        title: Text('${item['name']}'),
        subtitle: Text('${item['fingerprint']}\n${item['public_route'] == null ? 'Маршрут сервера не сохранён' : 'Маршрут сервера подготовлен'}',
          maxLines: 2, overflow: TextOverflow.ellipsis),
        trailing: deviceActions(item, constraints.maxWidth < 420),
      )),
    if (error != null) Text(error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
    if (notice != null) Text(notice!),
  ]);
}

class _RenameDeviceDialog extends StatefulWidget {
  const _RenameDeviceDialog({required this.name});
  final String name;
  @override
  State<_RenameDeviceDialog> createState() => _RenameDeviceDialogState();
}

class _RenameDeviceDialogState extends State<_RenameDeviceDialog> {
  late final controller = TextEditingController(text: widget.name);
  @override
  void dispose() { controller.dispose(); super.dispose(); }
  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Переименовать устройство'),
    content: TextField(controller: controller, autofocus: true, maxLength: 80,
      decoration: const InputDecoration(labelText: 'Название'),
      onSubmitted: (value) => Navigator.pop(context, value)),
    actions: [
      TextButton(onPressed: () => Navigator.pop(context), child: const Text('Отмена')),
      FilledButton(onPressed: () => Navigator.pop(context, controller.text), child: const Text('Сохранить')),
    ],
  );
}
