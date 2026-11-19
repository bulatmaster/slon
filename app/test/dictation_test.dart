import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:slon/dictation.dart';

void main() {
  test('Partial results replace hypotheses and preserve existing text', () {
    final draft = DictationDraft(
      const TextEditingValue(
        text: 'Проверь',
        selection: TextSelection.collapsed(offset: 7),
      ),
    );
    final first = draft.apply('Проверь', 'сайт')!;
    expect(first.text, 'Проверь сайт');
    expect(draft.apply(first.text, 'сайт завтра')!.text, 'Проверь сайт завтра');
  });
  test('Recognition replaces selected fragment and preserves suffix', () {
    final draft = DictationDraft(
      const TextEditingValue(
        text: 'Привет старый мир!',
        selection: TextSelection(baseOffset: 7, extentOffset: 13),
      ),
    );
    expect(
      draft.apply('Привет старый мир!', 'новый')!.text,
      'Привет новый мир!',
    );
  });
  test('Late result cannot overwrite manual edits or a sent draft', () {
    final draft = DictationDraft(TextEditingValue.empty);
    expect(draft.apply('', 'Проверь')!.text, 'Проверь');
    expect(draft.apply('Проверь сегодня', 'Проверь завтра'), isNull);
    expect(draft.apply('', 'Проверь завтра'), isNull);
  });
  test('Empty recognition does not erase text', () {
    final draft = DictationDraft(const TextEditingValue(text: 'Сохранить'));
    expect(draft.apply('Сохранить', ''), isNull);
  });
  test('Stopping freezes the displayed transcript against late results', () {
    final draft = DictationDraft(TextEditingValue.empty);
    final value = draft.apply('', 'Сохрани весь надиктованный текст')!;
    draft.finish();
    expect(draft.apply(value.text, 'Сохрани'), isNull);
    expect(draft.apply(value.text, 'Другой результат'), isNull);
  });
  test('Whitespace-only recognition does not erase a hypothesis', () {
    final draft = DictationDraft(TextEditingValue.empty);
    final value = draft.apply('', 'Сохрани текст')!;
    expect(draft.apply(value.text, '   '), isNull);
    expect(draft.lastText, value.text);
  });
}
