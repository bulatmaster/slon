import 'dart:convert';
import 'dart:io';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:slon/desktop_relay.dart';

void main() {
  testWidgets('relay settings show the current server and validate ports', (tester) async {
    await tester.pumpWidget(const MaterialApp(home: DesktopRelayDialog(root: '/nonexistent')));
    expect(find.textContaining('Текущий сервер:'), findsOneWidget);
    expect(find.text('Адрес сервера'), findsOneWidget);
    await tester.enterText(find.widgetWithText(TextField, 'SSH-порт'), 'bad');
    await tester.tap(find.text('Проверить сервер'));
    await tester.pump();
    expect(find.text('Проверьте адрес и номера портов'), findsOneWidget);
  });

  testWidgets('relay settings pass credentials only to local setup and show completion', (tester) async {
    final directory = Directory.systemTemp.createTempSync('slon-relay-widget-');
    addTearDown(() => directory.deleteSync(recursive: true));
    Directory('${directory.path}/server').createSync();
    File('${directory.path}/server/relay_setup_cli.py').writeAsStringSync('''
import json,sys
request=json.loads(sys.stdin.readline())
if sys.argv[1]=='scan':
 print(json.dumps({'event':'scan','fingerprint':'SHA256:test','key':'test-key'}),flush=True)
else:
 open(${jsonEncode('${directory.path}/request.json')},'w').write(json.dumps(request))
 print(json.dumps({'event':'done','service':'test'}),flush=True)
''');
    await tester.pumpWidget(MaterialApp(home: DesktopRelayDialog(root: directory.path, ensureHelpers: (_) async {})));
    await tester.enterText(find.widgetWithText(TextField, 'Адрес сервера'), 'example.test');
    await tester.enterText(find.widgetWithText(TextField, 'Пароль SSH'), 'temporary-test-password');
    await tester.runAsync(() async {
      await tester.tap(find.text('Проверить сервер'));
      await Future<void>.delayed(const Duration(milliseconds: 300));
    });
    await tester.pumpAndSettle();
    expect(find.text('SHA256:test'), findsOneWidget);
    await tester.runAsync(() async {
      await tester.tap(find.text('Подтвердить и настроить'));
      await Future<void>.delayed(const Duration(milliseconds: 300));
    });
    await tester.pumpAndSettle();
    expect(find.text('Сервер настроен. Новые телефоны будут подключаться через него.'), findsOneWidget);
    final request = jsonDecode(File('${directory.path}/request.json').readAsStringSync()) as Map;
    expect(request['password'], 'temporary-test-password');
    expect(find.text('temporary-test-password'), findsNothing);
  });

  testWidgets('relay settings explicitly choose key authentication', (tester) async {
    final directory = Directory.systemTemp.createTempSync('slon-relay-key-');
    addTearDown(() => directory.deleteSync(recursive: true));
    Directory('${directory.path}/server').createSync();
    File('${directory.path}/server/relay_setup_cli.py').writeAsStringSync('''
import json,sys
request=json.loads(sys.stdin.readline())
if sys.argv[1]=='scan':
 print(json.dumps({'event':'scan','fingerprint':'SHA256:test','key':'test-key'}),flush=True)
else:
 open(${jsonEncode('${directory.path}/request.json')},'w').write(json.dumps(request))
 print(json.dumps({'event':'done','service':'test'}),flush=True)
''');
    await tester.pumpWidget(MaterialApp(home: DesktopRelayDialog(root: directory.path, ensureHelpers: (_) async {})));
    await tester.enterText(find.widgetWithText(TextField, 'Адрес сервера'), 'example.test');
    await tester.enterText(find.widgetWithText(TextField, 'Пароль SSH'), 'do-not-send');
    await tester.ensureVisible(find.byType(CheckboxListTile));
    await tester.tap(find.byType(CheckboxListTile));
    await tester.runAsync(() async {
      await tester.tap(find.text('Проверить сервер'));
      await Future<void>.delayed(const Duration(milliseconds: 300));
    });
    await tester.pumpAndSettle();
    await tester.runAsync(() async {
      await tester.tap(find.text('Подтвердить и настроить'));
      await Future<void>.delayed(const Duration(milliseconds: 300));
    });
    await tester.pumpAndSettle();
    final request = jsonDecode(File('${directory.path}/request.json').readAsStringSync()) as Map;
    expect(request['clearPassword'], true);
    expect(request.containsKey('password'), false);
  });
}
