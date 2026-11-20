import 'dart:async';

import 'package:flutter/services.dart';
import 'package:xterm/xterm.dart';

/// Gives the Android keyboard one word to compose before it goes to the PTY.
class TerminalIme with TextInputClient {
  TerminalIme({
    required this.terminal,
    required this.onComposing,
    required this.scrollToBottom,
    required this.isKeyboardVisible,
  });

  final Terminal terminal;
  final void Function(String?) onComposing;
  final void Function() scrollToBottom;
  final bool Function() isKeyboardVisible;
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
  bool _checking = false;
  bool get isComposing => !_value.composing.isCollapsed;
  String? get composingText => isComposing && _value.isComposingRangeValid
      ? _value.composing.textInside(_value.text)
      : null;

  Future<bool> _isRussian() async {
    try {
      return await _platform.invokeMethod<bool>('isRussianKeyboard') ?? false;
    } on PlatformException {
      return false;
    } on MissingPluginException {
      return false;
    }
  }

  Future<void> show() async {
    final generation = ++_generation;
    final russian = await _isRussian();
    if (generation != _generation) return;
    if (_connection?.attached != true ||
        (russian != _russian && !isComposing)) {
      _attach(russian);
    }
    _connection!.show();
    _languageTimer ??= Timer.periodic(
      const Duration(milliseconds: 350),
      (_) => _checkLayout(),
    );
  }

  void _attach(bool russian) {
    if (_connection?.attached == true) _connection!.close();
    _russian = russian;
    _value = _initial;
    _connection = TextInput.attach(
      this,
      TextInputConfiguration(
        autocorrect: russian,
        enableSuggestions: russian,
        enableIMEPersonalizedLearning: false,
        inputAction: TextInputAction.newline,
        keyboardAppearance: Brightness.dark,
      ),
    )..setEditingState(_initial);
  }

  Future<void> _checkLayout() async {
    if (_connection?.attached != true ||
        !isKeyboardVisible() ||
        isComposing ||
        _checking) {
      return;
    }
    final generation = _generation;
    _checking = true;
    try {
      final russian = await _isRussian();
      if (generation == _generation &&
          _connection?.attached == true &&
          isKeyboardVisible() &&
          !isComposing &&
          russian != _russian) {
        _attach(russian);
        _connection!.show();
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
      final inserted = text.startsWith(_initial.text)
          ? text.substring(_initial.text.length)
          : text;
      terminal.textInput(inserted.replaceAll('\n', '\r'));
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
    _value = value;
    final composing = composingText;
    if (composing != null) {
      onComposing(composing);
      scrollToBottom();
    } else {
      _commit();
    }
  }

  @override
  void performAction(TextInputAction action) {
    if (action == TextInputAction.newline || action == TextInputAction.done) {
      flush();
      terminal.keyInput(TerminalKey.enter);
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
