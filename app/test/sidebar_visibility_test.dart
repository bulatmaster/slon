import 'package:flutter/foundation.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:slon/connection.dart';
import 'package:slon/main.dart';

class SidebarConnection extends SlonConnection {
  SidebarConnection() {
    connected = true;
    controlling = true;
    windows = List.generate(30, (i) => {
      'id': '@$i', 'title': 'Session $i', 'group': 'Project', 'path': '/project',
      'active': i == 0, 'lastActivity': 2000000000 - i,
    });
  }
  @override
  Future<void> load() async {}
  void select(int i) {
    for (final row in windows) { row['active'] = row['id'] == '@$i'; }
    emit();
  }
  @override
  Future<void> takeControl() async {
    controlling = true;
    emit();
  }
}

void main() {
  testWidgets('Terminal program can copy text through OSC 52', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    String? copied;
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
      if (call.method == 'Clipboard.setData') copied = (call.arguments as Map)['text'] as String;
      return null;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(SystemChannels.platform, null));
    final connection = SidebarConnection();
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
    await tester.pumpAndSettle();
    connection.terminal.write('\x1b]52;c;SGVsbG8gZnJvbSBDb2RleA==\x07');
    await tester.pump();
    expect(copied, 'Hello from Codex');
  });
  testWidgets('Desktop hides stale sidebar and offers to recover control', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    await tester.binding.setSurfaceSize(const Size(1100, 600));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final connection = SidebarConnection();
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
    await tester.pumpAndSettle();
    expect(find.byType(Drawer), findsOneWidget);
    connection.controlling = false;
    connection.emit();
    await tester.pumpAndSettle();
    expect(find.byType(Drawer), findsNothing);
    expect(find.text('Управление на другом устройстве'), findsOneWidget);
    await tester.tap(find.text('Вернуть управление'));
    await tester.pumpAndSettle();
    expect(find.byType(Drawer), findsOneWidget);
    connection.connected = false;
    connection.controlling = false;
    connection.emit();
    await tester.pumpAndSettle();
    expect(find.byType(Drawer), findsNothing);
    expect(find.text('Управление на другом устройстве'), findsNothing);
  });
  testWidgets('Desktop returns control with Enter or a click on the background', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    await tester.binding.setSurfaceSize(const Size(1100, 600));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final connection = SidebarConnection()..controlling = false;
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
    await tester.pumpAndSettle();
    await tester.sendKeyEvent(LogicalKeyboardKey.enter);
    await tester.pumpAndSettle();
    expect(connection.controlling, isTrue);
    connection.controlling = false;
    connection.emit();
    await tester.pumpAndSettle();
    await tester.tapAt(const Offset(100, 300));
    await tester.pumpAndSettle();
    expect(connection.controlling, isTrue);
    connection.controlling = false;
    connection.emit();
    await tester.pumpAndSettle();
    await tester.tapAt(const Offset(200, 30));
    await tester.pumpAndSettle();
    expect(connection.controlling, isTrue);
    connection.controlling = false;
    connection.emit();
    await tester.pumpAndSettle();
    final calls = <String>[];
    const channel = MethodChannel('slon/desktop');
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call.method);
      return null;
    });
    addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, null));
    await tester.tap(find.byTooltip('Закрыть окно'));
    await tester.pumpAndSettle();
    expect(calls, contains('close'));
    expect(connection.controlling, isFalse);
    await tester.dragFrom(const Offset(200, 30), const Offset(80, 60));
    await tester.pumpAndSettle();
    expect(calls, contains('drag'));
    expect(connection.controlling, isFalse);
  });
  testWidgets('Taggable folder stays visually still on mouse hover and click', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    final connection = SidebarConnection();
    connection.windows = [connection.windows.first..['canTag'] = true];
    await tester.pumpWidget(MaterialApp(theme: slonTheme(), home: Workspace(connection: connection)));
    await tester.pumpAndSettle();
    final drawer = find.byType(Drawer);
    final title = find.descendant(of: drawer, matching: find.text('Project'));
    final position = tester.getCenter(title);
    final mouse = await tester.createGesture(kind: PointerDeviceKind.mouse);
    await mouse.addPointer();
    addTearDown(mouse.removePointer);
    final tracker = RendererBinding.instance.mouseTracker;
    final idle = await tester.runAsync(() => captureImage(tester.element(title)));
    addTearDown(idle!.dispose);

    await mouse.moveTo(position);
    await tester.pumpAndSettle();
    expect(tracker.debugDeviceActiveCursor(1), SystemMouseCursors.basic);
    await expectLater(title, matchesReferenceImage(idle));
    await mouse.down(position);
    await tester.pump(const Duration(milliseconds: 150));
    await expectLater(title, matchesReferenceImage(idle));
    await mouse.up();
    await tester.pump(const Duration(milliseconds: 50));
    await expectLater(title, matchesReferenceImage(idle));

    final arrow = find.descendant(of: drawer, matching: find.byIcon(Icons.expand_more));
    await mouse.moveTo(tester.getCenter(arrow));
    await mouse.down(tester.getCenter(arrow));
    await mouse.up();
    await tester.pumpAndSettle();
    expect(find.descendant(of: drawer, matching: find.byIcon(Icons.chevron_right)), findsOneWidget);
  });
  testWidgets('Folder menu keeps the active project open and works during search', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    final connection = SidebarConnection()
      ..windows = List.generate(3, (i) => {
        'id': '@$i', 'title': 'Session $i', 'group': 'Folder $i',
        'path': '/folder$i', 'active': i == 1,
      });
    await tester.pumpWidget(MaterialApp(theme: slonTheme(), home: Workspace(connection: connection)));
    await tester.pumpAndSettle();
    final drawer = find.byType(Drawer);
    Finder inside(Finder finder) => find.descendant(of: drawer, matching: finder);
    Finder row(int i) => inside(find.text('Session $i'));
    final menu = inside(find.byIcon(Icons.more_vert));
    expect(tester.getCenter(menu).dx, lessThan(tester.getTopLeft(inside(find.byType(ToggleButtons))).dx));
    Future<void> choose(String command) async {
      await tester.tap(menu);
      await tester.pumpAndSettle();
      await tester.tap(find.text(command));
      await tester.pumpAndSettle();
    }

    await tester.tap(inside(find.byIcon(Icons.expand_more)).at(1));
    await tester.pumpAndSettle();
    expect(row(1), findsNothing);
    await choose('Свернуть все');
    expect(row(0), findsNothing);
    expect(row(1), findsOneWidget);
    expect(row(2), findsNothing);
    await tester.enterText(inside(find.byType(TextField)), 'Session');
    await tester.pumpAndSettle();
    expect(row(0), findsOneWidget);
    await choose('Свернуть все');
    expect(row(0), findsNothing);
    expect(row(1), findsOneWidget);
    expect(row(2), findsNothing);
    await choose('Развернуть все');
    await tester.enterText(inside(find.byType(TextField)), '');
    await tester.pumpAndSettle();
    for (var i = 0; i < 3; i++) {
      expect(row(i), findsOneWidget);
    }
  });
  testWidgets('Desktop sidebar reveals switched tabs without overriding manual scrolling', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    await tester.binding.setSurfaceSize(const Size(1100, 600));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final connection = SidebarConnection();
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
    await tester.pumpAndSettle();
    final drawer = find.byType(Drawer);
    final list = find.descendant(of: drawer, matching: find.byType(SingleChildScrollView)).first;
    Finder row(int i) => find.descendant(of: drawer, matching: find.text('Session $i'));
    void visible(int i) {
      final rect = tester.getRect(row(i));
      final viewport = tester.getRect(list);
      expect(rect.top, greaterThanOrEqualTo(viewport.top));
      expect(rect.bottom, lessThanOrEqualTo(viewport.bottom));
    }
    connection.select(24);
    await tester.pumpAndSettle();
    visible(24);
    final scroll = tester.state<ScrollableState>(find.descendant(of: list, matching: find.byType(Scrollable)).first);
    scroll.position.jumpTo(0);
    await tester.pumpAndSettle();
    connection.emit();
    await tester.pumpAndSettle();
    expect(scroll.position.pixels, 0);
    connection.select(1);
    await tester.pumpAndSettle();
    visible(1);
    final header = find.ancestor(
      of: find.descendant(of: drawer, matching: find.text('Project')),
      matching: find.byType(ListTile),
    );
    expect(tester.getSize(header).height, lessThanOrEqualTo(26));
    for (final target in [find.text('Project'), find.byIcon(Icons.folder_open_outlined), find.text('30')]) {
      await tester.tap(find.descendant(of: header, matching: target));
      await tester.pumpAndSettle();
      expect(row(24), findsOneWidget);
    }
    await tester.tap(find.descendant(of: header, matching: find.byIcon(Icons.expand_more)));
    await tester.pumpAndSettle();
    expect(row(24), findsNothing);
    connection.select(24);
    await tester.pumpAndSettle();
    visible(24);
    await tester.tap(find.byTooltip('По активности'));
    await tester.pumpAndSettle();
    visible(24);
    connection.select(0);
    await tester.pumpAndSettle();
    visible(0);
    await tester.enterText(find.descendant(of: drawer, matching: find.byType(TextField)), 'Session 1');
    await tester.pumpAndSettle();
    connection.select(24);
    await tester.pumpAndSettle();
    expect(tester.widget<TextField>(find.descendant(of: drawer, matching: find.byType(TextField))).controller!.text, 'Session 1');
    expect(row(24), findsNothing);
  });
}
