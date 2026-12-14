import 'package:material_ui/material_ui.dart';

const _highlight = Color(0xff315a3d);
const _focusBorder = Color(0xffb9efa8);

ButtonStyle interactionStyle({bool filled = false}) => ButtonStyle(
  backgroundColor: WidgetStateProperty.resolveWith((states) {
    if (states.contains(WidgetState.disabled)) return null;
    if (states.contains(WidgetState.focused) || states.contains(WidgetState.hovered)) {
      return _highlight;
    }
    return null;
  }),
  foregroundColor: WidgetStateProperty.resolveWith((states) {
    if (states.contains(WidgetState.disabled)) return null;
    if (states.contains(WidgetState.focused) || states.contains(WidgetState.hovered)) {
      return const Color(0xfff2fff0);
    }
    return null;
  }),
  side: WidgetStateProperty.resolveWith((states) =>
      !states.contains(WidgetState.disabled) &&
          (states.contains(WidgetState.focused) || states.contains(WidgetState.hovered))
          ? BorderSide(color: _focusBorder, width: states.contains(WidgetState.focused) ? 2 : 1.5) : null),
);

/// Keep custom idle/disabled colors while applying the shared interaction states.
ButtonStyle withInteractionStyle(ButtonStyle base) {
  final interaction = interactionStyle();
  return base.copyWith(
    backgroundColor: WidgetStateProperty.resolveWith((states) =>
        interaction.backgroundColor?.resolve(states) ?? base.backgroundColor?.resolve(states)),
    foregroundColor: WidgetStateProperty.resolveWith((states) =>
        interaction.foregroundColor?.resolve(states) ?? base.foregroundColor?.resolve(states)),
    side: WidgetStateProperty.resolveWith((states) =>
        interaction.side?.resolve(states) ?? base.side?.resolve(states)),
  );
}
