import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:speech_to_text/speech_to_text.dart';

/// Partial hypotheses replace one another, never the user's existing draft.
class DictationDraft {
  DictationDraft(TextEditingValue value) {
    final selection = value.selection;
    final start = selection.isValid ? selection.start : value.text.length;
    final end = selection.isValid ? selection.end : value.text.length;
    prefix = value.text.substring(0, start);
    suffix = value.text.substring(end);
    lastText = value.text;
  }
  late final String prefix, suffix;
  late String lastText;
  bool _finished = false;
  int _wordCount = 0;
  void finish() => _finished = true;
  TextEditingValue? apply(String current, String words) {
    if (_finished || current != lastText || words.trim().isEmpty) return null;
    // Android may retract most of a partial transcript, including in the
    // automatic final result. Never let that delete already displayed words.
    words = words.trim();
    final wordCount = words.split(RegExp(r'\s+')).length;
    if (wordCount < _wordCount) return null;
    _wordCount = wordCount;
    final left = prefix.isNotEmpty && !RegExp(r'\s$').hasMatch(prefix)
        ? '$prefix '
        : prefix;
    final right = suffix.isNotEmpty && !RegExp(r'^[\s.,!?;:]').hasMatch(suffix)
        ? ' $suffix'
        : suffix;
    lastText = '$left$words$right';
    return TextEditingValue(
      text: lastText,
      selection: TextSelection.collapsed(offset: left.length + words.length),
    );
  }
}

class VoiceDictation extends ChangeNotifier {
  VoiceDictation(this.text, {required this.onMessage, SpeechToText? recognizer})
    : speech = recognizer ?? SpeechToText();
  final TextEditingController text;
  final void Function(String) onMessage;
  final SpeechToText speech;
  bool starting = false,
      listening = false,
      recognizing = false,
      _disposed = false;
  Timer? _finalTimer;
  int _epoch = 0;
  DictationDraft? _draft;
  bool get busy => starting || listening || recognizing;
  void finishRecognition() {
    _finalTimer?.cancel();
    _draft?.finish();
    recognizing = false;
    listening = false;
    emit();
  }

  void awaitFinal() {
    if (recognizing) return;
    recognizing = true;
    listening = false;
    _finalTimer?.cancel();
    _finalTimer = Timer(const Duration(seconds: 8), () {
      finishRecognition();
      onMessage(
        'Распознавание завершено по таймауту. Полученный текст сохранён.',
      );
    });
    emit();
  }

  void emit() {
    if (!_disposed) notifyListeners();
  }

  Future<void> toggle() async {
    if (starting || recognizing) return;
    if (listening) {
      awaitFinal();
      try {
        await speech.stop();
      } catch (_) {
        finishRecognition();
      }
      return;
    }
    final epoch = ++_epoch;
    starting = true;
    emit();
    try {
      final ready = await speech.initialize(
        options: [SpeechToText.androidNoBluetooth],
        finalTimeout: const Duration(seconds: 8),
        onStatus: (status) {
          if (_disposed) return;
          if (status == SpeechToText.listeningStatus) {
            if (!recognizing) listening = true;
          } else if (listening) {
            awaitFinal();
          }
          emit();
        },
        onError: (error) {
          if (_disposed) return;
          finishRecognition();
          starting = false;
          emit();
          final code = error.errorMsg;
          if (code.contains('no_match') || code.contains('speech_timeout')) {
            onMessage('Речь не распознана. Нажми микрофон и попробуй ещё раз.');
          } else if (code.contains('permission')) {
            onMessage('Разреши доступ к микрофону в настройках SLON.');
          } else if (code.contains('network')) {
            onMessage(
              'Для распознавания сейчас нужен интернет. Текст сохранён.',
            );
          } else {
            onMessage('Диктовка остановлена. Можно попробовать ещё раз.');
          }
        },
      );
      if (_disposed || epoch != _epoch) return;
      if (!ready) {
        onMessage(
          'Разреши микрофон и проверь службу распознавания речи на телефоне.',
        );
        return;
      }
      final locales = await speech.locales();
      if (_disposed || epoch != _epoch) return;
      final russian = locales
          .where((l) => l.localeId.toLowerCase().startsWith('ru'))
          .firstOrNull;
      final draft = DictationDraft(text.value);
      _draft = draft;
      listening = true;
      await speech.listen(
        listenOptions: SpeechListenOptions(
          localeId: russian?.localeId ?? 'ru-RU',
          listenFor: const Duration(minutes: 2),
          pauseFor: const Duration(seconds: 6),
          partialResults: true,
          autoPunctuation: true,
          listenMode: ListenMode.dictation,
          cancelOnError: true,
        ),
        onResult: (result) {
          if (_disposed || epoch != _epoch) return;
          final value = draft.apply(text.text, result.recognizedWords);
          if (value != null) text.value = value;
          if (result.finalResult) {
            finishRecognition();
          }
        },
      );
    } catch (_) {
      if (!_disposed && epoch == _epoch) {
        listening = false;
        onMessage(
          'Не удалось запустить диктовку. Проверь разрешение микрофона.',
        );
      }
    } finally {
      if (!_disposed && epoch == _epoch) {
        starting = false;
        emit();
      }
    }
  }

  void cancel() {
    _finalTimer?.cancel();
    recognizing = false;
    _draft?.finish();
    ++_epoch;
    starting = false;
    listening = false;
    speech.cancel();
    emit();
  }

  @override
  void dispose() {
    _finalTimer?.cancel();
    _disposed = true;
    ++_epoch;
    speech.cancel();
    super.dispose();
  }
}
