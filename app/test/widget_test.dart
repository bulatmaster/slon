import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/main.dart';

void main() {
  testWidgets('SLON displays connection setup and navigation', (tester) async {
    await tester.pumpWidget(const SlonApp());
    await tester.pump();
    expect(find.text('Твои агенты. Всегда рядом.'), findsOneWidget);
    expect(find.text('Настроить SSH'), findsOneWidget);
    await tester.tap(find.text('Настроить SSH'));
    await tester.pumpAndSettle();
    expect(find.text('Подключение'), findsOneWidget);
    await tester.scrollUntilVisible(
      find.text('Сохранить'),
      250,
      scrollable: find.byType(Scrollable).first,
    );
    expect(find.text('Сохранить'), findsOneWidget);
  });
}
