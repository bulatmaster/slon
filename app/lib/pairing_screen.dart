import 'dart:async';
import 'dart:io';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:material_ui/material_ui.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import 'pairing_client.dart';
import 'pairing_identity.dart';
import 'pairing_probe.dart';
import 'pairing_recovery.dart';

class PairingScreen extends StatefulWidget {
  const PairingScreen({super.key, this.scannerBuilder});
  final Widget Function(BuildContext, void Function(BarcodeCapture))? scannerBuilder;
  @override
  State<PairingScreen> createState() => _PairingScreenState();
}

class _PairingScreenState extends State<PairingScreen> {
  bool scanning = true;
  bool failed = false;
  String status = 'Наведите камеру на QR-код в настройках SLON на компьютере';
  String? code;
  Map<String, dynamic>? pendingProfile;
  int scannerAttempt = 0;

  @override
  void initState() {
    super.initState();
    pendingPairingProfile(const FlutterSecureStorage()).then((profile) {
      if (!mounted || profile == null || !scanning) return;
      setState(() {
        pendingProfile = profile;
        scanning = false;
        failed = true;
        status = 'Предыдущая привязка ожидает подтверждения.';
      });
    }).catchError((Object _) {});
  }

  Future<void> cancelPending() async {
    setState(() { failed = false; status = 'Отменяю привязку на компьютере…'; });
    try {
      await cancelPendingPairing(const FlutterSecureStorage());
      if (!mounted) return;
      setState(() {
        pendingProfile = null;
        scanning = true;
        status = 'Наведите камеру на QR-код в настройках SLON на компьютере';
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        failed = true;
        status = 'Не удалось подтвердить отмену. Повторите подтверждение или проверьте устройство в настройках SLON на компьютере.';
      });
    }
  }

  Future<void> retryConfirmation() async {
    final profile = pendingProfile;
    if (profile == null) return;
    setState(() { failed = false; status = 'Проверяю подтверждение…'; });
    try {
      await completePendingPairing(const FlutterSecureStorage());
      if (mounted) Navigator.of(context).pop(profile);
    } catch (_) {
      if (!mounted) return;
      setState(() {
        failed = true;
        status = 'Подтверждение пока недоступно. Проверьте сеть и повторите попытку. '
            'Если приглашение истекло, подождите немного и повторите снова.';
      });
    }
  }

  Future<void> forgetPending() async {
    final confirmed = await showDialog<bool>(context: context, builder: (context) => AlertDialog(
      title: const Text('Начать новую привязку?'),
      content: const Text('Ожидающий ключ будет удалён с этого телефона. Если компьютер уже '
          'подтвердил устройство, удалите его в настройках SLON на компьютере. '
          'Прежнее сохранённое подключение останется доступно.'),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Назад')),
        FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Продолжить')),
      ],
    ));
    if (confirmed != true || !mounted) return;
    try {
      await discardPendingPairing(const FlutterSecureStorage());
      if (!mounted) return;
      setState(() {
        pendingProfile = null;
        code = null;
        failed = false;
        scanning = true;
        status = 'Наведите камеру на QR-код в настройках SLON на компьютере';
      });
    } catch (_) {
      if (!mounted) return;
      setState(() { failed = true; status = 'Не удалось удалить ожидающую привязку с телефона.'; });
    }
  }

  Future<void> scan(BarcodeCapture capture) async {
    if (!scanning) return;
    final value = capture.barcodes.firstOrNull?.rawValue;
    if (value == null) return;
    setState(() { scanning = false; status = 'Проверяю приглашение…'; });
    try {
      const storage = FlutterSecureStorage();
      final previous = await pendingPairingProfile(storage);
      if (!mounted) return;
      if (previous != null) {
        pendingProfile = previous;
        await retryConfirmation();
        return;
      }
      final invitation = PairingInvitation.parse(value);
      final client = PairingClient(invitation);
      final identity = await PairingIdentity.generate();
      if (!mounted) return;
      final begin = await client.post('begin', {
        'name': Platform.isIOS ? 'iPhone' : 'Android', 'public_key': identity.publicKey,
      });
      if (!mounted) return;
      final challenge = begin['challenge'] as String;
      final proof = await client.post('prove', {'signature': await identity.signChallenge(challenge)});
      final expectedCode = await identity.confirmationCode(invitation.secret, challenge);
      if (proof['code'] != expectedCode) throw const FormatException('Код подтверждения не совпадает');
      if (!mounted) return;
      setState(() { code = expectedCode; status = 'Сверьте код с компьютером и подтвердите подключение на нём'; });
      final deadline = DateTime.now().add(const Duration(seconds: 120));
      while (mounted && DateTime.now().isBefore(deadline)) {
        await Future<void>.delayed(const Duration(seconds: 1));
        if (!mounted) return;
        final result = await client.post('result', {});
        if (result['pending'] == true) continue;
        final profile = Map<String, dynamic>.from(result['profile'] as Map);
        profile['privateKey'] = identity.privateKeyPem;
        await probePairedSsh(profile);
        if (!mounted) return;
        await savePendingPairing(storage, value, profile);
        if (!mounted) {
          await discardPendingPairing(storage);
          return;
        }
        pendingProfile = profile;
        await completePendingPairing(storage);
        if (mounted) Navigator.of(context).pop(profile);
        return;
      }
      throw TimeoutException('Время приглашения истекло');
    } catch (error) {
      if (!mounted) return;
      setState(() {
        code = null;
        status = pendingProfile == null
            ? 'Не удалось подключиться. Проверьте сеть и отсканируйте новый QR-код.'
            : 'Не удалось получить подтверждение. Проверьте сеть и повторите попытку.';
        failed = true;
      });
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Подключить компьютер')),
    body: scanning
        ? Column(
            children: [
              Expanded(
                child: Stack(
                  fit: StackFit.expand,
                  children: [
                    (widget.scannerBuilder?.call(context, scan) ??
                        MobileScanner(
                          key: ValueKey(scannerAttempt),
                          onDetect: scan,
                          errorBuilder: (context, error) => Center(
                            child: Column(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                const Text(
                                  'Не удалось открыть камеру. Проверьте разрешение в настройках телефона.',
                                  textAlign: TextAlign.center,
                                ),
                                const SizedBox(height: 12),
                                TextButton(
                                  onPressed: () =>
                                      setState(() => scannerAttempt++),
                                  child: const Text(
                                    'Повторить доступ к камере',
                                  ),
                                ),
                              ],
                            ),
                          ),
                        )),
                    IgnorePointer(
                      child: LayoutBuilder(builder: (context, constraints) {
                        final shortest = constraints.biggest.shortestSide;
                        final size = (shortest * .65).clamp(0.0, 250.0);
                        return Center(child: SizedBox.square(
                          dimension: size,
                          child: const DecoratedBox(decoration: BoxDecoration(
                            border: Border.fromBorderSide(BorderSide(color: Colors.white, width: 3)),
                            borderRadius: BorderRadius.all(Radius.circular(16)),
                          )),
                        ));
                      }),
                    ),
                  ],
                ),
              ),
              Padding(
                padding: const EdgeInsets.all(24),
                child: Text(status, textAlign: TextAlign.center),
              ),
            ],
          )
        : Center(
            child: SingleChildScrollView(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    if (!failed && code == null)
                      const Padding(
                        padding: EdgeInsets.only(bottom: 16),
                        child: CircularProgressIndicator(),
                      ),
                    Text(status, textAlign: TextAlign.center),
                    if (code != null)
                      Padding(
                        padding: const EdgeInsets.only(top: 12),
                        child: SelectableText(
                          code!,
                          style: Theme.of(context).textTheme.headlineMedium,
                        ),
                      ),
                    if (failed)
                      Padding(
                        padding: const EdgeInsets.only(top: 16),
                        child: FilledButton(
                          onPressed: pendingProfile == null
                              ? () => setState(() {
                                  failed = false;
                                  scanning = true;
                                })
                              : retryConfirmation,
                          child: Text(
                            pendingProfile == null
                                ? 'Сканировать снова'
                                : 'Повторить подтверждение',
                          ),
                        ),
                      ),
                    if (failed && pendingProfile != null)
                      TextButton(
                        onPressed: cancelPending,
                        child: const Text('Отменить привязку'),
                      ),
                    if (failed && pendingProfile != null)
                      TextButton(
                        onPressed: forgetPending,
                        child: const Text('Начать новую привязку'),
                      ),
                  ],
                ),
              ),
            ),
          ),
  );
}
