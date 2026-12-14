import 'dart:convert';
import 'dart:io';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:slon/desktop_pairing.dart';
import 'package:slon/desktop_helpers.dart';

void main() {
  test('setup error messages use only known diagnostic codes', () {
    expect(desktopSetupError('SLON_SETUP_ERROR=service_failure\n'), contains('порт 2222'));
    expect(desktopSetupError('SLON_SETUP_ERROR=existing_endpoint\n'), contains('неполная'));
    expect(desktopSetupError('synthetic secret'), isNot(contains('synthetic secret')));
  });

  testWidgets('pairing displays a useful setup failure and permits retry', (tester) async {
    await tester.pumpWidget(MaterialApp(home: DesktopPairingDialog(root: '/unused',
      ensureHelpers: (_) async => throw StateError('Проверьте порт 2222.'),
      addressesOverride: const ['192.0.2.1'])));
    await tester.pump();
    await tester.tap(find.text('Показать QR-код'));
    await tester.pump();
    expect(find.textContaining('Проверьте порт 2222.'), findsOneWidget);
    expect(find.text('Показать QR-код'), findsOneWidget);
  });

  testWidgets('settings display independent connection statuses', (tester) async {
    final root = Directory.systemTemp.createTempSync('slon-status-widget-');
    addTearDown(() => root.deleteSync(recursive: true));
    Directory('${root.path}/server').createSync();
    File('${root.path}/server/connectivity_status.py').writeAsStringSync(
        'import json; print(json.dumps({"local": True, "relay": False}))');
    await tester.runAsync(() async {
      await tester.pumpWidget(MaterialApp(home: Scaffold(body: DesktopConnectivityStatus(root: root.path))));
      await Future<void>.delayed(const Duration(milliseconds: 300));
    });
    await tester.pump();
    expect(find.text('Локальная служба SSH'), findsOneWidget);
    expect(find.text('Туннель через сервер'), findsOneWidget);
    expect(find.text('доступен'), findsOneWidget);
    expect(find.text('недоступен'), findsOneWidget);
  });

  testWidgets('device list distinguishes loading failure from an empty list', (tester) async {
    final root = Directory.systemTemp.createTempSync('slon-devices-error-');
    addTearDown(() => root.deleteSync(recursive: true));
    await tester.runAsync(() async {
      await tester.pumpWidget(MaterialApp(home: Scaffold(body: DesktopDeviceList(root: root.path))));
      expect(find.text('Загружаем устройства…'), findsOneWidget);
      await Future<void>.delayed(const Duration(milliseconds: 300));
    });
    await tester.pump();
    expect(find.text('Не удалось получить список устройств'), findsOneWidget);
    expect(find.textContaining('Устройств пока нет'), findsNothing);
  });

  testWidgets('device actions fit a narrow settings window', (tester) async {
    final root = Directory.systemTemp.createTempSync('slon-devices-narrow-');
    addTearDown(() => root.deleteSync(recursive: true));
    await tester.binding.setSurfaceSize(const Size(320, 700));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    Directory('${root.path}/server').createSync();
    File('${root.path}/server/device_cli.py').writeAsStringSync(
        'import json; print(json.dumps([{"id":"one","name":"Phone","fingerprint":"test"}]))');
    await tester.runAsync(() async {
      await tester.pumpWidget(MaterialApp(home: Scaffold(body: DesktopDeviceList(root: root.path))));
      await Future<void>.delayed(const Duration(milliseconds: 300));
    });
    await tester.pump();
    expect(tester.takeException(), isNull);
    await tester.tap(find.byTooltip('Действия с устройством'));
    await tester.pumpAndSettle();
    expect(find.text('Переименовать'), findsOneWidget);
  });

  testWidgets('pairing explicitly reports when only local access is available', (tester) async {
    final root = Directory.systemTemp.createTempSync('slon-pairing-widget-');
    addTearDown(() => root.deleteSync(recursive: true));
    Directory('${root.path}/server').createSync();
    File('${root.path}/server/pairing_server.py').writeAsStringSync('''
import json,sys
def emit(x): print(json.dumps(x),flush=True)
emit({'event':'ready','lifetime':120})
emit({'event':'approval','name':'phone','code':'123456'})
sys.stdin.readline()
emit({'event':'local_only'})
emit({'event':'ready_for_device'})
emit({'event':'paired'})
''');
    await tester.pumpWidget(MaterialApp(home: DesktopPairingDialog(root: root.path,
      ensureHelpers: (_) async {}, addressesOverride: const ['192.0.2.1'])));
    await tester.pump();
    await tester.runAsync(() async {
      await tester.tap(find.text('Показать QR-код'));
      await Future<void>.delayed(const Duration(milliseconds: 300));
    });
    await tester.pump();
    expect(find.text('123456'), findsOneWidget);
    await tester.runAsync(() async {
      await tester.tap(find.text('Подтвердить'));
      await Future<void>.delayed(const Duration(milliseconds: 300));
    });
    await tester.pump();
    expect(find.text('Телефон подключён только по локальной сети'), findsOneWidget);
  });

  testWidgets('device can be renamed in settings', (tester) async {
    final root = Directory.systemTemp.createTempSync('slon-devices-widget-');
    addTearDown(() => root.deleteSync(recursive: true));
    Directory('${root.path}/server').createSync();
    final file = '${root.path}/name';
    File(file).writeAsStringSync('Phone');
    File('${root.path}/server/device_cli.py').writeAsStringSync('''
import json,sys
from pathlib import Path
name=Path(${jsonEncode(file)})
if sys.argv[1]=='rename': name.write_text(sys.argv[3])
print(json.dumps([{'id':'one','name':name.read_text(),'fingerprint':'test'}]))
''');
    await tester.runAsync(() async {
      await tester.pumpWidget(MaterialApp(home: Scaffold(body: DesktopDeviceList(root: root.path))));
      await Future<void>.delayed(const Duration(milliseconds: 300));
    });
    await tester.pump();
    expect(find.text('Phone'), findsOneWidget);
    await tester.tap(find.byTooltip('Переименовать устройство'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), 'iPhone');
    await tester.runAsync(() async {
      await tester.tap(find.text('Сохранить'));
      await tester.pump(const Duration(milliseconds: 300));
      await Future<void>.delayed(const Duration(milliseconds: 500));
      await tester.pump();
      await Future<void>.delayed(const Duration(milliseconds: 300));
    });
    await tester.pump(const Duration(milliseconds: 300));
    await tester.runAsync(() async { await Future<void>.delayed(const Duration(milliseconds: 300)); });
    await tester.pump();
    expect(File(file).readAsStringSync(), 'iPhone');
    expect(find.text('iPhone'), findsOneWidget);
    await tester.runAsync(() async {
      await tester.tap(find.byTooltip('Настроить сервер для устройства'));
      await tester.pump();
      await Future<void>.delayed(const Duration(milliseconds: 300));
      await tester.pump();
      await Future<void>.delayed(const Duration(milliseconds: 300));
    });
    await tester.pump();
    expect(find.textContaining('Маршрут подготовлен'), findsOneWidget);
  });
}
