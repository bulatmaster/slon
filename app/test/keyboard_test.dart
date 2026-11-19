import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/main.dart';
import 'package:slon/connection.dart';
import 'package:xterm/xterm.dart';

class ConnectedTerminal extends SlonConnection {
  ConnectedTerminal() {
    connected = true;
    controlling = true;
  }
  @override
  Future<void> load() async {}
}

void main() {
  testWidgets('Losing terminal control retains sidebar and takeover action', (
    tester,
  ) async {
    final connection = ConnectedTerminal();
    connection.profile = {};
    connection.windows = [
      {
        'id': '@1',
        'title': 'Test agent',
        'group': 'Test project',
        'path': '/test',
        'active': true,
        'bell': false,
        'sleeping': false,
      },
    ];
    await tester.pumpWidget(
      MaterialApp(home: Workspace(connection: connection)),
    );
    await tester.pump();
    connection.controlling = false;
    connection.emit();
    await tester.pump();
    expect(find.text('Вернуть управление сюда'), findsOneWidget);
    expect(find.byTooltip('Открыть клавиатуру'), findsNothing);
    await tester.tap(find.byIcon(Icons.menu));
    await tester.pumpAndSettle();
    expect(find.text('Test agent'), findsWidgets);
    expect(find.byType(Drawer), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Keyboard button opens terminal IME; no separate composer', (
    tester,
  ) async {
    final connection = ConnectedTerminal();
    await tester.pumpWidget(
      MaterialApp(home: Workspace(connection: connection)),
    );
    await tester.pump();
    expect(find.byType(TextField), findsNothing);
    await tester.tap(find.byTooltip('Открыть клавиатуру'));
    await tester.pump();
    expect(tester.testTextInput.isVisible, isTrue);
    expect(tester.testTextInput.hasAnyClients, isTrue);
    tester.testTextInput.hide();
    await tester.tap(find.byType(TerminalView));
    await tester.pump(const Duration(milliseconds: 400));
    expect(tester.testTextInput.isVisible, isTrue);
    await tester.pumpWidget(const SizedBox());
  });
}
