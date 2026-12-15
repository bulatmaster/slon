import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

import 'dictation.dart';

class DictationAudio {
  static const _channel = MethodChannel('slon/platform');

  Future<void> start() => _channel
      .invokeMethod<void>('startDictation')
      .timeout(const Duration(minutes: 2));
  Future<bool> stop() async =>
      await _channel
          .invokeMethod<bool>('stopDictation')
          .timeout(const Duration(seconds: 10)) ??
      false;
  Future<String?> pendingPath() => _channel
      .invokeMethod<String>('pendingDictationPath')
      .timeout(const Duration(seconds: 5));
  Future<void> discard() => _channel.invokeMethod<void>('discardDictation');

  Future<Uint8List> read() async {
    final path = await pendingPath();
    if (path == null) throw StateError('Запись не найдена');
    final file = File(path);
    if (await file.length() > 40 * 1024 * 1024) {
      throw StateError('Запись больше 40 МБ');
    }
    return file.readAsBytes();
  }
}

enum _Stage { idle, starting, recording, stopping, recognizing }

/// Records one continuous file and retains it until its transcript is saved.
class RecordedDictation extends Dictation {
  RecordedDictation(
    this.text, {
    required this.transcribe,
    required this.onMessage,
    required this.onComplete,
    required this.persistDraft,
    this.canTranscribe,
    DictationAudio? audio,
  }) : audio = audio ?? DictationAudio() {
    _restored = _restore();
  }

  final TextEditingController text;
  final Future<String> Function(Uint8List) transcribe;
  final void Function(String) onMessage;
  final VoidCallback onComplete;
  final Future<void> Function() persistDraft;
  final bool Function()? canTranscribe;
  final DictationAudio audio;
  late final Future<void> _restored;

  _Stage _stage = _Stage.idle;
  bool _pending = false, _interrupted = false, _disposed = false;
  bool _draftApplied = false;
  @override
  bool get busy => _stage != _Stage.idle;
  @override
  bool get starting => _stage == _Stage.starting || _stage == _Stage.stopping;
  @override
  bool get listening => _stage == _Stage.recording;
  @override
  bool get recording => listening;
  @override
  bool get recognizing => _stage == _Stage.recognizing;
  @override
  bool get hasPendingAudio => _pending;

  void _emit() {
    if (!_disposed) notifyListeners();
  }

  void _setStage(_Stage stage) {
    _stage = stage;
    _emit();
  }

  Future<void> _restore() async {
    try {
      _pending = await audio.pendingPath() != null;
      _emit();
    } on Exception {
      // A failed restore must still allow the recording controls to open.
    }
  }

  @override
  Future<void> toggle() async {
    await _restored;
    if (_disposed) return;
    if (recording) {
      await _stop(recognize: true);
      return;
    }
    if (busy) return;

    _interrupted = false;
    if (_pending) {
      await _recognize();
      return;
    }
    _setStage(_Stage.starting);
    try {
      await audio.start();
      if (_interrupted || _disposed) {
        await _stop(recognize: false);
      } else {
        _setStage(_Stage.recording);
      }
    } on Exception catch (error) {
      if (!_disposed) {
        onMessage(
          error is PlatformException
              ? error.message ?? 'Не удалось включить микрофон.'
              : 'Не удалось включить микрофон.',
        );
      }
      _setStage(_Stage.idle);
    }
  }

  Future<void> _stop({required bool recognize}) async {
    _setStage(_Stage.stopping);
    try {
      _pending = await audio.stop();
    } on Exception catch (error) {
      if (!_disposed) {
        onMessage(
          error is PlatformException
              ? error.message ?? 'Не удалось завершить запись.'
              : 'Не удалось завершить запись.',
        );
      }
    }
    if (_pending &&
        recognize &&
        !_interrupted &&
        !_disposed &&
        (canTranscribe?.call() ?? true)) {
      await _recognize();
    } else {
      _setStage(_Stage.idle);
    }
  }

  Future<void> _recognize() async {
    _setStage(_Stage.recognizing);
    var complete = false;
    try {
      if (!_draftApplied) {
        final transcript = (await transcribe(await audio.read())).trim();
        if (_disposed) return;
        if (transcript.isEmpty) throw StateError('Речь в записи не распознана');
        final prefix = text.text.trimRight();
        final draft = prefix.isEmpty ? transcript : '$prefix $transcript';
        text.value = TextEditingValue(
          text: draft,
          selection: TextSelection.collapsed(offset: draft.length),
        );
        _draftApplied = true;
      }
      await persistDraft();
      await audio.discard();
      _pending = false;
      _draftApplied = false;
      complete = true;
    } catch (error) {
      if (!_disposed) {
        final detail = error is StateError
            ? error.message
            : 'Не удалось распознать запись';
        onMessage('$detail. Запись сохранена.');
      }
    } finally {
      _setStage(_Stage.idle);
    }
    if (complete && !_interrupted && !_disposed) onComplete();
  }

  @override
  Future<void> discardAudio() async {
    if (busy || !_pending) return;
    _setStage(_Stage.stopping);
    try {
      await audio.discard();
      _pending = false;
      _draftApplied = false;
    } on Exception catch (error) {
      if (!_disposed) {
        onMessage(
          error is PlatformException
              ? error.message ?? 'Не удалось удалить запись.'
              : 'Не удалось удалить запись.',
        );
      }
    } finally {
      _setStage(_Stage.idle);
    }
  }

  @override
  void cancel() {
    _interrupted = true;
    if (recording) unawaited(_stop(recognize: false));
  }

  @override
  void dispose() {
    _disposed = true;
    cancel();
    super.dispose();
  }
}
