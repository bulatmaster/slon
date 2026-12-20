import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/connection.dart';
import 'package:slon/main.dart';

class FakeSessions extends SlonConnection {
  FakeSessions() {
    connected = true;
    controlling = true;
    windows = List.generate(
      25,
      (i) => {
        'id': '@$i',
        'title': 'Session $i',
        'group': 'Project $i',
        'path': '/project/${i.toString().padLeft(2, '0')}',
        'active': i == 24,
      },
    );
  }
  @override
  Future<void> load() async {}
  final keys = <String>[];
  @override
  void key(String value) => keys.add(value);

  final visits = ['@24'];
  int visitIndex = 0;

  @override
  Future<void> act(String action, {String? id, String? name}) async {
    switch (action) {
      case 'history-back':
        visitIndex--;
      case 'history-forward':
        visitIndex++;
      case 'select':
        if (visits[visitIndex] != id) {
          visits.replaceRange(visitIndex + 1, visits.length, [id!]);
          visitIndex = visits.length - 1;
        }
    }
    for (final row in windows) {
      row['active'] = row['id'] == visits[visitIndex];
    }
    sessionHistory = {'back': visitIndex > 0, 'forward': visitIndex + 1 < visits.length};
    emit();
  }

}

void main() {
  testWidgets('Drawer reveals active session and history acts like a browser', (
    tester,
  ) async {
    final connection = FakeSessions();
    await tester.pumpWidget(
      MaterialApp(home: Workspace(connection: connection)),
    );
    double x(String tooltip) => tester.getCenter(find.byTooltip(tooltip)).dx;
    expect(x('Open navigation menu'), lessThan(x('Назад по сессиям')));
    expect(x('Назад по сессиям'), lessThan(x('Вперёд по сессиям')));
    expect(x('Вперёд по сессиям'), lessThan(tester.getCenter(find.text('Session 24').first).dx));
    await tester.tap(find.byTooltip('Open navigation menu'));
    await tester.pumpAndSettle();
    expect(
      tester.getRect(find.text('Session 24').last).top,
      lessThan(tester.getSize(find.byType(Scaffold).first).height),
    );
    await tester.tap(find.text('Session 24').last);
    await tester.pumpAndSettle();
    await connection.act('select', id: '@1');
    await tester.pump();
    await connection.act('select', id: '@2');
    await tester.pump();
    await tester.tap(find.byTooltip('Назад по сессиям'));
    await tester.pumpAndSettle();
    expect(connection.current?['id'], '@1');
    await tester.tap(find.byTooltip('Назад по сессиям'));
    await tester.pumpAndSettle();
    expect(connection.current?['id'], '@24');
    await tester.tap(find.byTooltip('Вперёд по сессиям'));
    await tester.pumpAndSettle();
    expect(connection.current?['id'], '@1');
    await tester.tap(find.text('Alt'));
    await tester.tap(find.text('←'));
    expect(connection.keys.last, '\x1b[1;3D');
    await tester.pumpAndSettle();
    expect(connection.current?['id'], '@1');
    await tester.tap(find.byTooltip('Открыть клавиатуру'));
    await tester.pump();
    await tester.sendKeyDownEvent(LogicalKeyboardKey.altLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.arrowRight);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.altLeft);
    await tester.pumpAndSettle();
    expect(connection.current?['id'], '@1');
    await connection.act('select', id: '@3');
    await tester.pump();
    expect(
      tester
          .widget<IconButton>(
            find
                .ancestor(
                  of: find.byTooltip('Вперёд по сессиям'),
                  matching: find.byType(IconButton),
                )
                .first,
          )
          .onPressed,
      isNull,
    );
    await tester.pumpWidget(const SizedBox());
  });
}
