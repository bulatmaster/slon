import 'dart:async';
import 'package:flutter/foundation.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:xterm/xterm.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/main.dart';
import 'package:slon/connection.dart';
import 'package:material_ui/material_ui.dart';

class DesktopConnection extends SlonConnection {
  DesktopConnection() {
    connected = true;
    controlling = true;
  }
  final sent = <String>[];
  final actions = <String>[];
  String? original;
  @override
  Future<Map<String, dynamic>> command(String action, {String? id, String? name, String? tag}) async {
    actions.add('$action:$id:$name');
    if (action == 'preview-start') original = current?['id'] as String?;
    if (action == 'preview-select' || action == 'preview-end') {
      final target = action == 'preview-end' && name == 'cancel' ? original : id;
      if (target != null) {
        for (final row in windows) { row['active'] = row['id'] == target; }
      }
    }
    return {};
  }
  @override
  Future<void> refresh() async => emit();
  @override
  Future<void> act(String action, {String? id, String? name}) async => actions.add('$action:$id');
  @override
  void key(String value) => sent.add(value);
  @override
  Future<void> load() async {}
}

class SlowPreviewConnection extends DesktopConnection {
  final ready = Completer<void>();
  @override
  Future<Map<String, dynamic>> command(String action, {String? id, String? name, String? tag}) async {
    if (action == 'preview-select') await ready.future;
    return super.command(action, id: id, name: name, tag: tag);
  }
}

void main() {
  testWidgets('Preview and cancellation highlight immediately while server is busy', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    await tester.binding.setSurfaceSize(const Size(1400, 900));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final connection = SlowPreviewConnection()
      ..windows = [
        {'id': '@0', 'title': 'First', 'group': 'Project', 'path': '/project', 'active': true},
        {'id': '@1', 'title': 'Second', 'group': 'Project', 'path': '/project', 'active': false},
      ]
      ..recentWindows = ['@0', '@1'];
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
    await tester.pumpAndSettle();
    await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
    await tester.sendKeyDownEvent(LogicalKeyboardKey.shiftLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.keyP);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.shiftLeft);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
    await tester.pumpAndSettle();
    await tester.sendKeyEvent(LogicalKeyboardKey.arrowDown);
    await tester.pump();
    expect(connection.current?['id'], '@1');
    expect(connection.ready.isCompleted, isFalse);
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pumpAndSettle();
    expect(connection.current?['id'], '@0');
    connection.ready.complete();
    await tester.pumpAndSettle();
    expect(connection.current?['id'], '@0');
  });
  testWidgets('Global picker works from search and mouse opens tab menu', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    await tester.binding.setSurfaceSize(const Size(1400, 900));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final connection = DesktopConnection()
      ..windows = [
        {'id': '@1', 'title': 'First chat', 'group': 'One', 'path': '/one', 'active': true},
        {'id': '@2', 'title': 'Second chat', 'group': 'Two', 'path': '/two'},
      ]
      ..recentWindows = ['@2', '@1'];
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
    await tester.pumpAndSettle();
    expect(find.text('Отключиться'), findsNothing);
    await tester.tap(find.text('First chat').first, buttons: kSecondaryMouseButton);
    await tester.pumpAndSettle();
    expect(find.text('Переименовать'), findsOneWidget);
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pumpAndSettle();
    await tester.tap(find.byType(TextField).first);
    await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
    await tester.sendKeyDownEvent(LogicalKeyboardKey.shiftLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.keyP);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.shiftLeft);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
    await tester.pumpAndSettle();
    expect(find.text('Поиск и последние вкладки'), findsOneWidget);
    expect(tester.getTopLeft(find.text('Second chat').last).dy,
      lessThan(tester.getTopLeft(find.text('First chat').last).dy));
    await tester.enterText(find.byType(TextField).last, 'One First');
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pumpAndSettle();
    expect(connection.actions, contains('preview-end:@1:commit'));
  });
  testWidgets('Desktop shortcuts work from sidebar and preview rolls back on Escape', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    await tester.binding.setSurfaceSize(const Size(1400, 900));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final connection = DesktopConnection()
      ..windows = List.generate(8, (i) => {
        'id': '@$i', 'title': 'Chat $i', 'group': 'Project', 'path': '/project', 'active': i == 0,
      })
      ..recentWindows = List.generate(8, (i) => '@$i');
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
    await tester.pumpAndSettle();
    Future<void> shortcut(LogicalKeyboardKey key) async {
      await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
      await tester.sendKeyDownEvent(LogicalKeyboardKey.shiftLeft);
      await tester.sendKeyEvent(key);
      await tester.sendKeyUpEvent(LogicalKeyboardKey.shiftLeft);
      await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
      await tester.pumpAndSettle();
    }
    await tester.tap(find.byType(TextField).first);
    await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.tab);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
    await tester.pumpAndSettle();
    expect(connection.sent, contains('\x1b[1;5P'));
    await shortcut(LogicalKeyboardKey.keyW);
    expect(find.text('Закрыть вкладку?'), findsOneWidget);
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pumpAndSettle();
    await tester.tap(find.byType(TextField).first);
    await shortcut(LogicalKeyboardKey.keyW);
    await tester.sendKeyEvent(LogicalKeyboardKey.enter);
    await tester.pumpAndSettle();
    expect(connection.actions, contains('close:@0'));
    await tester.tap(find.byType(TextField).first);
    await shortcut(LogicalKeyboardKey.keyB);
    expect(find.byType(Drawer), findsNothing);
    await shortcut(LogicalKeyboardKey.keyB);
    expect(find.byType(Drawer), findsOneWidget);
    await shortcut(LogicalKeyboardKey.keyT);
    expect(connection.actions, contains('new:null'));
    await shortcut(LogicalKeyboardKey.keyP);
    expect(find.text('Поиск и последние вкладки'), findsOneWidget);
    final list = tester.widget<ListView>(find.byType(ListView).last);
    final viewport = tester.getSize(find.byWidget(list));
    expect(viewport.height, 5 * 56);
    await tester.sendKeyEvent(LogicalKeyboardKey.arrowDown);
    await tester.pumpAndSettle();
    expect(connection.current?['id'], '@1');
    await tester.sendKeyEvent(LogicalKeyboardKey.arrowDown);
    await tester.pumpAndSettle();
    expect(connection.current?['id'], '@2');
    for (var i = 0; i < 4; i++) {
      await tester.sendKeyEvent(LogicalKeyboardKey.arrowDown);
      await tester.pumpAndSettle();
    }
    expect(connection.current?['id'], '@6');
    expect(tester.widget<ListView>(find.byType(ListView).last).controller!.offset, greaterThan(0));
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pumpAndSettle();
    expect(connection.current?['id'], '@0');
    expect(connection.actions, contains('preview-end:null:cancel'));
  });
  testWidgets('Sidebar switches to activity, searches and remembers the mode', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    await tester.binding.setSurfaceSize(const Size(1400, 900));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    DesktopConnection makeConnection() {
      final connection = DesktopConnection();
      connection.windows = [
        {'id': '@1', 'title': 'Older chat', 'group': 'Project A', 'path': '/a',
          'lastActivity': 1},
        {'id': '@2', 'title': 'Newest chat', 'group': 'Project B', 'path': '/b',
          'lastActivity': DateTime.now().millisecondsSinceEpoch ~/ 1000},
      ];
      return connection;
    }
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: makeConnection())));
    await tester.pumpAndSettle();
    expect(find.byType(ToggleButtons), findsOneWidget);
    expect(tester.getTopLeft(find.text('Older chat')).dy,
      lessThan(tester.getTopLeft(find.text('Newest chat')).dy));
    await tester.tap(find.byTooltip('По активности'));
    await tester.pumpAndSettle();
    expect(find.text('Сегодня'), findsOneWidget);
    expect(find.text('Ранее'), findsOneWidget);
    expect(tester.getTopLeft(find.text('Newest chat')).dy,
      lessThan(tester.getTopLeft(find.text('Older chat')).dy));
    await tester.enterText(find.byType(TextField).first, 'Project A');
    await tester.pumpAndSettle();
    expect(find.text('Newest chat'), findsNothing);
    expect(find.text('Older chat'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: makeConnection())));
    await tester.pumpAndSettle();
    expect(find.text('Сегодня'), findsOneWidget);
    await tester.tap(find.byTooltip('По проектам'));
    await tester.pumpAndSettle();
    expect(find.text('Сегодня'), findsNothing);
    expect(find.text('Project A'), findsOneWidget);
  });
  testWidgets('Desktop paste sends text directly and image as Ctrl V', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    bool image = false;
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(const MethodChannel('slon/desktop'), (_) async => image);
    messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async =>
      call.method == 'Clipboard.getData' ? {'text': 'Привет\nworld'} : null);
    addTearDown(() {
      messenger.setMockMethodCallHandler(const MethodChannel('slon/desktop'), null);
      messenger.setMockMethodCallHandler(SystemChannels.platform, null);
    });
    final connection = DesktopConnection();
    final output = <String>[];
    connection.terminal.onOutput = output.add;
    await tester.binding.setSurfaceSize(const Size(1400, 900));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
    await tester.pump();
    final view = tester.widget<TerminalView>(find.byType(TerminalView));
    view.focusNode!.requestFocus();
    await tester.pump();
    await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.keyV);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
    await tester.pump();
    expect(output.join(), contains('Привет'));
    image = true;
    await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.keyV);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
    await tester.pump();
    expect(connection.sent, ['\x16']);
    connection.terminal.write('copy me');
    final controller = view.controller!;
    controller.setSelection(connection.terminal.buffer.createAnchor(0, 0),
        connection.terminal.buffer.createAnchor(4, 0));
    String? copied;
    messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
      if (call.method == 'Clipboard.setData') copied = (call.arguments as Map)['text'] as String;
      return null;
    });
    await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
    await tester.sendKeyDownEvent(LogicalKeyboardKey.shiftLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.keyC);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.shiftLeft);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
    await tester.pump();
    expect(copied, contains('copy'));

    expect(find.byTooltip('Закрыть окно'), findsOneWidget);
  });
  testWidgets('Linux shows sidebar and hides mobile keyboard controls', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    await tester.binding.setSurfaceSize(const Size(1400, 900));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: DesktopConnection())));
    await tester.pump();
    expect(find.byType(Drawer), findsOneWidget);
    expect(find.text('Ctrl'), findsNothing);
    expect(find.byTooltip('Открыть клавиатуру'), findsNothing);
    expect(find.byTooltip('Боковая панель'), findsOneWidget);
  });
}
