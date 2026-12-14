import 'dart:convert';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:mobile_scanner/mobile_scanner.dart';
import 'package:slon/pairing_screen.dart';

void main() {
  testWidgets('pending pairing is shown without scanning another QR code', (tester) async {
    FlutterSecureStorage.setMockInitialValues({'pending-pairing': jsonEncode({
      'profile': {'privateKey': 'synthetic'}, 'invitation': '{}', 'created': 0,
    })});
    await tester.pumpWidget(MaterialApp(home: PairingScreen(
      scannerBuilder: (_, _) => const Text('camera'),
    )));
    await tester.pump();
    expect(find.text('Предыдущая привязка ожидает подтверждения.'), findsOneWidget);
    expect(find.text('Повторить подтверждение'), findsOneWidget);
    expect(find.text('Отменить привязку'), findsOneWidget);
    expect(find.text('camera'), findsNothing);
  });

  testWidgets('invalid QR waits for an explicit retry instead of rescanning continuously', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    late void Function(BarcodeCapture) onDetect;
    var scannerBuilds = 0;
    await tester.pumpWidget(MaterialApp(home: PairingScreen(
      scannerBuilder: (_, callback) {
        onDetect = callback;
        scannerBuilds++;
        return const Text('camera');
      },
    )));
    expect(find.text('camera'), findsOneWidget);
    onDetect(const BarcodeCapture(barcodes: [Barcode(rawValue: 'not an invitation')]));
    await tester.pump();
    expect(find.text('Сканировать снова'), findsOneWidget);
    expect(find.text('camera'), findsNothing);
    final buildsBeforeRetry = scannerBuilds;
    onDetect(const BarcodeCapture(barcodes: [Barcode(rawValue: 'not an invitation')]));
    await tester.pump();
    expect(scannerBuilds, buildsBeforeRetry);
    await tester.tap(find.text('Сканировать снова'));
    await tester.pump();
    expect(find.text('camera'), findsOneWidget);
    expect(scannerBuilds, buildsBeforeRetry + 1);
  });

  testWidgets('starting over preserves the previous connection and requires confirmation', (tester) async {
    const storage = FlutterSecureStorage();
    FlutterSecureStorage.setMockInitialValues({
      'connection': 'previous-profile',
      'pending-pairing': jsonEncode({'profile': {'privateKey': 'synthetic'}, 'invitation': '{}', 'created': 0}),
    });
    await tester.pumpWidget(MaterialApp(home: PairingScreen(scannerBuilder: (_, _) => const Text('camera'))));
    await tester.pump();
    await tester.tap(find.text('Начать новую привязку'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Назад'));
    await tester.pumpAndSettle();
    expect(await storage.read(key: 'pending-pairing'), isNotNull);
    await tester.tap(find.text('Начать новую привязку'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Продолжить'));
    await tester.pumpAndSettle();
    expect(await storage.read(key: 'pending-pairing'), isNull);
    expect(await storage.read(key: 'connection'), 'previous-profile');
    expect(find.text('camera'), findsOneWidget);
  });
}
