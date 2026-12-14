import 'package:flutter_test/flutter_test.dart';
import 'package:slon/session_groups.dart';

Map<String, dynamic> row(String id, DateTime date) => {
  'id': id, 'lastActivity': date.millisecondsSinceEpoch ~/ 1000,
};

void main() {
  test('Project tabs sort by activity without changing folder or input order', () {
    final rows = [
      {'id': 'old', 'group': 'A', 'path': '/a', 'lastActivity': 10},
      {'id': 'other', 'group': 'B', 'path': '/b', 'lastActivity': 50},
      {'id': 'new', 'group': 'A', 'path': '/a', 'lastActivity': 20.5},
      {'id': 'equal', 'group': 'A', 'path': '/a', 'lastActivity': 20.5},
      {'id': 'unknown', 'group': 'A', 'path': '/a'},
    ];
    final groups = projectGroups(rows);
    expect(groups.keys, ['A', 'B']);
    expect(groups['A']!.map((row) => row['id']), ['new', 'equal', 'old', 'unknown']);
    expect(rows.first['id'], 'old');
  });

  test('Groups recent activity by calendar period, newest first', () {
    final rows = [
      row('old', DateTime(2026, 11, 30)),
      row('morning', DateTime(2026, 12, 11, 8)),
      row('month', DateTime(2026, 12, 1)),
      row('yesterday', DateTime(2026, 12, 10, 23, 59)),
      row('week', DateTime(2026, 12, 7)),
      row('latest', DateTime(2026, 12, 11, 11)),
    ];
    final groups = activityGroups(rows, now: DateTime(2026, 12, 11, 12));
    expect(groups.keys, ['Сегодня', 'Вчера', 'На этой неделе', 'В этом месяце', 'Ранее']);
    expect(groups['Сегодня']!.map((r) => r['id']), ['latest', 'morning']);
    expect(groups['На этой неделе']!.single['id'], 'week');
    expect(rows.first['id'], 'old');
  });

  test('Yesterday crosses month/year; weeks start Monday', () {
    final groups = activityGroups([
      row('yesterday', DateTime(2026, 12, 31, 23)),
      row('week', DateTime(2026, 12, 28)),
      row('old', DateTime(2026, 12, 27)),
    ], now: DateTime(2027, 1, 1));
    expect(groups.keys, ['Вчера', 'На этой неделе', 'Ранее']);
    final monday = activityGroups([
      row('sunday', DateTime(2026, 12, 6)),
      row('saturday', DateTime(2026, 12, 5)),
    ], now: DateTime(2026, 12, 7));
    expect(monday.keys, ['Вчера', 'В этом месяце']);
  });

  test('Missing timestamps go last; equal times retain original order', () {
    final groups = activityGroups([
      {'id': 'unknown'},
      row('first', DateTime(2026, 12, 11)),
      row('second', DateTime(2026, 12, 11)),
    ], now: DateTime(2026, 12, 11));
    expect(groups['Сегодня']!.map((r) => r['id']), ['first', 'second']);
    expect(groups['Дата неизвестна']!.single['id'], 'unknown');
    expect(activityGroups([], now: DateTime(2026)), isEmpty);
  });

  test('A new tab sorts above activity from the same second', () {
    final now = DateTime(2026, 12, 11, 12);
    final seconds = now.millisecondsSinceEpoch / 1000;
    final groups = activityGroups([
      {'id': 'existing', 'lastActivity': seconds + .1},
      {'id': 'new', 'lastActivity': seconds + .5},
      {'id': 'unknown'},
    ], now: now);
    expect(groups['Сегодня']!.map((row) => row['id']), ['new', 'existing']);
    expect(groups['Дата неизвестна']!.single['id'], 'unknown');
  });

  test('Invalid timestamps do not break or reorder the sidebar', () {
    final groups = activityGroups([
      {'id': 'huge', 'lastActivity': 999999999999999999},
      {'id': 'negative', 'lastActivity': -999999999999999999},
      {'id': 'nan', 'lastActivity': double.nan},
      {'id': 'infinity', 'lastActivity': double.infinity},
      row('valid', DateTime(2026, 12, 11)),
    ], now: DateTime(2026, 12, 11));
    expect(groups['Сегодня']!.single['id'], 'valid');
    expect(groups['Дата неизвестна']!.map((r) => r['id']), ['huge', 'negative', 'nan', 'infinity']);
  });
}
