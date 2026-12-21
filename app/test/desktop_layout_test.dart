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
  void send(String value) => sent.add(value);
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
  testWidgets('Claude marker uses the terminal font in the sidebar and header', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    await tester.binding.setSurfaceSize(const Size(1400, 900));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final connection = DesktopConnection()..windows = [
      {'id': '@1', 'title': 'Claude chat', 'titleMarker': '✳', 'group': 'Project', 'active': true},
      {'id': '@2', 'title': 'Other', 'group': 'Project', 'active': false, 'bell': true},
    ];
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
    await tester.pumpAndSettle();
    expect(find.text('✳'), findsNWidgets(2));
    expect(find.text('Claude chat'), findsNWidgets(2));
    for (final marker in tester.widgetList<Text>(find.text('✳'))) {
      expect(marker.style?.fontFamily, 'DejaVu Sans Mono');
    }
    expect(find.byIcon(Icons.notifications_active), findsOneWidget);
  });

  testWidgets('Linux header drags across both panels without clicking controls', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    await tester.binding.setSurfaceSize(const Size(1400, 900));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final calls = <String>[];
    const channel = MethodChannel('slon/desktop');
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call.method);
      return null;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    final connection = DesktopConnection()..windows = [
      {'id': '@1', 'title': 'Chat', 'group': 'Project', 'active': true},
    ];
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('window-controls-divider')), findsOneWidget);
    final close = find.byTooltip('Закрыть окно');
    for (final point in [
      const Offset(2, 2),
      const Offset(310, 20),
      const Offset(850, 42),
      tester.getCenter(close),
    ]) {
      await tester.dragFrom(point, const Offset(-60, 60), kind: PointerDeviceKind.mouse);
      await tester.pumpAndSettle();
      expect(calls, ['drag'], reason: 'Drag from $point');
      calls.clear();
    }
    await tester.tap(close);
    await tester.pumpAndSettle();
    expect(calls, ['close']);
    await tester.dragFrom(const Offset(85, 65), const Offset(60, 0), kind: PointerDeviceKind.mouse);
    expect(calls, ['close']);
  });

  testWidgets('Desktop shortcuts are consumed before terminal text insertion', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    await tester.binding.setSurfaceSize(const Size(1400, 900));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final connection = DesktopConnection()..windows = [
      {'id': '@1', 'title': 'Chat', 'group': 'Project', 'path': '/project', 'active': true},
    ];
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
    await tester.pumpAndSettle();
    tester.widget<TerminalView>(find.byType(TerminalView)).focusNode!.requestFocus();
    await tester.pump();
    Future<void> combo(LogicalKeyboardKey logical, PhysicalKeyboardKey physical, String character) async {
      await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
      await tester.sendKeyDownEvent(LogicalKeyboardKey.shiftLeft);
      await tester.sendKeyEvent(logical, physicalKey: physical, character: character);
      await tester.sendKeyUpEvent(LogicalKeyboardKey.shiftLeft);
      await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
      await tester.pumpAndSettle();
    }
    await combo(LogicalKeyboardKey.keyB, PhysicalKeyboardKey.keyB, 'B');
    expect(find.byType(Drawer), findsNothing);
    expect(connection.sent, isEmpty);
    await combo(LogicalKeyboardKey.keyT, PhysicalKeyboardKey.keyT, 'T');
    expect(connection.actions.where((v) => v == 'new:null'), hasLength(1));
    await combo(LogicalKeyboardKey.keyE, PhysicalKeyboardKey.keyE, 'E');
    expect(find.text('Поиск и последние вкладки'), findsOneWidget);
    expect(connection.actions.where((v) => v.startsWith('preview-start:')), hasLength(1));
    expect(connection.sent, isEmpty);
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pumpAndSettle();
    await combo(LogicalKeyboardKey.keyE, PhysicalKeyboardKey.keyE, 'У');
    expect(find.text('Поиск и последние вкладки'), findsOneWidget);
    expect(connection.sent, isEmpty);
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pumpAndSettle();
    await combo(LogicalKeyboardKey.keyW, PhysicalKeyboardKey.keyW, 'W');
    expect(find.text('Закрыть вкладку?'), findsOneWidget);
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pumpAndSettle();
    expect(connection.sent, isEmpty);
    await tester.sendKeyEvent(LogicalKeyboardKey.keyP, character: 'p');
    await tester.pump();
    expect(connection.sent.join(), 'p');
    await combo(LogicalKeyboardKey.keyP, PhysicalKeyboardKey.keyP, 'P');
    expect(find.text('Поиск и последние вкладки'), findsNothing);
  });
  testWidgets('creating a tab from sidebar focuses the terminal', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    await tester.binding.setSurfaceSize(const Size(1400, 900));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final connection = DesktopConnection()..windows = [
      {'id': '@1', 'title': 'Chat', 'group': 'Project', 'active': true},
    ];
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
    await tester.pumpAndSettle();
    await tester.tap(find.byType(TextField).first);
    await tester.pump();
    expect(tester.widget<TerminalView>(find.byType(TerminalView)).focusNode!.hasFocus, isFalse);
    await tester.tap(find.byTooltip('Новая вкладка (Ctrl+Shift+T)').first);
    await tester.pumpAndSettle();
    expect(connection.actions, contains('new:null'));
    expect(tester.widget<TerminalView>(find.byType(TerminalView)).focusNode!.hasFocus, isTrue);
  });
  testWidgets('dropped local paths are pasted only over the terminal with shell quoting', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    await tester.binding.setSurfaceSize(const Size(1400, 900));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final connection = DesktopConnection()..windows = [
      {'id': '@1', 'title': 'Chat', 'group': 'Project', 'active': true},
    ];
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
    await tester.pumpAndSettle();
    final point = tester.getCenter(find.byType(TerminalView));
    Future<void> drop(double x, double y) async {
      const codec = StandardMethodCodec();
      await tester.binding.defaultBinaryMessenger.handlePlatformMessage('slon/desktop',
        codec.encodeMethodCall(MethodCall('dropFiles', {'x': x, 'y': y,
          'paths': ["/tmp/a b's.png", '/tmp/other;file']})), null);
      await tester.pump();
    }
    await drop(20, 200);
    expect(connection.sent, isEmpty);
    await drop(point.dx, point.dy);
    expect(connection.sent, ["'/tmp/a b'\\''s.png' '/tmp/other;file'"]);
    expect(tester.widget<TerminalView>(find.byType(TerminalView)).focusNode!.hasFocus, isTrue);
  });
  testWidgets('Ctrl Tab follows the sidebar project order across groups', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    await tester.binding.setSurfaceSize(const Size(1400, 900));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final connection = DesktopConnection()..windows = [
      {'id': '@b', 'title': 'B1', 'group': 'Default', 'path': '/b', 'active': false},
      {'id': '@a1', 'title': 'A1', 'group': 'A', 'path': '/a', 'active': true},
      {'id': '@c', 'title': 'C1', 'group': 'C', 'path': '/c', 'active': false},
      {'id': '@a2', 'title': 'A2', 'group': 'A', 'path': '/a', 'active': false},
    ];
    await tester.pumpWidget(MaterialApp(home: Workspace(connection: connection)));
    await tester.pumpAndSettle();
    await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.tab);
    await tester.pumpAndSettle();
    expect(connection.current?['id'], '@a2');
    await tester.sendKeyEvent(LogicalKeyboardKey.tab);
    await tester.pumpAndSettle();
    expect(connection.current?['id'], '@b');
    await tester.sendKeyDownEvent(LogicalKeyboardKey.shiftLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.tab);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.shiftLeft);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
    await tester.pumpAndSettle();
    expect(connection.current?['id'], '@a2');
  });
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
    await tester.sendKeyEvent(LogicalKeyboardKey.keyE);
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
  testWidgets('Picker button is absent and mouse opens tab menu', (tester) async {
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
    final pickerButton = find.byTooltip('Поиск и последние вкладки (Ctrl+Shift+E)');
    expect(pickerButton, findsNothing);
    expect(find.text('Отключиться'), findsNothing);
    await tester.tap(find.text('First chat').first, buttons: kSecondaryMouseButton);
    await tester.pumpAndSettle();
    expect(find.text('Переименовать'), findsOneWidget);
    expect(find.text('F2'), findsOneWidget);
    expect(find.text('Ctrl+Shift+W'), findsOneWidget);
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Second chat').first, buttons: kSecondaryMouseButton);
    await tester.pumpAndSettle();
    expect(find.text('Переименовать'), findsOneWidget);
    expect(find.text('F2'), findsNothing);
    expect(find.text('Ctrl+Shift+W'), findsNothing);
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pumpAndSettle();
    await tester.tap(find.byType(TextField).first);
    await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
    await tester.sendKeyDownEvent(LogicalKeyboardKey.shiftLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.keyE);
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
    expect(connection.actions, contains('select:@1:null'));
    for (final row in connection.windows) { row['active'] = row['id'] == '@0'; }
    connection.emit();
    await tester.pump();
    await tester.sendKeyEvent(LogicalKeyboardKey.f2);
    await tester.pumpAndSettle();
    expect(find.text('Название вкладки'), findsOneWidget);
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pumpAndSettle();
    await tester.tap(find.byType(TextField).first);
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
    await shortcut(LogicalKeyboardKey.keyE);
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
    expect(find.byTooltip('Боковая панель (Ctrl+Shift+B)'), findsOneWidget);
  });
}
