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
    // Android starts each recognition segment as a new sentence. Only
    // normalize common continuation words, preserving names and acronyms.
    if (prefix.trim().isNotEmpty &&
        !RegExp(r'[.!?…]$').hasMatch(prefix.trimRight())) {
      words = words.replaceFirstMapped(
        RegExp(r'^(Но|И|А|Чтобы|Потому|Если|То|Что|Как|Когда|Или)(?=\s|$)'),
        (m) => m[0]!.toLowerCase(),
      );
    }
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
  bool starting = false, listening = false, recognizing = false;
  bool recording = false, _disposed = false;
  Timer? _finalTimer, _restartTimer;
  int _epoch = 0;
  DictationDraft? _draft;
  bool get busy => recording || starting || listening || recognizing;

  void emit() {
    if (!_disposed) notifyListeners();
  }

  void finishRecognition() {
    _finalTimer?.cancel();
    _draft?.finish();
    ++_epoch; // Ignore any late result from this segment.
    recognizing = false;
    listening = false;
    starting = recording;
    if (recording) {
      _restartTimer?.cancel();
      _restartTimer = Timer(const Duration(milliseconds: 350), () {
        if (recording && !_disposed) startSegment();
      });
    }
    emit();
  }

  void awaitFinal() {
    if (recognizing) return;
    recognizing = true;
    listening = false;
    _finalTimer?.cancel();
    _finalTimer = Timer(const Duration(seconds: 20), () {
      onMessage('Служба распознавания не прислала конец фразы. '
          'Показанный текст сохранён.');
      finishRecognition();
    });
    emit();
  }

  Future<void> toggle() async {
    if (busy) {
      recording = false;
      _restartTimer?.cancel();
      if (recognizing) {
        emit();
        return;
      }
      if (!listening) {
        cancel();
        return;
      }
      awaitFinal();
      try {
        await speech.stop();
      } catch (_) {
        finishRecognition();
      }
      return;
    }
    recording = true;
    await startSegment();
  }

  Future<void> startSegment() async {
    final epoch = ++_epoch;
    starting = true;
    emit();
    try {
      final ready = await speech.initialize(
        options: [SpeechToText.androidNoBluetooth],
        finalTimeout: const Duration(seconds: 20),
        onStatus: (status) {
          if (_disposed || !busy) return;
          if (status == SpeechToText.listeningStatus) {
            if (!recognizing && recording) listening = true;
          } else if (listening) {
            awaitFinal();
          }
          emit();
        },
        onError: (error) {
          if (_disposed || !busy) return;
          final code = error.errorMsg;
          if (code.contains('no_match') || code.contains('speech_timeout')) {
            finishRecognition();
            return;
          }
          recording = false;
          finishRecognition();
          onMessage(
            code.contains('permission')
                ? 'Разреши доступ к микрофону в настройках SNOW.'
                : 'Распознавание недоступно. Полученный текст сохранён.',
          );
        },
      );
      if (_disposed || epoch != _epoch) return;
      if (!ready) {
        recording = false;
        onMessage('Разреши микрофон и проверь службу распознавания речи.');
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
          autoPunctuation: false,
          listenMode: ListenMode.dictation,
          cancelOnError: true,
        ),
        onResult: (result) {
          if (_disposed || epoch != _epoch) return;
          final value = draft.apply(text.text, result.recognizedWords);
          if (value != null) text.value = value;
          if (result.finalResult) finishRecognition();
        },
      );
    } catch (_) {
      if (!_disposed && epoch == _epoch) {
        recording = false;
        finishRecognition();
        onMessage('Не удалось продолжить диктовку. Текст сохранён.');
      }
    } finally {
      if (!_disposed && epoch == _epoch) {
        starting = false;
        emit();
      }
    }
  }

  void cancel() {
    recording = false;
    _restartTimer?.cancel();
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
    _disposed = true;
    _restartTimer?.cancel();
    _finalTimer?.cancel();
    ++_epoch;
    speech.cancel();
    super.dispose();
  }
}
