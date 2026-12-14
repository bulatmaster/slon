import 'package:material_ui/material_ui.dart';
import 'package:xterm/xterm.dart';
import 'interaction_styles.dart';

enum QuickModifier { ctrl, alt, shift }

int _modifierCode(Set<QuickModifier> modifiers) =>
    1 +
    (modifiers.contains(QuickModifier.shift) ? 1 : 0) +
    (modifiers.contains(QuickModifier.alt) ? 2 : 0) +
    (modifiers.contains(QuickModifier.ctrl) ? 4 : 0);

/// xterm's built-in key table misses some modifier combinations.
String? modifiedKeySequence(TerminalKey key, Set<QuickModifier> modifiers) {
  if (modifiers.isEmpty) return null;
  final code = _modifierCode(modifiers);
  return switch (key) {
    TerminalKey.enter => '\x1b[13;${code}u',
    TerminalKey.tab when code == 2 => '\x1b[Z',
    TerminalKey.tab => '\x1b[9;${code}u',
    TerminalKey.backspace when code == 3 => '\x1b\x7f',
    TerminalKey.arrowUp => '\x1b[1;${code}A',
    TerminalKey.arrowDown => '\x1b[1;${code}B',
    TerminalKey.arrowRight => '\x1b[1;${code}C',
    TerminalKey.arrowLeft => '\x1b[1;${code}D',
    TerminalKey.home => '\x1b[1;${code}H',
    TerminalKey.end => '\x1b[1;${code}F',
    TerminalKey.f1 => '\x1b[1;${code}P',
    TerminalKey.f2 => '\x1b[1;${code}Q',
    TerminalKey.f3 => '\x1b[1;${code}R',
    TerminalKey.f4 => '\x1b[1;${code}S',
    _ => null,
  };
}

String shortcutLetter(String character) {
  const russian = 'йцукенгшщзхъфывапролджэячсмитьбюё';
  const latin = "qwertyuiop[]asdfghjkl;'zxcvbnm,.`";
  final index = russian.indexOf(character.toLowerCase());
  return index < 0 ? character.toLowerCase() : latin[index];
}

String modifiedText(String character, Set<QuickModifier> modifiers) {
  final shift = modifiers.contains(QuickModifier.shift);
  final alt = modifiers.contains(QuickModifier.alt);
  if (modifiers.contains(QuickModifier.ctrl)) {
    final key = shortcutLetter(character);
    final code = key.runes.first;
    if (shift || code > 127) {
      return '\x1b[$code;${_modifierCode(modifiers)}u';
    }
    final control = switch (key) {
      ' ' || '2' => 0,
      '/' => 31,
      '?' => 127,
      _ when code >= 97 && code <= 122 => code - 96,
      _ when code >= 64 && code <= 95 => code & 31,
      _ => null,
    };
    if (control == null) return '\x1b[$code;${_modifierCode(modifiers)}u';
    return '${alt ? '\x1b' : ''}${String.fromCharCode(control)}';
  }
  const plain = "`1234567890-=[]\\;',./";
  const shifted = '~!@#\$%^&*()_+{}|:"<>?';
  final index = plain.indexOf(character);
  final text = shift
      ? index < 0
            ? character.toUpperCase()
            : shifted[index]
      : character;
  return '${alt ? '\x1b' : ''}$text';
}

class QuickKeys extends StatelessWidget {
  const QuickKeys({
    super.key,
    required this.modifiers,
    required this.onModifier,
    required this.onKey,
    required this.onEnter,
    required this.onText,
    required this.onControl,
    required this.onCommand,
    required this.onFontSize,
    required this.onPaste,
    required this.accent,
  });

  final Set<QuickModifier> modifiers;
  final ValueChanged<QuickModifier> onModifier;
  final ValueChanged<TerminalKey> onKey;
  final VoidCallback? onEnter;
  final ValueChanged<String> onText, onControl, onCommand;
  final ValueChanged<int> onFontSize;
  final VoidCallback? onPaste;
  final Color accent;

  static const _commands = {
    '/compact': 'Сжать контекст',
    '/status': 'Статус сессии',
    '/model': 'Выбрать модель',
    '/plan': 'Режим планирования',
    '/review': 'Проверить изменения',
    '/diff': 'Показать изменения',
    '/resume': 'Продолжить сессию',
    '/rename': 'Переименовать сессию',
  };
  static const _navigation = {
    'Home': TerminalKey.home,
    'End': TerminalKey.end,
    'PgUp': TerminalKey.pageUp,
    'PgDn': TerminalKey.pageDown,
    'Del': TerminalKey.delete,
    'Ins': TerminalKey.insert,
  };
  static const _controlLetters = ['A', 'D', 'E', 'K', 'L', 'R', 'U', 'W', 'Z'];

  Widget _cap(String label, VoidCallback? onPressed, {bool selected = false}) {
    return OutlinedButton(
      style: withInteractionStyle(OutlinedButton.styleFrom(
        minimumSize: const Size(0, 0),
        padding: const EdgeInsets.symmetric(horizontal: 2),
        tapTargetSize: MaterialTapTargetSize.shrinkWrap,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
        side: BorderSide(color: selected ? accent : const Color(0xff454a45)),
        backgroundColor: selected ? accent : const Color(0xff242725),
        foregroundColor: selected ? const Color(0xff191b1a) : Colors.white,
      )),
      onPressed: onPressed,
      child: FittedBox(
        fit: BoxFit.scaleDown,
        child: Text(label, style: const TextStyle(fontSize: 12)),
      ),
    );
  }

  Widget _row(List<Widget> keys) => SizedBox(
    height: 44,
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (final (index, key) in keys.indexed) ...[
          if (index != 0) const SizedBox(width: 4),
          key,
        ],
      ],
    ),
  );

  Widget _modifier(String label, QuickModifier modifier) => Expanded(
    child: Semantics(
      selected: modifiers.contains(modifier),
      child: _cap(
        label,
        () => onModifier(modifier),
        selected: modifiers.contains(modifier),
      ),
    ),
  );

  Widget _key(String label, TerminalKey key) =>
      Expanded(child: _cap(label, () => onKey(key)));

  Future<void> _chooseCommand(BuildContext context) async {
    final command = await showModalBottomSheet<String>(
      context: context,
      showDragHandle: true,
      useSafeArea: true,
      isScrollControlled: true,
      builder: (sheet) => SafeArea(
        top: false,
        child: ListView(
          shrinkWrap: true,
          padding: const EdgeInsets.only(bottom: 12),
          children: [
            for (final entry in _commands.entries)
              ListTile(
                dense: true,
                title: Text(
                  entry.key,
                  style: const TextStyle(fontFamily: 'monospace'),
                ),
                subtitle: Text(entry.value),
                onTap: () => Navigator.pop(sheet, entry.key),
              ),
          ],
        ),
      ),
    );
    if (command != null && context.mounted) onCommand(command);
  }

  Future<void> _moreKeys(BuildContext context) async {
    final action = await showModalBottomSheet<VoidCallback>(
      context: context,
      showDragHandle: true,
      useSafeArea: true,
      isScrollControlled: true,
      builder: (sheet) {
        Widget key(String label, VoidCallback action) => OutlinedButton(
          onPressed: () => Navigator.pop(sheet, action),
          child: Text(label),
        );
        Widget group(List<Widget> keys) =>
            Wrap(spacing: 6, runSpacing: 4, children: keys);
        return SafeArea(
          top: false,
          child: ListView(
            shrinkWrap: true,
            padding: const EdgeInsets.fromLTRB(12, 0, 12, 16),
            children: [
              group([
                if (onPaste != null) key('Вставить', onPaste!),
                key('Шрифт −', () => onFontSize(-1)),
                key('Шрифт +', () => onFontSize(1)),
              ]),
              const Divider(),
              group([
                for (final entry in _navigation.entries)
                  key(entry.key, () => onKey(entry.value)),
              ]),
              const Divider(),
              group([
                for (var i = 0; i < 12; i++)
                  key(
                    'F${i + 1}',
                    () => onKey(TerminalKey.values[TerminalKey.f1.index + i]),
                  ),
              ]),
              const Divider(),
              group([
                for (final letter in _controlLetters)
                  key('Ctrl $letter', () => onControl(letter)),
              ]),
            ],
          ),
        );
      },
    );
    if (context.mounted) action?.call();
  }

  @override
  Widget build(BuildContext context) => Focus(
    canRequestFocus: false,
    descendantsAreFocusable: false,
    child: Padding(
      padding: const EdgeInsets.fromLTRB(8, 4, 8, 0),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          _row([
            Expanded(
              flex: 2,
              child: _row([
                _key('Esc', TerminalKey.escape),
                _key('Tab', TerminalKey.tab),
                Expanded(child: _cap('/', () => onText('/'))),
                Expanded(
                  flex: 3,
                  child: _cap('Команды', () => _chooseCommand(context)),
                ),
              ]),
            ),
            Expanded(
              child: _row([
                _key('⌫', TerminalKey.backspace),
                _key('↑', TerminalKey.arrowUp),
                Expanded(child: _cap('Enter', onEnter)),
              ]),
            ),
          ]),
          const SizedBox(height: 4),
          _row([
            Expanded(
              flex: 2,
              child: _row([
                _modifier('Ctrl', QuickModifier.ctrl),
                _modifier('Shift', QuickModifier.shift),
                _modifier('Alt', QuickModifier.alt),
                Expanded(
                  child: Tooltip(
                    message: 'Пробел',
                    child: _cap('␣', () => onText(' ')),
                  ),
                ),
                Expanded(
                  child: Tooltip(
                    message: 'Ctrl+C',
                    child: _cap('^C', () => onControl('C')),
                  ),
                ),
                Expanded(
                  child: Tooltip(
                    message: 'Дополнительные клавиши',
                    child: _cap('⋯', () => _moreKeys(context)),
                  ),
                ),
              ]),
            ),
            Expanded(
              child: _row([
                _key('←', TerminalKey.arrowLeft),
                _key('↓', TerminalKey.arrowDown),
                _key('→', TerminalKey.arrowRight),
              ]),
            ),
          ]),
        ],
      ),
    ),
  );
}
