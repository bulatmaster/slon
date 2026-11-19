import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/dictation.dart';
import 'package:speech_to_text/speech_to_text.dart';
import 'package:speech_to_text/speech_recognition_result.dart';

class FakeSpeech implements SpeechToText {
  dynamic result;
  dynamic status;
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
