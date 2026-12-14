import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:slon/connection.dart';
import 'package:slon/main.dart';

class OpeningConnection extends SlonConnection {
  final loaded = Completer<void>();
  int attempts = 0;

  @override
  Future<void> load() async {
    await loaded.future;
    profile = {'host': 'test'};
    emit();
  }

  @override
  Future<void> connect() async {
    attempts++;
    busy = true;
    emit();
  }

  void establish() {
    busy = false;
    connected = true;
    controlling = true;
    emit();
  }
}

void main() {
  for (final platform in [TargetPlatform.iOS, TargetPlatform.android]) {
    testWidgets('$platform connects on open and reconnects on return', (tester) async {
      debugDefaultTargetPlatformOverride = platform;
      addTearDown(() => debugDefaultTargetPlatformOverride = null);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      final connection = OpeningConnection();
      await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
      await tester.pump();
      expect(connection.attempts, 0);
      expect(tester.widget<Scaffold>(find.byType(Scaffold)).drawer, isNull);
      expect(find.byTooltip('Настройки'), findsOneWidget);

      connection.loaded.complete();
      await tester.pump();
      expect(connection.attempts, 1);
      expect(tester.widget<Scaffold>(find.byType(Scaffold)).drawer, isNull);
      await tester.dragFrom(const Offset(0, 250), const Offset(300, 0));
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.byType(Drawer), findsNothing);

      connection.establish();
      await tester.pump();
      final scaffold = tester.state<ScaffoldState>(find.byType(Scaffold));
      expect(scaffold.widget.drawer, isNotNull);
      scaffold.openDrawer();
      await tester.pumpAndSettle();
      expect(scaffold.isDrawerOpen, isTrue);
      connection.disconnect();
      await tester.pumpAndSettle();
      expect(tester.widget<Scaffold>(find.byType(Scaffold)).drawer, isNull);
      expect(find.byType(Drawer), findsNothing);
      expect(connection.attempts, 1);

      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pump();
      expect(connection.attempts, 2);
      // A repeated lifecycle notification must not start a parallel attempt.
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pump();
      expect(connection.attempts, 2);
      connection.establish();
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pump();
      expect(connection.attempts, 2);
      await tester.pumpWidget(const SizedBox());
    });
  }
}
