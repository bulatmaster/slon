import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/dictation.dart';
import 'package:speech_to_text/speech_to_text.dart';
import 'package:speech_to_text/speech_recognition_result.dart';

class FakeSpeech implements SpeechToText {
  dynamic result;
  dynamic status;
  int listens = 0;
  void words(String words, {bool finalResult = false}) => result(
    SpeechRecognitionResult.fromJson({
      'alternates': [
        {'recognizedWords': words, 'confidence': 1.0},
      ],
      'resultType': finalResult ? 2 : 0,
    }),
  );
  @override
  dynamic noSuchMethod(Invocation call) {
    switch (call.memberName) {
      case #initialize:
        status = call.namedArguments[#onStatus];
        return Future<bool>.value(true);
      case #locales:
        return Future<List<LocaleName>>.value([]);
      case #listen:
        listens++;
        result = call.namedArguments[#onResult];
        status('listening');
        return Future<void>.value();
      case #stop:
        status('notListening');
        return Future<void>.value();
      case #cancel:
        return Future<void>.value();
    }
    return super.noSuchMethod(call);
  }
}

void main() {
  testWidgets('Stop accepts a final result during the short grace period', (
    tester,
  ) async {
    final text = TextEditingController();
    final speech = FakeSpeech();
    final voice = VoiceDictation(text, onMessage: (_) {}, recognizer: speech);
    await voice.toggle();
    speech.words('Начало');
    await voice.toggle();
    await tester.pump(const Duration(seconds: 4));
    expect(voice.recognizing, isTrue);
    speech.words('Начало и конец', finalResult: true);
    expect(text.text, 'Начало и конец');
    expect(voice.busy, isFalse);
    voice.dispose();
    text.dispose();
  });

  testWidgets('Stop keeps the preview if final words do not arrive in time', (
    tester,
  ) async {
    final text = TextEditingController();
    final speech = FakeSpeech();
    final messages = <String>[];
    final voice = VoiceDictation(
      text,
      onMessage: messages.add,
      recognizer: speech,
    );
    await voice.toggle();
    speech.words('Уже распознано');
    await voice.toggle();
    await tester.pump(const Duration(seconds: 5));

    expect(voice.busy, isFalse);
    expect(text.text, 'Уже распознано');
    expect(messages, hasLength(1));
    speech.words('Поздний результат', finalResult: true);
    expect(text.text, 'Уже распознано');
    voice.dispose();
    text.dispose();
  });

  testWidgets(
    'Interrupted dictation retains all segments for later insertion',
    (tester) async {
      final text = TextEditingController();
      final speech = FakeSpeech();
      var completed = false;
      final voice = VoiceDictation(
        text,
        onMessage: (_) {},
        recognizer: speech,
        onComplete: () => completed = true,
      );
      await voice.toggle();
      speech.words('Первая фраза', finalResult: true);
      await tester.pump(const Duration(milliseconds: 400));
      speech.words('и последняя фраза');
      voice.cancel();
      expect(completed, isFalse);
      expect(text.text, 'Первая фраза и последняя фраза');
      await voice.toggle();
      speech.words('появляется Ещё одна');
      await voice.toggle();
      speech.words('появляется Ещё одна фраза', finalResult: true);
      expect(completed, isTrue);
      expect(
        text.text,
        'Первая фраза и последняя фраза появляется ещё одна фраза',
      );
      voice.dispose();
      text.dispose();
    },
  );

  testWidgets(
    'System finals restart recognition and accumulate segments until Stop',
    (tester) async {
      final text = TextEditingController();
      final speech = FakeSpeech();
      final voice = VoiceDictation(text, onMessage: (_) {}, recognizer: speech);
      await voice.toggle();
      speech.words('Первая фраза', finalResult: true);
      expect(voice.busy, isTrue);
      await tester.pump(const Duration(milliseconds: 400));
      expect(speech.listens, 2);
      speech.words('Но вторая фраза', finalResult: true);
      expect(text.text, 'Первая фраза но вторая фраза');
      await voice.toggle(); // Stop during the gap before the next segment.
      await tester.pump(const Duration(seconds: 1));
      expect(speech.listens, 2);
      expect(voice.busy, isFalse);
      voice.dispose();
      text.dispose();
    },
  );

  test(
    'Stop waits for final words without retracting the displayed text',
    () async {
      final text = TextEditingController();
      final speech = FakeSpeech();
      final voice = VoiceDictation(text, onMessage: (_) {}, recognizer: speech);
      await voice.toggle();
      speech.words('Сохрани весь текст');
      await voice.toggle();
      expect(voice.recognizing, isTrue);
      expect(voice.busy, isTrue);
      speech.words('Сохрани');
      expect(text.text, 'Сохрани весь текст');
      speech.words('Сохрани весь текст после остановки', finalResult: true);
      expect(text.text, 'Сохрани весь текст после остановки');
      expect(voice.busy, isFalse);
      voice.dispose();
      text.dispose();
    },
  );
}
