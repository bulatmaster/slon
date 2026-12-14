import 'package:flutter/foundation.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:slon/main.dart';
import 'package:slon/interaction_styles.dart';
import 'package:slon/quick_keys.dart';

void main() {
  test('hover and focus use green with a bright outline and readable text', () {
    final style = interactionStyle(filled: true);
    for (final state in [WidgetState.hovered, WidgetState.focused]) {
      final states = {state};
      final background = style.backgroundColor!.resolve(states)!;
      final foreground = style.foregroundColor!.resolve(states)!;
      final border = style.side!.resolve(states)!;
      expect(background.g, greaterThan(background.b));
      expect(border.color.computeLuminance(), greaterThan(background.computeLuminance()));
      expect((foreground.computeLuminance() + .05) / (background.computeLuminance() + .05), greaterThan(4.5));
      expect(border.width, greaterThanOrEqualTo(1.5));
    }
  });
  testWidgets('Filled and text buttons visibly change on mouse hover and keyboard focus', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.linux;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    final filledFocus = FocusNode();
    final textFocus = FocusNode();
    addTearDown(filledFocus.dispose);
    addTearDown(textFocus.dispose);
    final filledStates = WidgetStatesController();
    final textStates = WidgetStatesController();
    final outlinedStates = WidgetStatesController();
    final iconStates = WidgetStatesController();
    addTearDown(filledStates.dispose);
    addTearDown(textStates.dispose);
    addTearDown(outlinedStates.dispose);
    addTearDown(iconStates.dispose);
    await tester.pumpWidget(MaterialApp(theme: slonTheme(), home: Scaffold(body: Center(
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        FilledButton(focusNode: filledFocus, statesController: filledStates, onPressed: () {}, child: const Text('Закрыть')),
        TextButton(focusNode: textFocus, statesController: textStates, onPressed: () {}, child: const Text('Отмена')),
        OutlinedButton(statesController: outlinedStates, onPressed: () {}, child: const Text('Контур')),
        IconButton(statesController: iconStates, onPressed: () {}, icon: const Icon(Icons.settings)),
      ]),
    ))));
    await tester.pumpAndSettle();

    Color? colorOf(Finder finder) => tester.widgetList<Material>(
      find.descendant(of: finder, matching: find.byType(Material)),
    ).map((widget) => widget.color).whereType<Color>().firstOrNull;

    final filled = find.byType(FilledButton);
    final text = find.byType(TextButton);
    final outlined = find.byType(OutlinedButton), icon = find.byType(IconButton);
    final normalFilled = colorOf(filled), normalText = colorOf(text);
    final normalOutlined = colorOf(outlined), normalIcon = colorOf(icon);
    final pointer = await tester.createGesture(kind: PointerDeviceKind.mouse);
    await pointer.addPointer(location: Offset.zero);
    await pointer.moveTo(tester.getCenter(filled));
    await tester.pumpAndSettle();
    expect(filledStates.value, contains(WidgetState.hovered));
    expect(colorOf(filled), isNot(normalFilled));
    await pointer.moveTo(tester.getCenter(text));
    await tester.pumpAndSettle();
    expect(textStates.value, contains(WidgetState.hovered));
    expect(colorOf(text), isNot(normalText));
    await pointer.moveTo(tester.getCenter(outlined));
    await tester.pumpAndSettle();
    expect(outlinedStates.value, contains(WidgetState.hovered));
    expect(colorOf(outlined), isNot(normalOutlined));
    await pointer.moveTo(tester.getCenter(icon));
    await tester.pumpAndSettle();
    expect(iconStates.value, contains(WidgetState.hovered));
    expect(colorOf(icon), isNot(normalIcon));
    await pointer.removePointer();
    filledFocus.requestFocus();
    await tester.pumpAndSettle();
    expect(filledStates.value, contains(WidgetState.focused));
    expect(colorOf(filled), isNot(normalFilled));
    textFocus.requestFocus();
    await tester.pumpAndSettle();
    expect(textStates.value, contains(WidgetState.focused));
    expect(colorOf(text), isNot(normalText));
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('Custom-colored terminal buttons also highlight on hover', (tester) async {
    await tester.pumpWidget(MaterialApp(theme: slonTheme(), home: Scaffold(body: Center(
      child: QuickKeys(modifiers: const {QuickModifier.ctrl}, onModifier: (_) {}, onKey: (_) {},
        onEnter: () {}, onText: (_) {}, onControl: (_) {}, onCommand: (_) {},
        onFontSize: (_) {}, onPaste: () {}, accent: green),
    ))));
    await tester.pumpAndSettle();
    final control = find.ancestor(of: find.text('Ctrl'), matching: find.byType(OutlinedButton)).first;
    Color? color() => tester.widgetList<Material>(find.descendant(of: control, matching: find.byType(Material)))
        .map((widget) => widget.color).whereType<Color>().firstOrNull;
    final normal = color();
    final pointer = await tester.createGesture(kind: PointerDeviceKind.mouse);
    await pointer.addPointer(location: Offset.zero);
    await pointer.moveTo(tester.getCenter(control));
    await tester.pumpAndSettle();
    expect(color(), isNot(normal));
    await pointer.removePointer();
  });
}
