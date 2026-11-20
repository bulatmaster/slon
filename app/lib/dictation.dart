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
  static final _capitalizedConnector = RegExp(
    r'(^|[а-яёa-z0-9,]\s)(Но|И|А|Чтобы|Потому|Если|То|Что|Как|Когда|Или|Вот|Даже|Ещё|Так|Там|Тут)(?=\s|$)',
  );
  void finish() => _finished = true;
  TextEditingValue? apply(String current, String words) {
    if (_finished || current != lastText || words.trim().isEmpty) return null;
    // Android may retract most of a partial transcript, including in the
    // automatic final result. Never let that delete already displayed words.
    words = words.trim();
    // Android starts each recognition segment as a new sentence. Only
    // normalize common continuation words, preserving names and acronyms.
    final continuesSentence =
        prefix.trim().isNotEmpty &&
        !RegExp(r'[.!?…]$').hasMatch(prefix.trimRight());
    words = words.replaceAllMapped(_capitalizedConnector, (match) {
      if (match.start == 0 && match[1]!.isEmpty && !continuesSentence) {
        return match[0]!;
      }
      return '${match[1]}${match[2]!.toLowerCase()}';
    });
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

abstract class Dictation extends ChangeNotifier {
  bool get busy;
  bool get starting;
  bool get listening;
  bool get recognizing;
  bool get recording;
  bool get hasPendingAudio => false;
  Future<void> discardAudio() async {}
  Future<void> toggle();
  void cancel();
}

class VoiceDictation extends Dictation {
  VoiceDictation(
    this.text, {
    required this.onMessage,
    this.onComplete,
    SpeechToText? recognizer,
  }) : speech = recognizer ?? SpeechToText();
  static const _speechPause = Duration(milliseconds: 2500);
  static const _finalWait = Duration(seconds: 5);
  final TextEditingController text;
  final void Function(String) onMessage;
  final void Function()? onComplete;
  final SpeechToText speech;
  @override
  bool starting = false, listening = false, recognizing = false;
  @override
  bool recording = false;
  bool _disposed = false;
  bool _stopRequested = false;
  Timer? _finalTimer, _restartTimer;
  int _epoch = 0;
  DictationDraft? _draft;
  @override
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
    if (!recording && _stopRequested) {
      _stopRequested = false;
      onComplete?.call();
    }
  }

  void awaitFinal() {
    if (recognizing) return;
    recognizing = true;
    listening = false;
    _finalTimer?.cancel();
    _finalTimer = Timer(_finalWait, () {
      if (!recording) {
        onMessage(
          'Служба распознавания не прислала конец фразы. '
          'Показанный текст сохранён.',
        );
      }
      finishRecognition();
    });
    emit();
  }

  @override
  Future<void> toggle() async {
    if (busy) {
      recording = false;
      _stopRequested = true;
      _restartTimer?.cancel();
      if (recognizing) {
        emit();
        return;
      }
      if (!listening) {
        finishRecognition();
        return;
      }
      awaitFinal();
      final epoch = _epoch;
      try {
        await speech.stop();
      } catch (_) {
        if (!_disposed && epoch == _epoch) finishRecognition();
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
        // This class keeps partial results and owns the final deadline.
        finalTimeout: Duration.zero,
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
                ? 'Разреши доступ к микрофону в настройках SLON.'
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
      final draft = DictationDraft(text.value);
      _draft = draft;
      listening = true;
      await speech.listen(
        listenOptions: SpeechListenOptions(
          localeId: 'ru-RU',
          listenFor: const Duration(minutes: 2),
          pauseFor: _speechPause,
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

  @override
  void cancel() {
    recording = false;
    _stopRequested = false;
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
