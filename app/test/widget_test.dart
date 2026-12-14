import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/main.dart';

void main() {
  testWidgets('SLON displays connection setup and navigation', (tester) async {
    await tester.pumpWidget(const SlonApp());
    await tester.pump();
    expect(find.text('Твои агенты. Всегда рядом.'), findsNothing);
    expect(find.text('Подключить компьютер'), findsOneWidget);
    await tester.tap(find.text('Подключить компьютер'));
    await tester.pumpAndSettle();
    expect(find.text('Подключение'), findsOneWidget);
    final localAddress = tester.widget<TextField>(find.widgetWithText(
      TextField, 'Локальный адрес ноутбука (пусто — только сервер)'));
    expect(localAddress.controller!.text, isEmpty);
    await tester.scrollUntilVisible(
      find.text('Сохранить'),
      250,
      scrollable: find.byType(Scrollable).first,
    );
    expect(find.text('Сохранить'), findsOneWidget);
  });
}
