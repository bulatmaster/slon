import 'dart:typed_data';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/recorded_dictation.dart';

class TestAudio extends DictationAudio {
  final sample = Uint8List.fromList([1, 2, 3, 4]);
  bool active = false, pending = false;

  @override
  Future<void> start() async => active = true;

  @override
  Future<bool> stop() async {
    active = false;
    return pending = true;
  }

  @override
  Future<String?> pendingPath() async => pending ? 'recording.m4a' : null;

  @override
  Future<Uint8List> read() async => sample;

  @override
  Future<void> discard() async => pending = false;
}

void main() {
  test(
    'Recording continues offline and is recognized after reconnection',
    () async {
      final text = TextEditingController();
      final audio = TestAudio();
      var connected = true;
      var attempts = 0;
      final voice = RecordedDictation(
        text,
        audio: audio,
        canTranscribe: () => connected,
        transcribe: (bytes) async {
          attempts++;
          expect(bytes, audio.sample);
          return 'Начало и последние слова';
        },
        onMessage: fail,
        persistDraft: () async {},
        onComplete: () {},
      );
      await voice.toggle();
      connected = false;
      expect(voice.recording, isTrue);
      expect(audio.active, isTrue);
      await voice.toggle();
      expect(audio.active, isFalse);
      expect(voice.hasPendingAudio, isTrue);
      expect(attempts, 0);
      connected = true;
      await voice.toggle();
      expect(attempts, 1);
      expect(text.text, 'Начало и последние слова');
      expect(voice.hasPendingAudio, isFalse);
      voice.dispose();
      text.dispose();
    },
  );

  test(
    'Recorded dictation sends the whole file and preserves the ending',
    () async {
      final text = TextEditingController(text: 'Предыдущая фраза.');
      final audio = TestAudio();
      final events = <String>[];
      final voice = RecordedDictation(
        text,
        audio: audio,
        transcribe: (bytes) async {
          expect(bytes, audio.sample);
          expect(audio.active, isFalse);
          return 'Начало и самые последние слова.';
        },
        onMessage: fail,
        persistDraft: () async {
          expect(audio.pending, isTrue);
          events.add('saved');
        },
        onComplete: () {
          expect(audio.pending, isFalse);
          events.add('complete');
        },
      );
      await voice.toggle();
      expect(voice.recording, isTrue);
      await voice.toggle();
      expect(text.text, 'Предыдущая фраза. Начало и самые последние слова.');
      expect(events, ['saved', 'complete']);
      expect(voice.busy, isFalse);
      voice.dispose();
      text.dispose();
    },
  );

  test(
    'An interrupted dictation keeps the audio and can retry after a failure',
    () async {
      final text = TextEditingController();
      final audio = TestAudio();
      var attempts = 0, completions = 0;
      final messages = <String>[];
      final voice = RecordedDictation(
        text,
        audio: audio,
        transcribe: (_) async {
          if (++attempts == 1) throw StateError('Соединение прервано');
          return 'Текст после повтора';
        },
        onMessage: messages.add,
        persistDraft: () async {},
        onComplete: () => completions++,
      );
      await voice.toggle();
      voice.cancel();
      await Future<void>.delayed(Duration.zero);
      expect(voice.hasPendingAudio, isTrue);
      expect(attempts, 0);
      await voice.toggle();
      expect(voice.hasPendingAudio, isTrue);
      expect(messages.single, contains('Запись сохранена'));
      await voice.toggle();
      expect(text.text, 'Текст после повтора');
      expect(voice.hasPendingAudio, isFalse);
      expect(completions, 1);
      voice.dispose();
      text.dispose();
    },
  );
}
