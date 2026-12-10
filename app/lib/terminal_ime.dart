import 'dart:async';
import 'dart:ui' show Locale;

import 'package:flutter/services.dart';
import 'package:xterm/xterm.dart';

/// Gives the mobile keyboard one word to compose before it goes to the PTY.
class TerminalIme with TextInputClient {
  TerminalIme({
    required this.terminal,
    required this.onComposing,
    required this.scrollToBottom,
    required this.isKeyboardVisible,
    this.onShortcutText,
    this.onShortcutKey,
  });

  final Terminal terminal;
  final void Function(String?) onComposing;
  final void Function() scrollToBottom;
  final bool Function() isKeyboardVisible;
  final bool Function(String)? onShortcutText;
  final bool Function(TerminalKey)? onShortcutKey;
  static const _platform = MethodChannel('slon/platform');
  // The prefix lets IMEs that send text deletions instead of Backspace
  // delete from the terminal even when there's no word being composed.
  static const _initial = TextEditingValue(
    text: '  ',
    selection: TextSelection.collapsed(offset: 2),
  );
  TextEditingValue _value = _initial;
  TextInputConnection? _connection;
  Timer? _languageTimer;
  int _generation = 0;
  bool _russian = false;
  bool _preferEnglish = false;
  bool _reportedRussian = false;
  bool _inferredRussian = false;
  bool _checking = false;
  static final _russianWord = RegExp(r'^[А-Яа-яЁё]+$');
  String _insertedText(String text) => text.startsWith(_initial.text)
      ? text.substring(_initial.text.length)
      : text;
  bool get isComposing => _value.text.length > _initial.text.length;
  String? get composingText => isComposing ? _insertedText(_value.text) : null;

  Future<bool> _isRussian() async {
    try {
      return await _platform.invokeMethod<bool>('isRussianKeyboard') ?? false;
    } on PlatformException {
      return false;
    } on MissingPluginException {
      return false;
    }
  }

  Future<void> show({bool preferEnglish = false}) async {
    final generation = ++_generation;
    final reported = await _isRussian();
    if (generation != _generation) return;
    final russian = _keyboardLanguage(reported) && !preferEnglish;
    final preferenceChanged = _preferEnglish != preferEnglish;
    _preferEnglish = preferEnglish;
    if (_connection?.attached != true ||
        preferenceChanged ||
        (preferEnglish && !isKeyboardVisible()) ||
        (russian != _russian && !isComposing)) {
      _attach(russian, value: _value);
    }
    _connection!.show();
    _languageTimer ??= Timer.periodic(
      const Duration(milliseconds: 350),
      (_) => _checkLayout(),
    );
  }

  bool _keyboardLanguage(bool reported) {
    if (reported != _reportedRussian) _inferredRussian = false;
    _reportedRussian = reported;
    return reported || _inferredRussian;
  }

  void _attach(bool russian, {TextEditingValue value = _initial}) {
    if (_connection?.attached == true) _connection!.close();
    _russian = russian;
    _value = value;
    _connection = TextInput.attach(
      this,
      TextInputConfiguration(
        autocorrect: russian,
        enableSuggestions: russian,
        enableIMEPersonalizedLearning: false,
        hintLocales: _preferEnglish ? const [Locale('en', 'US')] : const [],
        inputAction: TextInputAction.newline,
        keyboardAppearance: Brightness.dark,
      ),
    )..setEditingState(value);
  }

  Future<void> _checkLayout() async {
    if (_preferEnglish ||
        _connection?.attached != true ||
        !isKeyboardVisible() ||
        isComposing ||
        _checking) {
      return;
    }
    final generation = _generation;
    _checking = true;
    try {
      final reported = await _isRussian();
      if (generation == _generation &&
          _connection?.attached == true &&
          isKeyboardVisible() &&
          !isComposing) {
        final russian = _keyboardLanguage(reported);
        if (russian != _russian) {
          _attach(russian);
          _connection!.show();
        }
      }
    } finally {
      _checking = false;
    }
  }

  void close() {
    _generation++;
    _languageTimer?.cancel();
    _languageTimer = null;
    if (_connection?.attached == true) _connection!.close();
    _connection = null;
    _preferEnglish = false;
    _inferredRussian = false;
    if (isComposing) onComposing(null);
    _value = _initial;
  }

  void flush() {
    if (isComposing) _commit();
  }

  void _commit() {
    final text = _value.text;
    if (text == ' ' || text.isEmpty) {
      for (var i = text.length; i < _initial.text.length; i++) {
        terminal.keyInput(TerminalKey.backspace);
      }
    } else if (text != _initial.text) {
      terminal.textInput(_insertedText(text).replaceAll('\n', '\r'));
    }
    _value = _initial;
    onComposing(null);
    if (_connection?.attached == true) _connection!.setEditingState(_initial);
    if (text != _initial.text) scrollToBottom();
  }

  @override
  TextEditingValue get currentTextEditingValue => _value;

  @override
  AutofillScope? get currentAutofillScope => null;

  @override
  void updateEditingValue(TextEditingValue value) {
    if (_connection?.attached != true || value == _value) return;
    final inserted = _insertedText(value.text);
    if (!isComposing &&
        ((value.text.startsWith(_initial.text) &&
                onShortcutText?.call(inserted) == true) ||
            (value.text == ' ' &&
                onShortcutKey?.call(TerminalKey.backspace) == true))) {
      _connection?.setEditingState(_initial);
      return;
    }
    _value = value;
    final russianWord = _russianWord.hasMatch(inserted);
    if (russianWord && !_russian) {
      // Some multilingual keyboards report a Latin subtype while typing Cyrillic.
      _preferEnglish = false;
      _inferredRussian = true;
      _attach(true, value: value);
      _connection!.show();
    }
    if (_inferredRussian && RegExp(r'^[A-Za-z]').hasMatch(inserted)) {
      _inferredRussian = false;
      _commit();
      _attach(_reportedRussian);
      _connection!.show();
      return;
    }
    if (value.text.startsWith(_initial.text) &&
        (russianWord ||
            (_russian &&
                value.isComposingRangeValid &&
                !value.composing.isCollapsed))) {
      // Keep the word in the IME buffer even when it sends collapsed ranges
      // for individual letters, so it can replace the word at the next space.
      onComposing(inserted);
      scrollToBottom();
    } else {
      _commit();
    }
  }

  @override
  void performAction(TextInputAction action) {
    if (action == TextInputAction.newline || action == TextInputAction.done) {
      flush();
      if (onShortcutKey?.call(TerminalKey.enter) != true) {
        terminal.keyInput(TerminalKey.enter);
      }
      scrollToBottom();
    }
  }

  @override
  void connectionClosed() => close();

  @override
  void performPrivateCommand(String action, Map<String, dynamic> data) {}

  @override
  void updateFloatingCursor(RawFloatingCursorPoint point) {}

  @override
  void showAutocorrectionPromptRect(int start, int end) {}
}
